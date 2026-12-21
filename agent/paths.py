"""Where the app keeps its own files (cost ledger, settings), for the CLI and the GUI alike.

Windows: %APPDATA%\\DeepSeekCodeAgent\\     other systems: ~/.deepseek_code_agent/

One shared ledger means "all runs" really means all runs, whether they were started
from the command line or from the .exe, and from any folder.
"""
import os
import shutil
from pathlib import Path

LEGACY_LEDGER = Path("cost_ledger.json")  # Day 1-3 kept the ledger in the project folder


def user_data_dir() -> Path:
    base = os.environ.get("APPDATA")
    d = Path(base) / "DeepSeekCodeAgent" if base else Path.home() / ".deepseek_code_agent"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_ledger_path() -> Path:
    path = user_data_dir() / "cost_ledger.json"
    if not path.exists() and LEGACY_LEDGER.exists():
        shutil.copy2(LEGACY_LEDGER, path)  # keep the runs recorded before this change
    return path


def settings_path() -> Path:
    return user_data_dir() / "settings.json"
