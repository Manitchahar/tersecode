# tersecode

A minimal, fast, zero-dependency coding agent for the terminal. **278 lines** of pure
Python stdlib in one file (`tersecode/run.py`), zero external packages, and works with
any OpenAI-compatible API.

It runs in yolo mode: no permission prompts and no sandbox. The model can run any
command and edit any file you can, so use it in a folder you trust.

## Install

Needs Python 3.10+. No third-party dependencies.

```bash
uv tool install git+https://github.com/Manitchahar/tersecode
```

Or run straight from a clone with plain Python:

```bash
python -m tersecode.run
```

## Configure

Put your endpoint, key, and model in `~/.terse/config` (kept out of child shell
environments so `bash` never inherits `API_KEY`). Real environment variables override
the file. Set `TERSE_HOME` to store config, chats, and spilled outputs elsewhere.

```ini
# Sarvam
BASE_URL=https://api.sarvam.ai/v1
API_KEY=your-key
MODEL=sarvam-105b

# Or Google AI Studio (OpenAI-compatible)
# BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
# API_KEY=your-key
# MODEL=gemini-3.5-flash-lite
```

| Variable | Default | What it does |
|---|---|---|
| `CONTEXT_WINDOW` | `128000` | Model context window in tokens. Auto-compaction runs before overflow and reactively on HTTP 400/413 context-length errors. |
| `MAX_TOKENS` | `32000` | Max completion tokens requested per reply. |

## Use

```bash
terse            # start a new chat
terse --resume   # continue the last non-empty chat in this folder
```

| Key or command | What it does |
|---|---|
| Enter | Send (end a line with `\` for multiline) |
| Ctrl-C | Stop the current turn (or clear multiline input); at an empty prompt, quit |
| Ctrl-D | Quit and show session token totals |
| `/compact` | Fold older history into a summary to free up context |

## Design & Speed

Everything lives in `tersecode/run.py` (**278 lines**, stdlib only, 24-bit ANSI copper-rail UI):

- **Three tools** (FreeHand-informed):
  - `bash`: persistent shell (~0.9 ms/call on Windows Git Bash) for reading, searching,
    and running commands, with model-chosen `timeout_s` (1–600 s), Win32
    `KILL_ON_JOB_CLOSE` Job Objects / POSIX process-group cleanup, and clipped outputs
    (>10,000 chars) spilled to `~/.terse/out/` with the file path in the clip notice.
  - `write_file`: byte-exact UTF-8 file creation/overwrite.
  - `str_replace`: exact match replacement that preserves per-match CRLF/LF line endings.
- **Fast local path:**
  - Zero external imports (~69 ms startup vs ~476 ms with `rich` + `prompt-toolkit`).
  - Persistent HTTP/1.1 keep-alive connections across tool rounds, with automatic
    stale-socket reconnect, `Retry-After` backoff (capped at 60 s), HTTP 200 error &
    malformed-choice retries, silent empty-reply retries, and query-bearing `BASE_URL`
    support.
  - Direct `.git/HEAD` branch lookup (~0.2 ms, no `git` subprocess) prepended once per
    user turn so provider prompt caches stay warm (~90%+ in multi-turn sessions).
- **Crash-safe chats:** append-only `.tlog` files in `~/.terse/chats/<folder>/` (`m`
  tool rounds saved only once all results arrive, `c` compaction snapshots, legacy `r`
  rewinds). `--resume` skips torn logs, refreshes the system prompt, and trims old tool
  outputs.
