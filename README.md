# DeepSeek Code Agent

A simplified Claude-Code-style coding agent. It reads an architecture specification and
generates a complete project (source, tests, README) by calling DeepSeek V4 Pro through the
official DeepSeek API, with a hard spending limit under US$1 per run.

> Status: the agent core, command line, spec preprocessor, and Windows GUI (.exe) are done.
> Generating the Space Fractions game is next.

## How it works

```
 task + spec ──► Agent loop ──► DeepSeek V4 Pro (OpenAI-compatible API)
                    ▲  │             │ answers with tool calls
                    │  ▼             ▼
               tool results ◄── Workspace tools: read_file, write_file, edit_file,
                                 list_dir, run_command, finish
```

1. The loop sends the conversation (system prompt, task, all earlier steps) plus the tool
   descriptions to the model.
2. The model replies with *tool calls* (for example `write_file` or `run_command`).
3. The loop runs each tool inside the output folder and appends the result to the conversation.
4. This repeats until the model calls `finish`, or a limit stops it: budget, step count, or the
   user.

| File | Role |
|---|---|
| `agent/loop.py` | The agent loop, limits, and event log |
| `agent/llm.py` | DeepSeek API wrapper (OpenAI SDK, `base_url=https://api.deepseek.com`) |
| `agent/tools.py` | Tools, the path sandbox, and the command deny-list |
| `agent/cost.py` | Token and cost accounting (peak and off-peak), plus the budget guard |
| `agent/ledger.py` | Spending across all runs (`cost_ledger.json`) |
| `agent/config.py` | Model, prices, and limits |
| `agent/prompts.py` | System prompt |
| `run_agent.py` | Command-line entry point |
| `app.py` | Tkinter desktop app (also the `--python` runner inside the .exe) |
| `agent/pipeline.py`, `agent/task_builder.py` | Inputs → spec → task → agent |
| `agent/pyrunner.py` | Built-in Python runner for the .exe |
| `build_exe.ps1` | PyInstaller build script |
| `preprocess/` | Markdown and PlantUML parsers, spec builder, consistency checks |
| `preprocess_spec.py` | Command line for the spec converter |

### Cost control
- **One budget for all runs:** `cost_ledger.json` keeps the spending of every run, and is updated
  after each call. The $0.90 limit (default) applies to all runs together, not to each run.
- **Pre-call guard:** before every call, the agent estimates the worst case (peak price, no cache,
  maximum output). It stops if that call could take the all-runs total over the budget.
- **Real accounting:** after every call, it reads the token counts DeepSeek reports
  (`prompt_cache_hit_tokens`, `prompt_cache_miss_tokens`, `completion_tokens`) and prices them.
- **Cache-friendly history:** messages are only ever appended, so each request shares its prefix
  with the one before it, and DeepSeek bills the repeated part at the cache-hit price, which is
  30 times cheaper.
- **`edit_file`:** the model can fix a few lines instead of rewriting the whole file.
- **Truncation:** tool output is cut to 8,000 characters, keeping the start and the end.

### Safety
File tools refuse any path outside the output folder. `run_command` blocks some dangerous or
network commands and has a timeout. That deny-list is a safety net, not a full sandbox.

## Spec preprocessing (Markdown + PlantUML to JSON)

```
inputs/Architecture_Documentation.md ─┐   preprocess/        ┌─► inputs/spec.json
inputs/Architecture_View.md ──────────┴─► (no LLM, no cost) ─┘   (input for the agent)
```

`python preprocess_spec.py` converts both inputs into one JSON file with:

- **Requirements:** from the traceability matrix, with type (FR/NFR/ASR), diagrams, components and
  artifacts.
- **Components:** responsibilities, technology options with justifications, recommended stack, API
  contracts (OpenAPI, protobuf), and SQL schema.
- **Diagrams:** all 13 PlantUML blocks (11 kinds): actors, use cases, classes with attributes and
  methods, states and transitions, activity flow, sequence messages, packages, components and nodes.
  Each block keeps its original source.
- **Sections E–K:** operations, security, observability, testing, migration and trade-offs, plus
  assumptions, open questions and deliverables.
- **Consistency issues:** gaps and contradictions in the specification, found before any code is
  generated.

The conversion is deterministic code rather than an LLM call. It is free and reproducible, the tests
check it against the real inputs, and any PlantUML line it does not recognise is reported, never
silently dropped.

Issues found in the Task 1 specification:

| Check | Finding |
|---|---|
| traceability | ASR-2 (security) is used in the document but has no row in the traceability matrix |
| artifacts | ASR-1 points to `sql/question_ddl.sql`, but the deliverables list `sql/game_ddl.sql` |
| components | `AdminComponent` is in the component diagram but not described in the documentation |
| traceability | Use cases View Score, Update Questions and View Help have no requirement |
| design | QuestionComponent and UserComponent have no detailed design (stack, API, schema) |
| sre | An SLO of 99.99% implies a 0.01% error budget, but the document states 1% |
| completeness | The testing matrix (section H) has only empty cells |

## Desktop app (`app.py` → `DeepSeekCodeAgent.exe`)

A Tkinter window with the API key (masked; optionally remembered in the user's profile), the two
architecture files, the output folder, the budget, Run and Stop buttons, a live log, and spending
for this run and for all runs. **Run generated app** starts the generated `main.py`.

```
inputs ─► preprocess (spec.json) ─► task prompt ─► agent loop ─► generated project
            agent/pipeline.py         agent/task_builder.py
```

The agent runs in a background thread, and its events reach the window through a queue, because
Tkinter may only be used from the main thread.

**No Python needed on the target PC.** The .exe contains Python and doubles as an interpreter:
`DeepSeekCodeAgent.exe --python -m pytest -q` or `--python main.py` (see `agent/pyrunner.py`).
`run_command` automatically rewrites `python ...` and `pytest ...` to this form, so the agent can
test the code it generates, and the user can start the generated game, on a machine without Python.

Build it (Windows, project virtual environment active):

```powershell
powershell -ExecutionPolicy Bypass -File build_exe.ps1     # -> dist\DeepSeekCodeAgent.exe
```

The spending ledger and the settings are kept in `%APPDATA%\DeepSeekCodeAgent\`, shared by the
command line and the .exe.

## Run it (Windows, Python 3.10+)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q                      # offline tests, no API cost
python preprocess_spec.py                # inputs/*.md -> inputs/spec.json
$env:DEEPSEEK_API_KEY = "sk-..."         # your key; never commit it
python run_agent.py --task-file examples/smoke_task.md --out output/smoke
```

The run prints every step with its cost and writes a JSONL log next to the output folder
(`output/smoke_log.jsonl`).
