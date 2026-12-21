"""Command-line entry point (Day 1). The GUI on Day 4 will call the same Agent class.

Example (Windows PowerShell):
    $env:DEEPSEEK_API_KEY = "sk-..."
    python run_agent.py --task-file examples/smoke_task.md --out output/smoke
"""
import argparse
import os
import sys
from pathlib import Path

from agent import Agent, AgentConfig
from agent.events import format_event
from agent.paths import default_ledger_path


def print_event(kind, data):
    print(format_event(kind, data))


def main():
    ap = argparse.ArgumentParser(description="DeepSeek code agent")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--task", help="task text")
    g.add_argument("--task-file", help="file containing the task")
    ap.add_argument("--out", default="output/run", help="workspace / output folder")
    ap.add_argument("--budget", type=float, default=0.90, help="hard USD limit for ALL runs together (default 0.90)")
    ap.add_argument("--ledger", default=None,
                    help="file that stores spending across runs (default: the app's shared ledger)")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--thinking", action="store_true", help="enable DeepSeek thinking mode")
    ap.add_argument("--model", default="deepseek-v4-pro")
    args = ap.parse_args()

    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        sys.exit("Set the DEEPSEEK_API_KEY environment variable first.")
    task = args.task or Path(args.task_file).read_text(encoding="utf-8")

    config = AgentConfig(api_key=key, model=args.model, budget_usd=args.budget,
                         max_steps=args.max_steps, thinking=args.thinking)
    out = Path(args.out)
    agent = Agent(config, out, on_event=print_event, log_path=out.parent / f"{out.name}_log.jsonl",
                  ledger_path=args.ledger or default_ledger_path())
    result = agent.run(task)
    print(f"   files written: {result.files_written}")
    sys.exit(0 if result.status == "finished" else 1)


if __name__ == "__main__":
    main()
