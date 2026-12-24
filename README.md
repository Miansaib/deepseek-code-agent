# DeepSeek Code Agent

A simplified Claude-Code-style coding agent, packaged as a Windows desktop application. It reads an
architecture specification (Markdown plus PlantUML), converts it to structured JSON, and generates
a complete, tested project by calling **DeepSeek V4 Pro** through the official DeepSeek API, with a
hard spending limit below US$1 for **all runs together**.

The example input is the *Space Fractions* specification (a fraction game for grade 6). The agent
generated it as a working Tkinter desktop game, with 54 tests and a SQLite question store.

- **Demo video:** https://youtu.be/yGb1tTuRNbE
- **Download:** [`DeepSeekCodeAgent.exe`, release v1.0.0](https://github.com/Miansaib/deepseek-code-agent/releases/tag/v1.0.0).
  It runs on Windows without Python.
- **Generated game:** [github.com/Miansaib/space-fractions](https://github.com/Miansaib/space-fractions),
  including the agent's step-by-step log (`.agent/run_log.jsonl`)

## Results

Every run of the agent, with its real cost as recorded in the cost ledger. DeepSeek's own usage
page matched the agent's token count exactly (5,814 tokens for the first run).

| Run | What it did | Steps | Cost (USD) |
|---|---|---|---|
| Smoke test | Small fraction utility and its tests | 4 | 0.0024 |
| Run 1 | Full Space Fractions game: 56 tests passed, **but the game crashed on start** (wrong import) | 19 | 0.0564 |
| Run 2 | Regenerated with the new verification gate: gate passed, all screens work | 28 | 0.0632 |
| Follow-up | Review feedback: intro click, admin layout, database location; all fixed | 19 | 0.0249 |
| **Total** | | **70** | **0.1468 of the 1.00 limit** |

Run 1 is the reason the agent has a verification gate (see below). Its passing unit tests did not
prove that the application starts.

## Quick start

**Desktop app.** Double-click `DeepSeekCodeAgent.exe`, then:
1. Enter your DeepSeek API key (or set `DEEPSEEK_API_KEY` beforehand; the field is masked).
2. Choose the architecture documentation and views (the example files are pre-filled).
3. Choose an output folder, and press **Run agent**.
4. Optional: write review feedback in **Follow-up instructions** and press **Apply follow-up**.
5. **Run generated app** starts the generated `main.py`, using the Python inside the .exe.

**From source** (Windows, Python 3.10+):

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q                      # 46 offline tests, no API cost
python app.py                            # the desktop app
python run_agent.py --task-file examples/smoke_task.md --out output/smoke   # command line
powershell -ExecutionPolicy Bypass -File build_exe.ps1                      # build the .exe
```

## How it works

```
Architecture_Documentation.md ─┐   preprocess/            docs/spec.json
Architecture_View.md ──────────┴─► (no LLM, no cost) ──►  + 10 consistency issues
                                                               │
                                       agent/task_builder.py   ▼
                                       task prompt: spec + target platform + rules
                                                               │
            ┌──────────────────────── agent loop ─────────────▼───────────────────────┐
            │  messages ──► DeepSeek V4 Pro ──► tool calls ──► tools run in workspace  │
            │     ▲                                                  │                 │
            │     └────────────────── tool results ◄────────────────┘                 │
            │  budget check before every call · cost ledger after every call          │
            │  finish ──► verification gate (tests + app start-up) ──► accept / reject │
            └──────────────────────────────────────────────────────────────────────────┘
                                                               │
                                                     generated project
```

### 1. Specification preprocessing (`preprocess/`)
Deterministic parsers turn the two Markdown files into one JSON spec: requirements from the
traceability matrix, components with technology options, APIs and SQL schemas, and all
13 PlantUML diagrams (actors, use cases, classes, states and transitions, activity flow,
sequence messages, packages, components, nodes). Using code instead of an LLM call makes this
step free and reproducible, and testable against the real input. Any PlantUML line the parser
does not recognise is reported, not dropped.

The preprocessor also checks the specification and found **10 issues** in the Task 1 documents:

| Check | Finding |
|---|---|
| traceability | ASR-2 (security) is used in the document but has no row in the traceability matrix |
| artifacts | ASR-1 points to `sql/question_ddl.sql`, but the deliverables list `sql/game_ddl.sql` |
| components | `AdminComponent` is in the component diagram but not described in the documentation |
| traceability | Use cases View Score, Update Questions and View Help have no requirement |
| design | QuestionComponent and UserComponent have no detailed design (stack, API, schema) |
| sre | An SLO of 99.99% implies a 0.01% error budget, but the document states 1% |
| completeness | The testing matrix (section H) has only empty cells |

The agent receives these issues and documents how it handled each one in the generated README.

### 2. The agent loop (`agent/loop.py`)
The same pattern as Claude Code: the model decides, the program acts.

1. The conversation (system prompt, task, all earlier steps) and the tool descriptions go to the model.
2. The model answers with tool calls, for example `write_file` or `run_command`.
3. The loop runs each tool in the workspace and appends the results to the conversation.
4. This repeats until the model calls `finish` and the verification gate accepts, or a limit
   stops it (budget, step count, or the Stop button).

Malformed tool arguments, unknown tools and failing commands go back to the model as text, so it
can correct itself instead of crashing the run.

### 3. Tools (`agent/tools.py`)

| Tool | Purpose |
|---|---|
| `list_dir` | Project tree, three levels deep |
| `read_file` | Whole file, or a line range (`offset`, `limit`) for large files |
| `search_files` | Regex search across files; works on Windows without `grep` |
| `write_file` | Create or replace a file |
| `edit_file` | Replace one exact snippet; much cheaper than rewriting the file |
| `run_command` | Run a shell command (tests) with a timeout |
| `finish` | Declare the task complete; triggers the verification gate |

File tools refuse any path outside the workspace. `run_command` blocks some dangerous and network
commands and has a timeout. That deny-list is a safety net, not a full sandbox. The system prompt
names the real OS and shell, because the model otherwise guessed Unix commands on Windows.

### 4. Verification gate (`agent/verify.py`)
When the model calls `finish`, the program does not take its word for it. It runs the test suite
itself, then **starts `main.py` for 8 seconds**. If the app crashes, exits immediately, or prints a
traceback (for example in a timer callback), `finish` is rejected, and the report goes back to the
model to fix. It plays the role that stop hooks play in Claude Code.

Tested on real output: the gate rejects the original run 1 game with its exact `ImportError`, and
accepts it once that import is fixed.

### 5. Follow-up round (`agent/pipeline.py: run_followup`)
A human reviews the result and writes feedback. The agent reopens the existing project, reads only
what it needs, makes targeted `edit_file` changes, keeps tests and README consistent, and passes
the same gate. The follow-up above cost $0.025, against about $0.06 for regenerating the project.

### 6. Cost control (`agent/cost.py`, `agent/ledger.py`)
- **One budget for all runs:** a ledger in `%APPDATA%\DeepSeekCodeAgent\cost_ledger.json` records
  every run and is updated after every call, so even a crashed run is counted. Default limit: $0.90.
- **Pre-call guard:** before each call, the worst case (peak price, no cache, maximum output) must
  fit in the remaining budget.
- **Real accounting:** cache-hit, cache-miss and output tokens from DeepSeek's response, priced at
  the current peak or off-peak rate (prices in `agent/config.py`).
- **Cache-friendly history:** messages are only appended, so each request starts with the previous
  one, and DeepSeek bills the repeated part at the cache-hit rate (30 times cheaper). In run 2,
  543,232 of 554,217 input tokens (98%) were cache hits.
- **`edit_file`** for small fixes, and long command output trimmed to its start and end.

### 7. A desktop app that needs no Python (`app.py`, `agent/pyrunner.py`)
The Tkinter window runs the agent in a background thread, and events reach the window through a
queue (Tkinter may only be used from the main thread). PyInstaller packs everything into one .exe.

The generated project must still be tested and started on a PC without Python. So the .exe doubles
as an interpreter: `DeepSeekCodeAgent.exe --python -m pytest -q` or `--python main.py`.
`run_command` rewrites `python ...` and `pytest ...` to that form automatically. In this mode a
crash prints a normal traceback and exits with code 1. Without that, a windowed .exe opens an error
dialog, and the agent would hang until its timeout.

## Design decisions

- **Python desktop game instead of the documented web stack.** The specification prescribes
  Node.js, PostgreSQL, Redis and microservices in the cloud. The task requires a desktop
  application, and Prof. Liang allowed any language. The generated game keeps the logical
  architecture: separate Game, Question, User and Admin components with explicit interfaces, the
  same states and flows, SQLite for durable questions (ASR-1), and a salted-hash admin PIN (ASR-2).
  The generated README lists each deviation.
- **Deterministic preprocessing instead of an LLM:** free, reproducible and testable (see above).
- **Thinking mode off by default:** fewer output tokens; the checkbox turns it on. With thinking and
  tools, DeepSeek requires `reasoning_content` to be sent back, and the client keeps it.
- **Tkinter for the agent's own GUI:** part of Python, small .exe, simple to explain.

## Project layout

| Path | Role |
|---|---|
| `app.py` | Desktop app; also the `--python` runner inside the .exe |
| `run_agent.py` | Command-line entry point |
| `agent/loop.py` | Agent loop, limits, finish gate, event log |
| `agent/llm.py` | DeepSeek client (OpenAI SDK, `base_url=https://api.deepseek.com`) |
| `agent/tools.py` | Tools, path sandbox, command deny-list |
| `agent/prompts.py` | System prompt with the real platform |
| `agent/task_builder.py` | Task prompts for generation and follow-up |
| `agent/pipeline.py` | Inputs → spec → task → agent; follow-up round |
| `agent/verify.py` | Verification gate |
| `agent/cost.py`, `agent/ledger.py` | Cost accounting, budget across runs |
| `agent/pyrunner.py` | Built-in Python runner for the .exe |
| `agent/config.py`, `agent/paths.py`, `agent/events.py` | Settings, prices, file locations, log text |
| `preprocess/` | Markdown and PlantUML parsers, spec builder, consistency checks |
| `inputs/` | The Task 1 architecture files and the generated `spec.json` |
| `tests/` | 46 offline tests (fake model, mocked HTTP, real input files) |
| `build_exe.ps1` | PyInstaller build with a self-test |

## Testing
`python -m pytest -q` runs 46 tests without network access or API cost: tools and the sandbox, cost
arithmetic and peak hours, the budget guard and ledger, the agent loop with a scripted fake model,
the DeepSeek client against a mocked HTTP server, the preprocessor on the real Task 1 files, the
`--python` runner, the pipeline, the verification gate, and the follow-up round. The GUI was also
driven end to end under a virtual display.

## Known limitations
- The command deny-list is not a sandbox; a determined command can still reach outside the workspace.
- The verification gate checks start-up, not every click. Deeper UI paths depend on the generated
  UI smoke test and on human review (the follow-up round).
- Peak-hour detection does not know the Chinese public-holiday calendar, so it overestimates cost on
  those days (the safe direction).
- Results vary between runs, as with any LLM; the gate and the follow-up round make that manageable.
