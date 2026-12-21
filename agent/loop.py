"""The agent loop: the heart of every Claude-Code-style agent.

    messages = [system prompt, task]
    repeat:
        check budget
        ask the LLM  ->  it answers with text and/or tool calls
        if no tool calls (or it called `finish`): stop
        run each tool, append each result as a "tool" message
        (the LLM sees the results on the next turn and decides what to do next)

The model does the thinking and planning; this loop only executes, records and
enforces limits (steps, money, safety).
"""
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import AgentConfig
from .cost import BudgetExceeded, CostTracker
from .ledger import CostLedger
from .prompts import SYSTEM_PROMPT
from .tools import TOOL_SCHEMAS, Workspace, truncate

MAX_NUDGES = 2       # how often we push a model that stops talking without calling finish
MAX_REJECTIONS = 3   # how often the verification gate may refuse `finish` before we accept it


@dataclass
class AgentResult:
    status: str            # "finished" | "budget" | "max_steps" | "stopped" | "error"
    summary: str
    steps: int
    cost_summary: str
    files_written: list = field(default_factory=list)


def estimate_tokens(messages, tools) -> int:
    """Rough upper estimate (~3 characters per token) used only for the budget check."""
    chars = len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(tools))
    return chars // 3 + 1


class Agent:
    def __init__(self, config: AgentConfig, workspace_dir, llm=None, on_event=None,
                 log_path=None, clock=None, ledger_path=None, verifier=None):
        self.config = config
        self.ws = Workspace(workspace_dir, config.command_timeout_s, config.tool_output_limit,
                            config.read_limit)
        if llm is None:
            from .llm import DeepSeekLLM
            llm = DeepSeekLLM(config.api_key, config.base_url, config.model, config.thinking)
        self.llm = llm
        self.ledger = CostLedger(ledger_path) if ledger_path else None
        prior = self.ledger.total_usd if self.ledger else 0.0
        self.cost = CostTracker(config.budget_usd, clock=clock, prior_spent_usd=prior)
        self._run_index = None
        self.on_event = on_event or (lambda kind, data: None)
        self.log_path = Path(log_path) if log_path else None
        self.stop_requested = False  # the GUI's Stop button sets this
        # verifier(workspace) -> (ok, report): checked when the model calls finish.
        self.verifier = verifier

    # ---- helpers ------------------------------------------------------------
    def _emit(self, kind: str, data: dict):
        """Send an event to the UI and append it to the JSONL run log."""
        self.on_event(kind, data)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "kind": kind, **data},
                                   ensure_ascii=False) + "\n")

    # ---- main loop ------------------------------------------------------------
    def run(self, task: str) -> AgentResult:
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": task}]
        files_written = []
        nudges = 0
        rejections = 0
        if self.ledger:
            self._run_index = self.ledger.start_run(task.strip().splitlines()[0][:80] if task.strip() else "")
        self._emit("start", {"model": self.config.model, "budget_usd": self.config.budget_usd,
                             "prior_spent_usd": round(self.cost.prior_spent_usd, 6),
                             "workspace": str(self.ws.root)})

        def result(status, summary, step):
            r = AgentResult(status, summary, step, self.cost.summary(), sorted(set(files_written)))
            if self.ledger:
                self.ledger.update_run(self._run_index, status=status)
            self._emit("end", {"status": status, "summary": summary, "cost": r.cost_summary})
            return r

        for step in range(1, self.config.max_steps + 1):
            if self.stop_requested:
                return result("stopped", "Stopped by user.", step - 1)

            # 1. Budget check BEFORE spending money.
            try:
                self.cost.check_can_afford(estimate_tokens(messages, TOOL_SCHEMAS),
                                           self.config.max_output_tokens)
            except BudgetExceeded as e:
                return result("budget", str(e), step - 1)

            # 2. Ask the model.
            try:
                msg, usage = self.llm.chat(messages, TOOL_SCHEMAS, self.config.max_output_tokens)
            except Exception as e:  # network error after retries, bad API key, ...
                return result("error", f"LLM call failed: {type(e).__name__}: {e}", step - 1)
            call_cost = self.cost.record(usage)
            if self.ledger:  # save after every call, so a crash can't lose spending
                self.ledger.update_run(self._run_index, calls=self.cost.calls,
                                       cost_usd=round(self.cost.spent_usd, 6))
            # Append-only history: every request starts with the same prefix as the
            # previous one, so DeepSeek's context cache makes old tokens ~30x cheaper.
            messages.append(msg)
            self._emit("llm", {"step": step, "text": msg.get("content") or "",
                               "tool_calls": [tc["function"]["name"] for tc in msg.get("tool_calls", [])],
                               "usage": usage, "call_cost": round(call_cost, 6),
                               "spent_run": self.cost.spent_usd, "spent_all": self.cost.total_usd,
                               "total": self.cost.summary()})

            tool_calls = msg.get("tool_calls") or []

            # 3. No tool call: the model just talked. Nudge it, or stop.
            if not tool_calls:
                if usage.get("finish_reason") == "length":
                    messages.append({"role": "user", "content":
                                     "Your answer was cut off (output limit). Continue with "
                                     "smaller steps, e.g. one file per write_file call."})
                    continue
                if nudges < MAX_NUDGES:
                    nudges += 1
                    messages.append({"role": "user", "content":
                                     "Continue working with the tools. Call finish when done."})
                    continue
                return result("finished", msg.get("content") or "(no summary)", step)

            # 4. Execute every tool call and answer each one with a "tool" message.
            finished_summary = None
            for tc in tool_calls:
                name = tc["function"]["name"]
                raw = tc["function"]["arguments"] or "{}"
                try:
                    args = json.loads(raw)
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                except ValueError as e:
                    output = f"ERROR: arguments are not valid JSON ({e}). Try again."
                    args = {}
                else:
                    if name == "finish":
                        output = "OK"
                        if self.verifier and rejections < MAX_REJECTIONS:
                            ok, report = self.verifier(self.ws)
                            self._emit("verify", {"step": step, "ok": ok, "report": truncate(report, 1500)})
                            if not ok:
                                rejections += 1
                                output = ("FINISH REJECTED - the project does not pass verification. "
                                          "Fix the problems below, then call finish again.\n" + report)
                        if output == "OK":
                            finished_summary = args.get("summary", "")
                    else:
                        output = self.ws.dispatch(name, args)
                        if name in ("write_file", "edit_file") and not output.startswith("ERROR"):
                            files_written.append(args.get("path"))
                self._emit("tool", {"step": step, "name": name,
                                    "args": {k: (v if len(str(v)) < 200 else f"<{len(str(v))} chars>")
                                             for k, v in args.items()},
                                    "output": truncate(output, 500)})
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": output})

            if finished_summary is not None:
                return result("finished", finished_summary, step)

        return result("max_steps", f"Reached the limit of {self.config.max_steps} steps.",
                      self.config.max_steps)
