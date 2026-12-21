"""Cost ledger: remembers how much ALL runs together have spent.

Prof. Liang's rule: the US$1 limit covers every run of the agent, not each run
separately. So the total is saved in a small JSON file that survives between
runs. It is updated after EVERY LLM call, so even a crashed run is counted.
"""
import json
import time
from pathlib import Path


class CostLedger:
    def __init__(self, path):
        self.path = Path(path)
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.data = {"runs": []}

    @property
    def total_usd(self) -> float:
        return sum(r["cost_usd"] for r in self.data["runs"])

    def start_run(self, label: str) -> int:
        self.data["runs"].append({"started": time.strftime("%Y-%m-%d %H:%M:%S"),
                                  "label": label, "status": "running",
                                  "calls": 0, "cost_usd": 0.0})
        self._save()
        return len(self.data["runs"]) - 1

    def update_run(self, index: int, **fields):
        self.data["runs"][index].update(fields)
        self._save()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        tmp.replace(self.path)  # write-then-rename: the file is never half-written
