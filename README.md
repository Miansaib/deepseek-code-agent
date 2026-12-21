# DeepSeek Code Agent

A simplified Claude-Code-style coding agent. It reads an architecture specification and
generates a complete project (source, tests, README) by calling DeepSeek V4 Pro through the
official DeepSeek API, with a hard spending limit under US$1 per run.

> Status: **Day 1** — the agent core and the command line. Spec preprocessing, the Windows GUI
> (.exe), and the Space Fractions generation come next.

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
| `agent/config.py` | Model, prices, and limits |
| `agent/prompts.py` | System prompt |
| `run_agent.py` | Command-line entry point |

### Cost control
- **Pre-call guard:** before every call, the agent estimates the worst case (peak price, no cache,
  maximum output). It stops if that call could take the total over the budget (default $0.90).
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

## Run it (Windows, Python 3.10+)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q                      # offline tests, no API cost
$env:DEEPSEEK_API_KEY = "sk-..."         # your key; never commit it
python run_agent.py --task-file examples/smoke_task.md --out output/smoke
```

The run prints every step with its cost and writes a JSONL log next to the output folder
(`output/smoke_log.jsonl`).
