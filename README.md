# tersecode

A minimal, fast, zero-dependency coding agent for the terminal. About 275 lines of
Python in one file (`tersecode/run.py`), zero external dependencies, and works with any
OpenAI-compatible API.

It runs in yolo mode: no permission prompts and no sandbox. The model can run any
command and edit any file you can, so use it in a folder you trust.

## Install

Needs Python 3.10+ and [uv](https://docs.astral.sh/uv/) (or plain Python).

```
uv tool install git+https://github.com/Manitchahar/tersecode
```

This puts a `terse` command on your PATH. To run it from a clone without installing,
use `uv run terse` (or `python -m tersecode.run`) inside the repo.

## Configure

Put your endpoint, key and model in `~/.terse/config` (kept out of child shell
environments so `bash` never sees `API_KEY`). Real environment variables take priority.
Set `TERSE_HOME` to keep everything somewhere else.

```
BASE_URL=https://api.sarvam.ai/v1
API_KEY=your-key
MODEL=sarvam-105b
```

| Variable | Default | What it does |
|---|---|---|
| `CONTEXT_WINDOW` | `128000` | Model context size in tokens. Auto-compaction runs before overflow (and reactively on HTTP 400/413 overflow). |
| `MAX_TOKENS` | `32000` | Longest reply the model may write. |

## Use

```
terse            # start a new chat
terse --resume   # continue the last chat in this folder
```

| Key or command | What it does |
|---|---|
| Enter | Send (end a line with `\` for multiline) |
| Ctrl-C | Stop the current turn (the chat stays usable); at an empty prompt, quit |
| Ctrl-D | Quit and show token totals |
| `/compact` | Fold old history into a summary to free up the context window |

## Tools & Architecture

Everything lives in `tersecode/run.py` (~275 lines, stdlib only):

- **Three tools:** `bash` (persistent shell for sub-millisecond commands, model-chosen
  `timeout_s` 1–600s, Windows Job Objects / POSIX process-group cleanup, clipped outputs
  spilled to `~/.terse/out/`), `write_file`, and CRLF-preserving `str_replace`.
- **Fast local path:** zero external imports, persistent HTTP/1.1 keep-alive connections
  with retries (`Retry-After` cap + HTTP 200 error & empty-reply retry), direct
  `.git/HEAD` reading without spawning `git`, and prompt-cache-friendly `<env>` headers.
- **Crash-safe chats:** append-only `.tlog` files in `~/.terse/chats/<folder>/` (`m`
  tool rounds saved only when complete, `c` compaction snapshots, legacy `r` rewinds).
