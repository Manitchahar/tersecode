"""Everything the user sees and types: a flat transcript on a copper rail."""
import json
import re
import sys

from rich.console import Console
from rich.padding import Padding
from rich.text import Text

from .log import SUMMARY, SUMMARY_END, typed
from .wire import HOME

for stream in (sys.stdout, sys.stderr):  # a cp1252 console must not crash on an emoji
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(errors="replace")
if sys.platform == "win32":  # the classic console starts without ANSI: no true colour, and clearing the screen fails
    from ctypes import byref, c_ulong, windll

    if windll.kernel32.GetConsoleMode(windll.kernel32.GetStdHandle(-11), byref(mode := c_ulong())):
        windll.kernel32.SetConsoleMode(windll.kernel32.GetStdHandle(-11), mode.value | 4)  # 4: VT processing
YOU, AGENT, TOOL, RAIL, MORE, HEAD = (
    "› ◆ ┃ │ … ▸" if "utf" in (sys.stdout.encoding or "").lower() else "> * | | ... >").split()
COPPER, TEAL, LILAC, DIM = "#e07a50", "#2dd4bf", "#a78bfa", "#9a8f84"
out = Console(highlight=False)
totals, inputs = {}, {}


def note(text, style=DIM):
    out.print()
    out.print(Text(text, style=style))


def banner():
    out.print()
    out.print(Text.assemble((f"{HEAD} terse", f"bold {COPPER}"), ("   yolo mode · alt-enter for a newline · ctrl-d to quit", DIM)))


def read(prompt, words=None):  # words: the slash commands, for Tab; only the main prompt keeps a history
    if bool(words) not in inputs:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import WordCompleter
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.key_binding import KeyBindings

        keys = KeyBindings()
        keys.add("escape", "enter")(lambda event: event.current_buffer.insert_text("\n"))
        HOME.mkdir(parents=True, exist_ok=True)
        inputs[bool(words)] = PromptSession(key_bindings=keys, **({"history": FileHistory(str(HOME / "input_history")),
            "completer": WordCompleter(list(words), sentence=True, meta_dict=words)} if words else {}))
    try:
        return inputs[bool(words)].prompt([(f"bold {TEAL}", prompt)]).strip()
    except (EOFError, KeyboardInterrupt):
        return None


def ask(words):
    out.print()
    text = read(f"{YOU} ", words)
    if text is None:
        out.print()
    return text


def pick(title, rows):
    note(title, f"bold {COPPER}")
    for i, row in enumerate(rows, 1):
        out.print(Text(f"{i:>3}  {row}", style=DIM))
    answer = read("  number> ") or ""
    if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(rows):
        return int(answer) - 1
    note("cancelled")


def markdown(text):
    from rich.markdown import Markdown  # loaded on first use: it is the slowest import at startup

    return Padding(Markdown(re.sub(r"(?m)^(\s*\d+)([.)])\s*$", r"\1\\\2", text.strip())), (0, 0, 0, 2))  # "391." is no list


def answer(text):
    note(f"{AGENT} terse", f"bold {COPPER}")
    out.print(markdown(text))


def tool(name, args, result):
    shown = str(next(iter(args.values()))) if isinstance(args, dict) and len(args) == 1 else json.dumps(args)
    note("")
    out.print(Text.assemble((f"{TOOL} {name} ", f"bold {LILAC}"), (shown, DIM)), overflow="ellipsis", no_wrap=True)
    lines = result.strip().splitlines() or ["(no output)"]
    for line in lines[:10]:
        out.print(Text(f"{RAIL} {line}", style=DIM), overflow="ellipsis", no_wrap=True)
    if len(lines) > 10:
        out.print(Text(f"{RAIL} {MORE} {len(lines) - 10} more lines", style=f"italic {LILAC}"))


def busy(label):
    return out.status(Text(label, style=DIM), spinner="dots", spinner_style=COPPER)


def usage(stats):
    for key, value in stats.items():
        totals[key] = totals.get(key, 0) + (value or 0)
    note(" · ".join(f"{value:,} {key}" for key, value in stats.items() if value))


def goodbye():
    if totals:
        note("tokens  " + " · ".join(f"{value:,} {key}" for key, value in totals.items() if value), COPPER)
    out.print()


def compacted(before, messages):
    note(f"{TOOL} compacted: {before} messages down to {len(messages)}", f"bold {COPPER}")
    out.print(markdown(messages[1]["content"].split(SUMMARY_END)[0].replace(SUMMARY, "")))


def replay(messages, label):
    out.clear()
    banner()
    note(f"{label} · {len(messages)} messages · {sum(m['role'] == 'user' for m in messages)} turns")
    results = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    for m in messages:
        if m["role"] == "user":
            note(f"{YOU} {typed(m['content']).strip()}", f"bold {TEAL}")
        elif m["role"] == "assistant":
            if (m.get("content") or "").strip():
                answer(m["content"])
            for call in m.get("tool_calls") or []:
                try:
                    args = json.loads(call["function"]["arguments"])
                except json.JSONDecodeError:
                    args = {"arguments": call["function"]["arguments"]}
                tool(call["function"]["name"], args, results.get(call["id"], ""))
