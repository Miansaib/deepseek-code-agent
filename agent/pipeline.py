"""The whole job in one function: inputs -> spec.json -> task -> agent -> generated project.

Used by the GUI (and usable from the command line). It runs in a background thread in the GUI,
and reports progress through the same on_event(kind, data) callback as the agent.
"""
from pathlib import Path

from preprocess.build_spec import build_spec, summary, to_json

from .config import AgentConfig
from .loop import Agent, AgentResult
from .task_builder import build_followup_task, build_task
from .verify import verify_project


def prepare(doc_path, views_path, out_dir):
    """Steps 1-2: convert the inputs and save the spec. Costs nothing."""
    doc_path, views_path, out = Path(doc_path), Path(views_path), Path(out_dir)
    spec = build_spec(doc_path.read_text(encoding="utf-8"), views_path.read_text(encoding="utf-8"),
                      doc_path.name, views_path.name)
    (out / "docs").mkdir(parents=True, exist_ok=True)
    spec_path = out / "docs" / "spec.json"
    spec_path.write_text(to_json(spec), encoding="utf-8")
    return spec, spec_path


def run_pipeline(doc_path, views_path, out_dir, config: AgentConfig, on_event=None,
                 ledger_path=None, on_agent=None, llm=None, verifier=verify_project) -> AgentResult:
    """llm: leave None for DeepSeek; tests pass a fake model here.
    verifier: the finish gate (tests + app start-up check); None disables it."""
    on_event = on_event or (lambda kind, data: None)
    spec, spec_path = prepare(doc_path, views_path, out_dir)
    on_event("spec", {"path": str(spec_path), "summary": summary(spec)})
    agent = Agent(config, out_dir, llm=llm, on_event=on_event,
                  log_path=Path(out_dir) / ".agent" / "run_log.jsonl", ledger_path=ledger_path,
                  verifier=verifier)
    if on_agent:
        on_agent(agent)  # lets the GUI's Stop button reach the agent
    return agent.run(build_task(spec))


def run_followup(out_dir, instructions: str, config: AgentConfig, on_event=None, ledger_path=None,
                 on_agent=None, llm=None, verifier=verify_project) -> AgentResult:
    """Feedback round: the agent revises the project already in out_dir (no new spec, no regeneration)."""
    out = Path(out_dir)
    if not (out / "main.py").is_file():
        raise FileNotFoundError(f"No generated project in {out} (main.py not found). Run the agent first.")
    if not instructions.strip():
        raise ValueError("Follow-up instructions are empty.")
    on_event = on_event or (lambda kind, data: None)
    agent = Agent(config, out, llm=llm, on_event=on_event,
                  log_path=out / ".agent" / "run_log.jsonl", ledger_path=ledger_path, verifier=verifier)
    if on_agent:
        on_agent(agent)
    return agent.run(build_followup_task(instructions))
