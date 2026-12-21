"""Offline tests: a FakeLLM plays the model, so no DeepSeek tokens are spent."""
import json
import os
import sys
from datetime import datetime, timezone

import pytest

from agent import Agent, AgentConfig
from agent.cost import BudgetExceeded, CostTracker, is_peak
from agent.tools import Workspace, truncate

PY = f'"{sys.executable}"'


# ---------------------------------------------------------------- tools
def test_write_read_and_list(tmp_path):
    ws = Workspace(tmp_path)
    assert "Wrote" in ws.dispatch("write_file", {"path": "src/a.py", "content": "x = 1\n"})
    assert ws.dispatch("read_file", {"path": "src/a.py"}) == "x = 1\n"
    assert "a.py" in ws.dispatch("list_dir", {"path": "."})


def test_paths_outside_workspace_are_refused(tmp_path):
    ws = Workspace(tmp_path / "ws")
    out = ws.dispatch("write_file", {"path": "../evil.txt", "content": "x"})
    assert out.startswith("ERROR")
    assert not (tmp_path / "evil.txt").exists()


def test_edit_file_needs_unique_match(tmp_path):
    ws = Workspace(tmp_path)
    ws.write_file("a.py", "a = 1\na = 1\nb = 2\n")
    assert ws.dispatch("edit_file", {"path": "a.py", "old_text": "a = 1", "new_text": "a = 3"}).startswith("ERROR")
    assert ws.dispatch("edit_file", {"path": "a.py", "old_text": "b = 2", "new_text": "b = 5"}) == "Edited a.py"
    assert ws.read_file("a.py").endswith("b = 5\n")


def test_run_command_and_blocklist(tmp_path):
    ws = Workspace(tmp_path)
    out = ws.dispatch("run_command", {"command": f'{PY} -c "print(6*7)"'})
    assert "exit code: 0" in out and "42" in out
    assert ws.dispatch("run_command", {"command": "curl http://example.com"}).startswith("ERROR")


def test_run_command_timeout(tmp_path):
    ws = Workspace(tmp_path, command_timeout_s=1)
    assert "TIMEOUT" in ws.dispatch("run_command", {"command": f'{PY} -c "import time; time.sleep(5)"'})


def test_bad_arguments_do_not_crash(tmp_path):
    assert Workspace(tmp_path).dispatch("read_file", {"wrong": 1}).startswith("ERROR")


def test_truncate_keeps_head_and_tail():
    t = truncate("A" * 100 + "B" * 100, 50)
    assert t.startswith("A") and t.endswith("B") and "cut" in t


# ---------------------------------------------------------------- cost
def test_peak_hours():
    assert is_peak(datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc))      # Monday 02:00 UTC
    assert not is_peak(datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc))  # gap 04-06
    assert not is_peak(datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc))  # Saturday


def test_cost_math_off_peak():
    clock = lambda: datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)   # off-peak
    c = CostTracker(1.0, clock=clock)
    cost = c.record({"prompt_tokens": 1_000_000, "prompt_cache_hit_tokens": 900_000,
                     "prompt_cache_miss_tokens": 100_000, "completion_tokens": 100_000})
    # 0.9M*0.022 + 0.1M*0.66 + 0.1M*1.98 = 0.0198 + 0.066 + 0.198
    assert cost == pytest.approx(0.2838)


def test_budget_guard():
    c = CostTracker(0.01)
    with pytest.raises(BudgetExceeded):
        c.check_can_afford(est_input_tokens=1000, max_output_tokens=8192)  # 8192*3.96/1M > 0.01


# ---------------------------------------------------------------- agent loop
def call(i, name, **args):
    return {"id": f"c{i}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


class FakeLLM:
    """Returns pre-written assistant messages, one per call, and records what it was sent."""
    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def chat(self, messages, tools, max_tokens):
        self.seen.append(list(messages))
        msg = self.script.pop(0)
        return ({"role": "assistant", **msg},
                {"prompt_tokens": 1000, "completion_tokens": 100, "finish_reason": "stop"})


def make_agent(tmp_path, script, **cfg):
    llm = FakeLLM(script)
    events = []
    agent = Agent(AgentConfig(api_key="test", **cfg), tmp_path / "ws", llm=llm,
                  on_event=lambda k, d: events.append(k), log_path=tmp_path / "log.jsonl")
    return agent, llm, events


def test_full_loop_writes_runs_and_finishes(tmp_path):
    script = [
        {"content": "Writing the file.", "tool_calls": [call(1, "write_file", path="hello.py", content="print('hi')\n")]},
        {"content": None, "tool_calls": [call(2, "run_command", command=f"{PY} hello.py")]},
        {"content": None, "tool_calls": [call(3, "finish", summary="done")]},
    ]
    agent, llm, events = make_agent(tmp_path, script)
    r = agent.run("make hello.py")
    assert r.status == "finished" and r.summary == "done" and r.steps == 3
    assert (tmp_path / "ws" / "hello.py").exists()
    assert r.files_written == ["hello.py"]
    # The model saw the command's real output on its third call:
    last_tool_msg = llm.seen[2][-1]
    assert last_tool_msg["role"] == "tool" and "hi" in last_tool_msg["content"]
    assert agent.cost.calls == 3 and agent.cost.spent_usd > 0
    assert (tmp_path / "log.jsonl").read_text().count("\n") == len(events)


def test_invalid_json_arguments_are_reported_to_model(tmp_path):
    bad = {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": "{not json"}}
    agent, llm, _ = make_agent(tmp_path, [{"content": None, "tool_calls": [bad]},
                                          {"content": None, "tool_calls": [call(2, "finish", summary="ok")]}])
    assert agent.run("x").status == "finished"
    assert "not valid JSON" in llm.seen[1][-1]["content"]


def test_reasoning_content_is_kept_in_history(tmp_path):
    script = [{"content": None, "reasoning_content": "let me think",
               "tool_calls": [call(1, "list_dir", path=".")]},
              {"content": None, "tool_calls": [call(2, "finish", summary="ok")]}]
    agent, llm, _ = make_agent(tmp_path, script)
    agent.run("x")
    assert llm.seen[1][2]["reasoning_content"] == "let me think"


def test_text_only_reply_is_nudged_then_stops(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [{"content": "hmm"}] * 3)
    r = agent.run("x")
    assert r.status == "finished" and r.steps == 3
    assert "Continue working" in llm.seen[1][-1]["content"]


def test_budget_stops_before_spending(tmp_path):
    agent, llm, _ = make_agent(tmp_path, [{"content": "never used"}], budget_usd=0.001)
    r = agent.run("x")
    assert r.status == "budget" and llm.seen == []


def test_max_steps(tmp_path):
    script = [{"content": None, "tool_calls": [call(i, "list_dir")]} for i in range(3)]
    agent, _, _ = make_agent(tmp_path, script, max_steps=3)
    assert agent.run("x").status == "max_steps"


# ---------------------------------------------------------------- DeepSeek wrapper (mocked HTTP)
def test_deepseek_wrapper_parses_response():
    """Fake DeepSeek's HTTP server to check request format and response parsing."""
    # Newer openai SDKs use the `httpx2` package, older ones `httpx`; use whichever exists.
    try:
        import httpx2 as httpx
    except ImportError:
        httpx = pytest.importorskip("httpx")
    from openai import OpenAI
    from agent.llm import DeepSeekLLM
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "deepseek-v4-pro",
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": "", "reasoning_content": "thinking...",
                "tool_calls": [{"id": "call_1", "type": "function",
                                "function": {"name": "list_dir", "arguments": "{}"}}]}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60,
                      "prompt_cache_hit_tokens": 40, "prompt_cache_miss_tokens": 10}})

    llm = DeepSeekLLM("key", "https://api.deepseek.com", "deepseek-v4-pro", thinking=True)
    llm.client = OpenAI(api_key="key", base_url="https://api.deepseek.com",
                        http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    msg, usage = llm.chat([{"role": "user", "content": "hi"}], [], 100)
    assert sent["model"] == "deepseek-v4-pro" and sent["thinking"] == {"type": "enabled"}
    assert msg["reasoning_content"] == "thinking..."
    assert msg["tool_calls"][0]["function"]["name"] == "list_dir"
    assert usage["prompt_cache_hit_tokens"] == 40 and usage["finish_reason"] == "tool_calls"


# ---------------------------------------------------------------- ledger (budget across runs)
def test_ledger_adds_up_runs(tmp_path):
    ledger = tmp_path / "ledger.json"
    for _ in range(2):
        llm = FakeLLM([{"content": None, "tool_calls": [call(1, "finish", summary="ok")]}])
        agent = Agent(AgentConfig(api_key="t"), tmp_path / "ws", llm=llm, ledger_path=ledger)
        assert agent.run("task").status == "finished"
    data = json.loads(ledger.read_text())
    assert len(data["runs"]) == 2 and all(r["status"] == "finished" for r in data["runs"])
    assert agent.cost.prior_spent_usd == pytest.approx(data["runs"][0]["cost_usd"])


def test_budget_counts_earlier_runs(tmp_path):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"runs": [{"label": "old", "status": "finished",
                                            "calls": 50, "cost_usd": 0.89}]}))
    llm = FakeLLM([{"content": "never used"}])
    agent = Agent(AgentConfig(api_key="t", budget_usd=0.90), tmp_path / "ws", llm=llm, ledger_path=ledger)
    r = agent.run("task")
    assert r.status == "budget" and llm.seen == []   # refused before spending anything
    assert json.loads(ledger.read_text())["runs"][1]["status"] == "budget"


# ---------------------------------------------------------------- read ranges, search, platform prompt
def test_read_file_line_range(tmp_path):
    ws = Workspace(tmp_path)
    ws.write_file("a.py", "".join(f"line {i}\n" for i in range(1, 11)))
    out = ws.dispatch("read_file", {"path": "a.py", "offset": 3, "limit": 2})
    assert out == "[a.py: lines 3-4 of 10]\nline 3\nline 4\n"
    assert ws.dispatch("read_file", {"path": "a.py", "offset": 50}).startswith("ERROR")


def test_search_files_finds_matches_and_skips_cache(tmp_path):
    ws = Workspace(tmp_path)
    ws.write_file("pkg/app.py", "import tempfile\nx = 1\n")
    ws.write_file("pkg/other.py", "y = 2\n")
    ws.write_file("__pycache__/junk.py", "import tempfile\n")
    out = ws.dispatch("search_files", {"pattern": r"tempfile|gettempdir", "glob": "*.py"})
    assert out == "pkg/app.py:1: import tempfile"
    assert ws.dispatch("search_files", {"pattern": "nothing_here"}) == "No matches."
    assert ws.dispatch("search_files", {"pattern": "("}).startswith("ERROR")


def test_system_prompt_names_the_platform():
    from agent.prompts import SYSTEM_PROMPT
    assert "search_files" in SYSTEM_PROMPT
    assert ("Windows" in SYSTEM_PROMPT) == (os.name == "nt")
