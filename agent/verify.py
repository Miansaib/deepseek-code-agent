"""Verification gate: check the generated project before the agent may finish.

The model's word "all tests pass" is not proof. In the first real run, 56 unit tests
passed but the game crashed on start (a wrong import that only ran when the window
opened). So when the model calls `finish`, the agent loop runs this check itself:

  1. the test suite:  python -m pytest -q
  2. a start-up check: launch `python main.py` for a few seconds. A desktop app should
     keep running. If it crashes, exits at once, or prints a traceback (for example in
     a timer callback such as intro -> menu), the check fails.

If the check fails, `finish` is rejected and the report goes back to the model.
"""
import os
import subprocess

from .pyrunner import python_command
from .tools import Workspace, truncate

APP_SECONDS = 8


def check_app_starts(main_py, seconds: int = APP_SECONDS):
    """Start the app and watch it. Returns (ok, message)."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(python_command() + [str(main_py)], cwd=main_py.parent, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _, err = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:  # still running: good, a GUI app should stay open
        proc.kill()
        _, err = proc.communicate()
        err = err.decode("utf-8", errors="replace")
        if "Traceback" in err:
            return False, f"main.py kept running but raised errors:\n{truncate(err, 2000)}"
        return True, f"main.py started and ran {seconds}s without errors."
    err = err.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        return False, f"main.py crashed (exit code {proc.returncode}):\n{truncate(err, 2000)}"
    return False, "main.py exited immediately; a desktop app must keep its window open (mainloop)."


def verify_project(ws: Workspace, app_seconds: int = APP_SECONDS):
    """Returns (ok, report). Used as the agent's finish gate."""
    tests = ws.run_command("python -m pytest -q")
    tests_ok = tests.startswith("exit code: 0")
    report = ["TESTS: " + ("passed" if tests_ok else "FAILED")]
    if not tests_ok:
        report.append(truncate(tests, 3000))

    main_py = ws.root / "main.py"
    if not main_py.is_file():
        app_ok, msg = False, "main.py is missing."
    else:
        app_ok, msg = check_app_starts(main_py, app_seconds)
    report.append("APP START: " + ("ok" if app_ok else "FAILED") + " - " + msg)
    return tests_ok and app_ok, "\n".join(report)
