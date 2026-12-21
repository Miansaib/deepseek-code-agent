"""Let the packaged .exe act as a Python interpreter.

Problem: on a PC without Python, the agent still has to run the generated tests
(`python -m pytest`), and the user has to start the generated game (`python main.py`).

Solution: the .exe already contains a full Python runtime (PyInstaller bundles it).
When started as
    DeepSeekCodeAgent.exe --python -m pytest -q
    DeepSeekCodeAgent.exe --python main.py
it skips the GUI and runs that module or script with the bundled interpreter,
like `python` would. run_command rewrites "python ..." commands to this form.
"""
import os
import re
import runpy
import shlex
import subprocess
import sys
import traceback

FLAG = "--python"
SKIPPED_FLAGS = {"-u", "-B", "-E", "-s", "-q"}  # python options that we can safely ignore


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def python_command() -> list:
    """The command that starts "Python" here: real python, or this .exe in --python mode."""
    return [sys.executable, FLAG] if is_frozen() else [sys.executable]


def python_command_string() -> str:
    parts = python_command()
    return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)


# "python", "python3", "py", "python.exe", "pytest" at the start of a command or after && ; ||
_SEGMENT = r"(^|&&|\|\||;)(\s*)"
_PYTHON = re.compile(_SEGMENT + r"(?:python3?|py)(?:\.exe)?(?=\s|$)", re.I)
_PYTEST = re.compile(_SEGMENT + r"pytest(?=\s|$)")


def rewrite_python(command: str) -> str:
    """Make 'python ...' and 'pytest ...' use the same interpreter as the agent."""
    py = python_command_string()
    command = _PYTEST.sub(lambda m: f"{m.group(1)}{m.group(2)}{py} -m pytest", command)
    return _PYTHON.sub(lambda m: f"{m.group(1)}{m.group(2)}{py}", command)


# ---------------------------------------------------------------- inside the .exe
def _fix_std_streams():
    """A windowed .exe starts with sys.stdout = None. Reconnect to the pipes we were given."""
    for name, fd in (("stdout", 1), ("stderr", 2)):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(fd, "w", encoding="utf-8", errors="replace", closefd=False))
            except OSError:
                setattr(sys, name, open(os.devnull, "w"))


def _run(args) -> int:
    while args and args[0] in SKIPPED_FLAGS:
        args = args[1:]
    if not args:
        print("usage: --python (-m module | -c code | script.py) [args]", file=sys.stderr)
        return 2
    if args[0] == "-m" and len(args) >= 2:
        sys.argv = [args[1]] + args[2:]
        sys.path.insert(0, os.getcwd())
        runpy.run_module(args[1], run_name="__main__", alter_sys=True)
    elif args[0] == "-c" and len(args) >= 2:
        sys.argv = ["-c"] + args[2:]
        sys.path.insert(0, os.getcwd())
        exec(compile(args[1], "<string>", "exec"), {"__name__": "__main__"})
    else:
        script = os.path.abspath(args[0])
        sys.argv = args
        sys.path.insert(0, os.path.dirname(script))
        runpy.run_path(script, run_name="__main__")
    return 0


def run_as_python_if_requested(argv=None):
    """Call this first thing in the program. Returns only if --python was NOT given."""
    argv = sys.argv if argv is None else argv
    if len(argv) < 2 or argv[1] != FLAG:
        return
    _fix_std_streams()
    try:
        code = _run(list(argv[2:]))
    except SystemExit as e:  # pytest and scripts end with sys.exit(code)
        code = e.code
    except BaseException:  # noqa: BLE001
        # Behave like real Python: print the traceback and exit with 1. Without this, a windowed
        # .exe shows an "Unhandled exception" dialog and waits for a click, so the agent's
        # run_command would hang until its timeout.
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
