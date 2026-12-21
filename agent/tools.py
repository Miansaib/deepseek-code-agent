"""The agent's "hands": the only things the LLM can do to the outside world.

The LLM never touches files directly. It asks for a tool call such as
    write_file(path="src/game.py", content="...")
and this module performs it inside one folder (the workspace) and returns a
text result that goes back into the conversation.

Tools: read_file, write_file, edit_file, list_dir, search_files, run_command.
(`finish` is also offered to the model, but the agent loop handles it.)
"""
import os
import re
import subprocess
from pathlib import Path

from .pyrunner import rewrite_python

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "venv", ".venv", "node_modules", ".agent"}

# A simple deny-list. This is a safety net against obvious accidents,
# NOT a real security sandbox: a shell command can still reach outside the workspace.
BLOCKED_COMMANDS = [
    r"\brm\s+-[a-z]*r[a-z]*f?\s+[/~]",    # rm -rf /  or  rm -rf ~
    r"\b(del|erase)\s+/s",                # Windows recursive delete
    r"\b(rd|rmdir)\s+/s",
    r"remove-item\b.*-recurse",
    r"\bformat\s+[a-z]:",
    r"\b(shutdown|reboot)\b",
    r"\b(curl|wget|invoke-webrequest|iwr)\b",  # no downloading from the internet
    r"\bgit\s+push\b",
]

# Tool descriptions in the OpenAI "function calling" format. The model reads these
# to decide which tool to call and with which arguments.
TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "read_file",
        "description": ("Read a UTF-8 text file in the workspace: the whole file, or `limit` lines "
                        "starting at line `offset` (1-based) to save tokens on large files."),
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Path relative to the workspace root."},
            "offset": {"type": "integer", "description": "First line to read (1-based). Optional."},
            "limit": {"type": "integer", "description": "Number of lines to read. Optional."}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "search_files",
        "description": ("Search text files for a regular expression and return file:line: text for "
                        "each match. Use this instead of grep/findstr: it works on every OS."),
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string", "description": "Python regular expression."},
            "path": {"type": "string", "description": "Folder or file to search. Default '.'"},
            "glob": {"type": "string", "description": "File name filter, e.g. '*.py'. Default '*'"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Create or overwrite a file with the full content given. Parent folders are created.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string", "description": "The complete file content."}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": ("Replace one exact snippet in a file. old_text must appear exactly once. "
                        "Prefer this over write_file for small fixes: it is much cheaper."),
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "old_text": {"type": "string"},
            "new_text": {"type": "string"}},
            "required": ["path", "old_text", "new_text"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List files and folders (recursively, up to 3 levels) under a path.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Folder relative to the workspace root. Default '.'"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "run_command",
        "description": ("Run a shell command in the workspace root and return exit code and output. "
                        "Use for running tests, e.g. 'python -m pytest -q'. Never start GUI or "
                        "interactive programs: they would hang until the timeout."),
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}},
            "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Call when the task is complete (or cannot be completed). Give a short summary.",
        "parameters": {"type": "object", "properties": {
            "summary": {"type": "string"}},
            "required": ["summary"]}}},
]


class ToolError(Exception):
    """An error we report back to the model as text, so it can correct itself."""


def truncate(text: str, limit: int) -> str:
    """Keep the start and the end: errors are usually at the end of the output."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} characters cut] ...\n{text[-half:]}"


class Workspace:
    def __init__(self, root, command_timeout_s=120, output_limit=8000, read_limit=40000):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.command_timeout_s = command_timeout_s
        self.output_limit = output_limit
        self.read_limit = read_limit

    # ---- path safety -----------------------------------------------------
    def safe_path(self, rel: str) -> Path:
        """Turn a model-given path into an absolute path that MUST be inside root."""
        if not rel:
            rel = "."
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError(f"Path '{rel}' is outside the workspace. Use relative paths.")
        return p

    # ---- tools -------------------------------------------------------------
    def read_file(self, path: str, offset: int = 1, limit: int = 0) -> str:
        """Whole file, or `limit` lines starting at line `offset` (1-based)."""
        p = self.safe_path(path)
        if not p.is_file():
            raise ToolError(f"File not found: {path}")
        text = p.read_text(encoding="utf-8", errors="replace")
        if offset <= 1 and not limit:
            return truncate(text, self.read_limit)
        lines = text.splitlines(keepends=True)
        start = max(int(offset), 1)
        end = len(lines) if not limit else min(len(lines), start - 1 + int(limit))
        if start > len(lines):
            raise ToolError(f"{path} has only {len(lines)} lines.")
        body = "".join(lines[start - 1:end])
        return f"[{path}: lines {start}-{end} of {len(lines)}]\n" + truncate(body, self.read_limit)

    def search_files(self, pattern: str, path: str = ".", glob: str = "*") -> str:
        """Regex search through text files (works the same on Windows and Linux; no grep needed)."""
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"Invalid regular expression: {e}")
        base = self.safe_path(path)
        files = [base] if base.is_file() else sorted(
            f for f in base.rglob(glob) if f.is_file() and not (set(f.relative_to(base).parts) & SKIP_DIRS))
        hits = []
        for f in files:
            try:
                text = f.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue  # binary or unreadable file
            for n, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(self.root).as_posix()}:{n}: {line.strip()[:200]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n... (stopped at 200 matches; narrow the search)"
        return "\n".join(hits) or "No matches."

    def write_file(self, path: str, content: str) -> str:
        p = self.safe_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        # newline="" keeps the model's line endings exactly as written.
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return f"Wrote {len(content)} characters to {path}"

    def edit_file(self, path: str, old_text: str, new_text: str) -> str:
        p = self.safe_path(path)
        if not p.is_file():
            raise ToolError(f"File not found: {path}")
        text = p.read_text(encoding="utf-8")
        count = text.count(old_text)
        if count != 1:
            raise ToolError(f"old_text found {count} times in {path}; it must match exactly once. "
                            "Read the file and copy a longer, unique snippet.")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text.replace(old_text, new_text))
        return f"Edited {path}"

    def list_dir(self, path: str = ".") -> str:
        base = self.safe_path(path)
        if not base.is_dir():
            raise ToolError(f"Not a folder: {path}")
        lines = []

        def walk(d: Path, depth: int):
            for child in sorted(d.iterdir(), key=lambda c: (c.is_file(), c.name)):
                if child.name in SKIP_DIRS:
                    continue
                indent = "  " * depth
                if child.is_dir():
                    lines.append(f"{indent}{child.name}/")
                    if depth < 2:
                        walk(child, depth + 1)
                else:
                    lines.append(f"{indent}{child.name} ({child.stat().st_size} B)")

        walk(base, 0)
        return "\n".join(lines) or "(empty)"

    def run_command(self, command: str) -> str:
        low = command.lower()
        for pattern in BLOCKED_COMMANDS:
            if re.search(pattern, low):
                raise ToolError(f"Command blocked by safety rule: {command}")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        # "python ..." must use OUR interpreter (inside the .exe there may be no other Python).
        command = rewrite_python(command)
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # no console window flashing up
        try:
            proc = subprocess.run(command, shell=True, **kwargs, cwd=self.root, env=env,
                                  capture_output=True, timeout=self.command_timeout_s)
        except subprocess.TimeoutExpired:
            return f"TIMEOUT after {self.command_timeout_s}s (did it start a GUI or wait for input?)"
        out = proc.stdout.decode("utf-8", errors="replace")
        err = proc.stderr.decode("utf-8", errors="replace")
        text = f"exit code: {proc.returncode}\n--- stdout ---\n{out}\n--- stderr ---\n{err}"
        return truncate(text, self.output_limit)

    # ---- dispatcher -------------------------------------------------------
    def dispatch(self, name: str, args: dict) -> str:
        """Run tool `name` with `args`. Always returns text, never raises."""
        handlers = {"read_file": self.read_file, "write_file": self.write_file,
                    "edit_file": self.edit_file, "list_dir": self.list_dir,
                    "run_command": self.run_command, "search_files": self.search_files}
        if name not in handlers:
            return f"ERROR: unknown tool '{name}'"
        try:
            return handlers[name](**args)
        except ToolError as e:
            return f"ERROR: {e}"
        except TypeError as e:  # wrong / missing arguments from the model
            return f"ERROR: bad arguments for {name}: {e}"
        except OSError as e:
            return f"ERROR: {type(e).__name__}: {e}"
