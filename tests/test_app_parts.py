"""Tests for Day 4 parts: built-in Python runner, task builder, pipeline (no GUI, no API cost)."""
import json
import os
import subprocess
import sys
from pathlib import Path

from agent.config import AgentConfig
from agent.pipeline import run_pipeline
from agent.pyrunner import python_command_string, rewrite_python
from agent.task_builder import build_task, compact_spec
from preprocess.build_spec import build_spec

ROOT = Path(__file__).resolve().parent.parent
INPUTS = ROOT / "inputs"
DOC, VIEWS = INPUTS / "Architecture_Documentation.md", INPUTS / "Architecture_View.md"


# ---------------------------------------------------------------- python command rewriting
def test_rewrite_python_commands():
    py = python_command_string()
    assert rewrite_python("python -m pytest -q") == f"{py} -m pytest -q"
    assert rewrite_python("pytest -q") == f"{py} -m pytest -q"
    assert rewrite_python("python3 main.py") == f"{py} main.py"
    assert rewrite_python("cd app && python -m pytest") == f"cd app && {py} -m pytest"
    assert rewrite_python("pip install pytest") == "pip install pytest"      # untouched
    assert rewrite_python("echo pythonic") == "echo pythonic"                # not a python command


def _run_app(*args, cwd=None):
    return subprocess.run([sys.executable, str(ROOT / "app.py"), "--python", *args],
                          capture_output=True, text=True, cwd=cwd, timeout=120)


def test_app_python_mode_runs_code_without_gui():
    r = _run_app("-c", "print(6 * 7)")
    assert r.returncode == 0 and r.stdout.strip() == "42"


def test_app_python_mode_runs_script_and_pytest(tmp_path):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a + b\nprint(add(2, 3))\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    r = _run_app("calc.py", cwd=tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == "5"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, str(ROOT / "app.py"), "--python", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                       capture_output=True, text=True, cwd=tmp_path, env=env, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 passed" in r.stdout


def test_app_python_mode_passes_exit_code(tmp_path):
    assert _run_app("-c", "import sys; sys.exit(3)").returncode == 3


def test_app_python_mode_reports_crash_instead_of_dialog():
    r = _run_app("-c", "import missing_module_xyz")
    assert r.returncode == 1
    assert "ModuleNotFoundError" in r.stderr and "missing_module_xyz" in r.stderr


# ---------------------------------------------------------------- task builder and pipeline
def test_task_contains_rules_and_compact_spec():
    spec = build_spec(DOC.read_text(encoding="utf-8"), VIEWS.read_text(encoding="utf-8"))
    task = build_task(spec)
    assert "tkinter" in task and "python -m pytest -q" in task and "main.py" in task
    slim = compact_spec(spec)
    assert all("source" not in d for d in slim["diagrams"])
    assert json.loads(task.split("SPECIFICATION (JSON):\n", 1)[1])["requirements"][0]["id"] == "FR-1"


class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.first_task = None

    def chat(self, messages, tools, max_tokens):
        self.first_task = self.first_task or messages[1]["content"]
        return self.replies.pop(0), {"prompt_tokens": 100, "completion_tokens": 10, "finish_reason": "stop"}


def test_pipeline_end_to_end_with_fake_model(tmp_path):
    out = tmp_path / "generated"
    call = lambda i, name, **a: {"id": f"c{i}", "type": "function",
                                  "function": {"name": name, "arguments": json.dumps(a)}}
    llm = ScriptedLLM([
        {"role": "assistant", "content": None, "tool_calls": [call(1, "list_dir")]},
        {"role": "assistant", "content": None, "tool_calls": [call(2, "write_file", path="main.py", content="print('hi')\n")]},
        {"role": "assistant", "content": None, "tool_calls": [call(3, "finish", summary="done")]},
    ])
    events = []
    result = run_pipeline(DOC, VIEWS, out, AgentConfig(api_key="t"), on_event=lambda k, d: events.append(k),
                          ledger_path=tmp_path / "ledger.json", llm=llm, verifier=None)
    assert result.status == "finished" and (out / "main.py").exists()
    assert json.loads((out / "docs" / "spec.json").read_text(encoding="utf-8"))["requirements"]
    assert (out / ".agent" / "run_log.jsonl").exists()
    assert events[0] == "spec" and "end" in events
    assert "SPECIFICATION (JSON)" in llm.first_task



# ---------------------------------------------------------------- verification gate
from agent.loop import Agent  # noqa: E402
from agent.tools import Workspace  # noqa: E402
from agent.verify import verify_project  # noqa: E402


def _project(tmp_path, main_code, test_code="def test_ok():\n    assert True\n"):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(test_code)
    (tmp_path / "main.py").write_text(main_code)
    return Workspace(tmp_path)


def test_verify_accepts_app_that_keeps_running(tmp_path):
    ok, report = verify_project(_project(tmp_path, "import time\ntime.sleep(30)\n"), app_seconds=2)
    assert ok, report
    assert "TESTS: passed" in report and "APP START: ok" in report


def test_verify_rejects_crashing_app(tmp_path):
    ok, report = verify_project(_project(tmp_path, "from nowhere import IntroScreen\n"), app_seconds=2)
    assert not ok and "crashed" in report and "ModuleNotFoundError" in report


def test_verify_rejects_traceback_while_running(tmp_path):
    code = ("import sys, time, traceback\n"
            "try:\n    1/0\nexcept ZeroDivisionError:\n    traceback.print_exc()\n"
            "time.sleep(30)\n")
    ok, report = verify_project(_project(tmp_path, code), app_seconds=2)
    assert not ok and "ZeroDivisionError" in report


def test_verify_rejects_app_that_exits_at_once_and_failing_tests(tmp_path):
    ws = _project(tmp_path, "print('bye')\n", test_code="def test_bad():\n    assert False\n")
    ok, report = verify_project(ws, app_seconds=2)
    assert not ok and "TESTS: FAILED" in report and "exited immediately" in report


def test_finish_gate_rejects_then_accepts(tmp_path):
    verdicts = [(False, "APP START: FAILED - crashed"), (True, "all good")]
    call = lambda i, name, **a: {"id": f"c{i}", "type": "function",
                                  "function": {"name": name, "arguments": json.dumps(a)}}
    llm = ScriptedLLM([
        {"role": "assistant", "content": None, "tool_calls": [call(1, "finish", summary="first try")]},
        {"role": "assistant", "content": None, "tool_calls": [call(2, "finish", summary="fixed")]},
    ])
    seen = []
    agent = Agent(AgentConfig(api_key="t"), tmp_path, llm=llm,
                  verifier=lambda ws: verdicts.pop(0), on_event=lambda k, d: seen.append(k))
    result = agent.run("task")
    assert result.status == "finished" and result.summary == "fixed" and result.steps == 2
    assert seen.count("verify") == 2


# ---------------------------------------------------------------- follow-up round
from agent.pipeline import run_followup  # noqa: E402
from agent.task_builder import build_followup_task  # noqa: E402


def test_followup_task_has_instructions_not_spec():
    task = build_followup_task("1. Make the intro clickable.")
    assert "1. Make the intro clickable." in task and "edit_file" in task
    assert "SPECIFICATION (JSON)" not in task


def test_followup_edits_existing_project(tmp_path):
    (tmp_path / "main.py").write_text("print('v1')\n")
    (tmp_path / "keep.py").write_text("x = 1\n")
    call = lambda i, name, **a: {"id": f"c{i}", "type": "function",
                                  "function": {"name": name, "arguments": json.dumps(a)}}
    llm = ScriptedLLM([
        {"role": "assistant", "content": None,
         "tool_calls": [call(1, "edit_file", path="main.py", old_text="v1", new_text="v2")]},
        {"role": "assistant", "content": None, "tool_calls": [call(2, "finish", summary="fixed")]},
    ])
    r = run_followup(tmp_path, "Print v2.", AgentConfig(api_key="t"), llm=llm, verifier=None)
    assert r.status == "finished" and (tmp_path / "main.py").read_text() == "print('v2')\n"
    assert (tmp_path / "keep.py").exists()               # nothing regenerated
    assert "Print v2." in llm.first_task


def test_followup_needs_existing_project(tmp_path):
    import pytest
    with pytest.raises(FileNotFoundError):
        run_followup(tmp_path, "anything", AgentConfig(api_key="t"))


def test_read_file_returns_large_files_whole(tmp_path):
    ws = Workspace(tmp_path, output_limit=100)
    big = "x = 1\n" * 3000                                # 18,000 characters
    (tmp_path / "big.py").write_text(big)
    assert ws.read_file("big.py") == big                 # not cut at the command-output limit
