# tersecode

A minimal coding agent for the terminal. About 530 lines of Python in four files, two
dependencies (`prompt-toolkit` and `rich`), and it works with any OpenAI-compatible API.

It runs in yolo mode: no permission prompts and no sandbox. The model can run any
command and edit any file you can, so use it in a folder you trust.

## Install

Needs Python 3.10+ and [uv](https://docs.astral.sh/uv/).

```
uv tool install git+https://github.com/Manitchahar/tersecode
```

This puts a `terse` command on your PATH. To run it from a clone without installing,
use `uv run terse` inside the repo.

## Configure

Put your endpoint, key and model in `~/.terse/config`. Real environment variables
take priority over this file. Set `TERSE_HOME` to keep everything somewhere else.

```
BASE_URL=https://api.sarvam.ai/v1
API_KEY=your-key
MODEL=sarvam-105b
```

Optional settings:

| Variable | Default | What it does |
|---|---|---|
| `CONTEXT_WINDOW` | `128000` | The model's context size in tokens. Compaction runs before any request that would leave less than `MAX_TOKENS` (at most a quarter of the window) free. |
| `MAX_TOKENS` | `32000` | Longest reply the model may write. Some APIs cut replies short without it. |

## Use

Run `terse` in the folder you want to work in, then type what you want done.

```
terse            # start a new chat
terse --resume   # continue the last chat in this folder
```

| Key or command | What it does |
|---|---|
| Enter | Send |
| Alt-Enter | New line |
| Ctrl-C | Stop the current turn (the chat stays usable); at an empty prompt, quit |
| Ctrl-D | Quit and show token totals |
| `/rewind` | Go back to before an earlier prompt |
| `/sessions` | Open a past chat from this folder |
| `/compact` | Fold old history into a summary to free up the context window |

Tab completes slash commands.

## Tools

The model has four tools:

- `bash`: runs a command and returns its output and exit code (60 s timeout). On
  Windows it uses the Git Bash that ships with Git.
- `read_file`: reads a file.
- `write_file`: creates or overwrites a file, making any missing folders.
- `str_replace`: replaces exact text in a file. Each match keeps its own line endings,
  so CRLF files stay CRLF.

Long output is cut from the middle, keeping the head and the tail.

## How it works

```
tersecode/
  run.py    the turn loop, compaction, /rewind /sessions /compact, --resume
  wire.py   settings, the HTTP call to /chat/completions with retries, the four tools
  log.py    the chat file on disk
  term.py   what you see and type
  prompts/  system.md, compact.md, handoff.md
```

- **Turns**: the chat goes to the model, tool calls run, their results go back,
  and this repeats until the model answers without tools. Each prompt carries the
  time and git branch in front, never rewritten, so the provider's prompt cache stays warm.
- **Compaction**: before any request that would not fit, older history is folded into
  a summary by the model. It never splits a tool call from its results, and the task
  you gave is carried over word for word.
- **Chats**: each chat is an append-only `.tlog` file in
  `~/.terse/chats/<folder>/`, one JSON record per line: `m` new messages,
  `r` rewind, `c` the chat after compaction. A tool round is written only once all its
  results are in, so a crash or Ctrl-C never leaves half a round behind.
