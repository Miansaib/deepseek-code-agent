"""DeepSeek Code Agent - Windows desktop app (Tkinter).

Double-click the .exe (or run `python app.py`), then:
  1. API key   2. the two architecture files   3. an output folder   4. Run agent

The agent runs in a background thread; its events come back through a queue, and the
GUI reads that queue every 100 ms (Tkinter may only be touched from the main thread).
"""
import sys

from agent.pyrunner import run_as_python_if_requested

# Must come before anything else: "DeepSeekCodeAgent.exe --python ..." runs Python code, not the GUI.
run_as_python_if_requested()

import json  # noqa: E402  (imports after the --python check on purpose)
import os  # noqa: E402
import queue  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import tkinter as tk  # noqa: E402
from pathlib import Path  # noqa: E402
from tkinter import filedialog, messagebox, ttk  # noqa: E402
from tkinter.scrolledtext import ScrolledText  # noqa: E402

from agent.config import DEFAULT_MODEL, AgentConfig  # noqa: E402
from agent.events import format_event  # noqa: E402
from agent.ledger import CostLedger  # noqa: E402
from agent.paths import default_ledger_path, settings_path, user_data_dir  # noqa: E402
from agent.pipeline import run_followup, run_pipeline  # noqa: E402
from agent.pyrunner import python_command  # noqa: E402

APP_TITLE = "DeepSeek Code Agent"


def app_dir() -> Path:
    """Folder of the .exe (or of app.py), used to find the bundled example inputs."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundled_inputs() -> Path:
    """The example architecture files, in a folder that stays put.

    Inside the one-file .exe the files live in a temporary folder (sys._MEIPASS) that Windows
    deletes when the app closes, so they are copied once to the user's data folder.
    """
    if not getattr(sys, "frozen", False):
        return app_dir() / "inputs"
    src = Path(sys._MEIPASS) / "inputs"
    dst = user_data_dir() / "inputs"
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.glob("*.md"):
        if not (dst / f.name).exists():
            shutil.copy2(f, dst / f.name)
    return dst


def existing(path, fallback) -> str:
    """A saved path if it still exists, otherwise the default."""
    return path if path and Path(path).exists() else str(fallback)


class AgentApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.events = queue.Queue()
        self.agent = None
        self.worker = None
        self.last_run_usd = None  # cost of the latest run, kept on screen after it ends
        self.ledger_path = default_ledger_path()
        self.settings = self._load_settings()

        root.title(APP_TITLE)
        root.geometry("980x760")
        root.minsize(820, 560)
        self._build()
        self._refresh_spent()
        root.after(100, self._poll_events)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------------- layout
    def _build(self):
        pad = {"padx": 6, "pady": 4}
        form = ttk.Frame(self.root, padding=10)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        inputs = bundled_inputs()
        self.key_var = tk.StringVar(value=self.settings.get("api_key") or os.environ.get("DEEPSEEK_API_KEY", ""))
        self.doc_var = tk.StringVar(value=existing(self.settings.get("doc"), inputs / "Architecture_Documentation.md"))
        self.views_var = tk.StringVar(value=existing(self.settings.get("views"), inputs / "Architecture_View.md"))
        self.out_var = tk.StringVar(value=self.settings.get("out") or str(Path.home() / "SpaceFractions_generated"))
        self.budget_var = tk.StringVar(value=str(self.settings.get("budget", 0.90)))
        self.steps_var = tk.StringVar(value=str(self.settings.get("max_steps", 60)))
        self.thinking_var = tk.BooleanVar(value=self.settings.get("thinking", False))
        self.remember_var = tk.BooleanVar(value=bool(self.settings.get("api_key")))

        ttk.Label(form, text="DeepSeek API key").grid(row=0, column=0, sticky="w", **pad)
        self.key_entry = ttk.Entry(form, textvariable=self.key_var, show="•")
        self.key_entry.grid(row=0, column=1, sticky="ew", **pad)
        keybox = ttk.Frame(form)
        keybox.grid(row=0, column=2, sticky="w")
        ttk.Button(keybox, text="Show", width=6, command=self._toggle_key).pack(side="left")
        ttk.Checkbutton(keybox, text="Remember", variable=self.remember_var).pack(side="left", padx=4)

        self._file_row(form, 1, "Architecture documentation (.md)", self.doc_var, file=True)
        self._file_row(form, 2, "Architecture views (.md)", self.views_var, file=True)
        self._file_row(form, 3, "Output folder", self.out_var, file=False)

        opts = ttk.Frame(form)
        opts.grid(row=4, column=0, columnspan=3, sticky="w", **pad)
        ttk.Label(opts, text=f"Model: {DEFAULT_MODEL}").pack(side="left", padx=(0, 16))
        ttk.Label(opts, text="Budget, all runs (USD)").pack(side="left")
        ttk.Entry(opts, textvariable=self.budget_var, width=6).pack(side="left", padx=(4, 16))
        ttk.Label(opts, text="Max steps").pack(side="left")
        ttk.Entry(opts, textvariable=self.steps_var, width=5).pack(side="left", padx=(4, 16))
        ttk.Checkbutton(opts, text="Thinking mode", variable=self.thinking_var).pack(side="left")

        ttk.Label(form, text="Follow-up instructions\n(review feedback for the\nexisting project)").grid(
            row=5, column=0, sticky="nw", **pad)
        self.followup_text = tk.Text(form, height=4, wrap="word", font=("Segoe UI", 10))
        self.followup_text.grid(row=5, column=1, columnspan=2, sticky="ew", **pad)

        buttons = ttk.Frame(self.root, padding=(10, 0))
        buttons.pack(fill="x")
        self.run_btn = ttk.Button(buttons, text="▶  Run agent", command=self._start)
        self.run_btn.pack(side="left")
        self.followup_btn = ttk.Button(buttons, text="↻  Apply follow-up", command=self._start_followup)
        self.followup_btn.pack(side="left", padx=6)
        self.stop_btn = ttk.Button(buttons, text="■  Stop", command=self._stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        ttk.Button(buttons, text="Open output folder", command=self._open_output).pack(side="left", padx=6)
        self.play_btn = ttk.Button(buttons, text="Run generated app", command=self._run_generated)
        self.play_btn.pack(side="left", padx=6)
        ttk.Button(buttons, text="Cost ledger", command=self._open_ledger).pack(side="right")

        self.status_var = tk.StringVar(value="Ready.")
        self.spent_var = tk.StringVar()
        status = ttk.Frame(self.root, padding=(10, 6))
        status.pack(fill="x")
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        ttk.Label(status, textvariable=self.spent_var, font=("Segoe UI", 10, "bold")).pack(side="right")

        self.log = ScrolledText(self.root, wrap="word", font=("Consolas", 10), state="disabled")
        self.log.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _file_row(self, parent, row, label, var, file: bool):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=6, pady=4)
        ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", padx=6, pady=4)

        def browse():
            if file:
                path = filedialog.askopenfilename(filetypes=[("Markdown", "*.md"), ("All files", "*.*")])
            else:
                path = filedialog.askdirectory()
            if path:
                var.set(path)

        ttk.Button(parent, text="Browse…", command=browse).grid(row=row, column=2, sticky="w", padx=6)

    # ---------------------------------------------------------------- actions
    def _toggle_key(self):
        self.key_entry.config(show="" if self.key_entry.cget("show") else "•")

    def _validate(self, followup: bool = False):
        problems = []
        if not self.key_var.get().strip():
            problems.append("Enter your DeepSeek API key.")
        if followup:
            if not (Path(self.out_var.get()) / "main.py").is_file():
                problems.append("No generated project in the output folder yet (main.py not found). "
                                "Use Run agent first.")
            if not self.followup_text.get("1.0", "end").strip():
                problems.append("Write the follow-up instructions first.")
        else:
            for name, var in (("Documentation", self.doc_var), ("Views", self.views_var)):
                if not Path(var.get()).is_file():
                    problems.append(f"{name} file not found: {var.get()}")
        if not self.out_var.get().strip():
            problems.append("Choose an output folder.")
        try:
            budget = float(self.budget_var.get())
            steps = int(self.steps_var.get())
            if not (0 < budget <= 1.0) or steps < 1:
                raise ValueError
        except ValueError:
            problems.append("Budget must be between 0 and 1 USD, and max steps a positive number.")
        if problems:
            messagebox.showerror(APP_TITLE, "\n".join(problems))
            return None
        out = Path(self.out_var.get())
        if not followup and out.exists() and any(p.name not in ("docs", ".agent") for p in out.iterdir()):
            if not messagebox.askyesno(APP_TITLE, f"{out} is not empty. The agent may overwrite files "
                                                  "there. Continue?"):
                return None
        return budget, steps

    def _start_followup(self):
        self._start(followup=True)

    def _start(self, followup: bool = False):
        checked = self._validate(followup)
        if not checked:
            return
        budget, steps = checked
        self._save_settings()
        config = AgentConfig(api_key=self.key_var.get().strip(), budget_usd=budget,
                             max_steps=steps, thinking=self.thinking_var.get())
        self._clear_log()
        self.last_run_usd = 0.0
        self._set_running(True)
        self.status_var.set("Running…")

        # Read every Tkinter value HERE, on the main thread: the worker thread must not touch Tkinter.
        doc, views, out = self.doc_var.get(), self.views_var.get(), self.out_var.get()
        instructions = self.followup_text.get("1.0", "end").strip()
        if followup:
            self._append(f"== Follow-up round on {out}\n{instructions}\n")

        def work():
            try:
                common = dict(on_event=lambda k, d: self.events.put((k, d)), ledger_path=self.ledger_path,
                              on_agent=lambda a: setattr(self, "agent", a))
                if followup:
                    result = run_followup(out, instructions, config, **common)
                else:
                    result = run_pipeline(doc, views, out, config, **common)
                self.events.put(("done", {"status": result.status, "files": result.files_written}))
            except Exception as e:  # show any crash in the GUI instead of losing it
                self.events.put(("crash", {"error": f"{type(e).__name__}: {e}"}))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _stop(self):
        if self.agent:
            self.agent.stop_requested = True
            self.status_var.set("Stopping after the current step…")

    def _open_output(self):
        out = Path(self.out_var.get())
        if out.exists():
            self._open_path(out)
        else:
            messagebox.showinfo(APP_TITLE, "The output folder does not exist yet.")

    def _run_generated(self):
        main = Path(self.out_var.get()) / "main.py"
        if not main.is_file():
            messagebox.showinfo(APP_TITLE, f"No generated app yet ({main} not found).")
            return
        # Same interpreter as the agent: inside the .exe this is "DeepSeekCodeAgent.exe --python".
        subprocess.Popen(python_command() + [str(main)], cwd=main.parent)
        self._append(f"\n== Started generated app: {main}")

    def _open_ledger(self):
        if self.ledger_path.exists():
            self._open_path(self.ledger_path)
        else:
            messagebox.showinfo(APP_TITLE, f"No runs recorded yet.\n{self.ledger_path}")

    @staticmethod
    def _open_path(path: Path):
        if os.name == "nt":
            os.startfile(path)  # noqa: S606 - opens Explorer / the default editor
        else:
            subprocess.Popen(["xdg-open", str(path)])

    # ---------------------------------------------------------------- events from the worker
    def _poll_events(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "done":
                    self.status_var.set(f"Finished: {data['status']} - {len(data['files'])} files written.")
                    self._set_running(False)
                elif kind == "crash":
                    self._append(f"\n== CRASH: {data['error']}")
                    self.status_var.set("Stopped with an error (see log).")
                    self._set_running(False)
                else:
                    self._append(format_event(kind, data))
                    if kind == "llm":
                        self.status_var.set(f"Step {data['step']}: {', '.join(data['tool_calls']) or 'thinking'}")
                        self.last_run_usd = data["spent_run"]
                        self._show_spent(data["spent_run"], data["spent_all"])
                    if kind == "end":
                        self._refresh_spent()
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _refresh_spent(self):
        total = CostLedger(self.ledger_path).total_usd if self.ledger_path.exists() else 0.0
        self._show_spent(self.last_run_usd, total)

    def _show_spent(self, run, total):
        try:
            budget = f"{float(self.budget_var.get()):.2f}"
        except ValueError:
            budget = self.budget_var.get()
        run_text = f"this run ${run:.4f}   |   " if run is not None else ""
        self.spent_var.set(f"{run_text}all runs ${total:.4f} of ${budget}")

    # ---------------------------------------------------------------- helpers
    def _append(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def _clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

    def _set_running(self, running: bool):
        self.run_btn.config(state="disabled" if running else "normal")
        self.followup_btn.config(state="disabled" if running else "normal")
        self.stop_btn.config(state="normal" if running else "disabled")
        if not running:
            self.agent = None

    def _load_settings(self) -> dict:
        try:
            return json.loads(settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_settings(self):
        data = {"doc": self.doc_var.get(), "views": self.views_var.get(), "out": self.out_var.get(),
                "budget": float(self.budget_var.get()), "max_steps": int(self.steps_var.get()),
                "thinking": self.thinking_var.get()}
        if self.remember_var.get():
            data["api_key"] = self.key_var.get().strip()  # stored only on this PC, in the user's profile
        settings_path().write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_TITLE, "The agent is still running. Quit anyway?"):
                return
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista" if os.name == "nt" else "clam")
    except tk.TclError:
        pass
    AgentApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
