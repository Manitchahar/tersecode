"""Chats on disk: one append-only .tlog file per chat, replayed into a message list."""
import hashlib
import json
import time
from pathlib import Path

from .wire import HOME

HERE = Path.cwd().resolve()
FOLDER = HOME / "chats" / f"{HERE.name}-{hashlib.sha1(str(HERE).encode()).hexdigest()[:6]}"
ENV_END = "\n</env>\n\n"
SUMMARY, SUMMARY_END = "<terse-summary>", "</terse-summary>"  # a tag no prompt or note is likely to contain
chat, saved = time.strftime("%Y%m%d-%H%M%S"), 0


def _append(op, value, count):  # one line per record, its value always a JSON list: a record torn by a crash never parses
    global saved
    FOLDER.mkdir(parents=True, exist_ok=True)
    with open(FOLDER / f"{chat}.tlog", "a", encoding="utf-8") as f:
        f.write(f"\n{op} {json.dumps(value)}")  # newline first, so a torn record never swallows the next
    saved = count


def save(messages):  # m: the new messages, whole tool rounds together
    if len(messages) > saved:
        _append("m", messages[saved:], len(messages))


def rewind(count):  # r: keep only the first count messages
    _append("r", [count], count)


def replace(messages):  # c: the whole chat, after compaction
    _append("c", messages, len(messages))


def load(name):
    messages = []
    for line in (FOLDER / f"{name}.tlog").read_text(encoding="utf-8").splitlines():
        op, _, data = line.partition(" ")
        try:
            value = json.loads(data)
        except json.JSONDecodeError:
            continue  # a line cut short when the process died
        if not isinstance(value, list):
            continue  # not a record this version wrote
        if op == "m":
            messages += value
        elif op == "r":
            del messages[value[0]:]
        elif op == "c":
            messages = list(value)
    return messages


def resume(name):  # switches to the chat only if it has something in it
    global chat, saved
    if messages := load(name):
        chat, saved = name, len(messages)
    return messages


def chats():  # newest first
    return sorted(FOLDER.glob("*.tlog"), key=lambda p: p.stat().st_mtime, reverse=True)


def typed(content):  # what the user typed, without the env block in front
    content = str(content or "")
    return content.split(ENV_END, 1)[-1] if content.startswith("<env>") else content


def title(messages):
    first = next((m for m in messages if m["role"] == "user" and not str(m.get("content")).startswith(SUMMARY)), None)
    return " ".join(typed(first["content"]).split())[:60] if first else "(empty)"


def floor(messages):  # index just past the newest summary: nothing before it is rewound or trimmed
    return next((i + 1 for i in range(len(messages) - 1, -1, -1)
                 if messages[i]["role"] == "user" and str(messages[i].get("content")).startswith(SUMMARY)), 0)


def size(message):  # reasoning sent back is not counted as prompt tokens
    return len(json.dumps({k: v for k, v in message.items() if k != "reasoning_content"}))


def shrink(messages):  # an opened chat has a cold cache anyway, so old tool output goes down to a stub
    for m in messages[floor(messages):]:
        text = m.get("content") or ""
        if m["role"] == "tool" and len(text) > 300 and "[trimmed:" not in text:
            m["content"] = text[:300] + f"\n\n[trimmed: {len(text) - 300} more chars. Run it again if you need them.]"
