"""The terse command: the turn loop, compaction, and the slash commands."""
import subprocess
import sys
import time
from pathlib import Path

from . import log, term, wire


def prompt(name, **values):
    return (Path(__file__).parent / "prompts" / f"{name}.md").read_text(encoding="utf-8").format(**values)


def env():  # rides in front of each prompt and is never rewritten, so the prompt cache stays warm
    try:
        git = subprocess.run(["git", "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=5)  # a stuck git must not hold up a turn
        branch = git.stdout.strip() or ("(detached)" if git.returncode == 1 else "none (not a git repo)")
    except (OSError, subprocess.TimeoutExpired):
        branch = "none (not a git repo)"
    return f"<env>\ntime: {time.strftime('%Y-%m-%d %H:%M')}\ngit branch: {branch}{log.ENV_END}"


def too_big(messages):  # chars / 3 errs high; the reply needs room too, but never more than a quarter of the window
    return sum(map(log.size, messages)) // 3 > wire.WINDOW - min(wire.REPLY, wire.WINDOW // 4)


def summarised(messages):  # a shorter chat, or the same list when nothing is old enough to fold
    tail, cut = 0, 1
    for i in range(len(messages) - 1, 0, -1):
        tail += log.size(messages[i]) // 3
        if tail > wire.WINDOW * 0.35:
            cut = i
            break
    while cut < len(messages) and (messages[cut]["role"] == "tool" or messages[cut - 1].get("tool_calls")):
        cut += 1  # never split a tool call from its results
    cut = min(cut, max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=0))  # newest round stays
    if cut <= max(2, log.floor(messages)):
        return messages
    note, _ = wire.ask_model(messages[:cut] + [{"role": "user", "content": prompt("compact")}], tool_choice="none")
    if not (note.get("content") or "").strip():
        raise RuntimeError("the summary came back empty")  # it would wipe the memory it replaces
    head = prompt("handoff", summary=note["content"])
    last = max(i for i, m in enumerate(messages) if m["role"] == "user")
    folded = [last] if last < cut else []  # cut inside one long turn: its prompt must not be lost
    while messages[cut]["role"] == "user":  # a summary then a prompt would be two user messages in a row
        folded.append(cut)
        cut += 1
    for text in (messages[i]["content"] for i in folded):  # each rides along word for word, minus any older summary
        head += "\n\n" + (text.partition(log.SUMMARY_END)[2].strip() if text.startswith(log.SUMMARY) else log.typed(text))
    return [messages[0], {"role": "user", "content": head.strip()}, *messages[cut:]]


def compact(messages):
    try:
        with term.busy("compacting"):
            new = summarised(messages)
    except Exception as failure:  # noqa: BLE001 - ctrl-c is not caught: inside a turn it must stop the turn
        term.note(f"compaction failed ({type(failure).__name__}); nothing was changed")
        return messages
    if new is messages:
        term.note("nothing old enough to compact yet")
        return messages
    term.compacted(len(messages), new)
    log.replace(new)  # last, so a ctrl-c never leaves the file ahead of the chat
    return new


def reopen(messages, label):
    log.shrink(messages)
    term.replay(messages, label)
    return messages


def rewind(messages):
    starts = [i for i, m in enumerate(messages) if m["role"] == "user" and i >= log.floor(messages)]
    rows = [" ".join(log.typed(messages[i]["content"]).split())[:70] for i in starts]
    if starts and (choice := term.pick("rewind to before", rows)) is not None:
        log.rewind(starts[choice])  # file first: a ctrl-c between the two only means the next save writes more
        del messages[starts[choice]:]  # in place, so a ctrl-c during the redraw cannot bring the rest back
        reopen(messages, "rewound")
    return messages


def chats(messages):
    found = [(p.stem, log.title(log.load(p.stem))) for p in log.chats()]
    if not found:
        term.note("no saved chats in this folder yet")
        return messages
    choice = term.pick("open chat", [f"{name}  {title}" for name, title in found])
    if choice is not None and (opened := log.resume(found[choice][0])):
        messages[:] = opened  # in place, like rewind
        reopen(messages, "opened")
    return messages


COMMANDS = {"/rewind": ("go back to before an earlier prompt", rewind), "/sessions": ("open a past chat", chats),
            "/compact": ("fold old history into a summary to free the context window", compact)}


def command(text, messages):
    if text not in COMMANDS:
        term.note("\n".join(f"{name}  {about}" for name, (about, _) in COMMANDS.items()))
        return messages
    try:
        return COMMANDS[text][1](messages)
    except KeyboardInterrupt:  # ctrl-c stops the command, not the app
        term.note("stopped")
        return messages


def turn(messages):
    start, auto = len(messages) - 1, True
    try:
        while True:
            if auto and too_big(messages):  # checked before every request, so one long turn cannot overflow
                new = compact(messages)
                auto, messages = new is not messages, new  # a failed compaction is not retried every round
                start = max(i for i, m in enumerate(messages) if m["role"] == "user")
            with term.busy("thinking"):
                reply, usage = wire.ask_model(messages)
            messages.append(reply)
            term.usage(usage)
            if (reply.get("content") or "").strip():
                term.answer(reply["content"])
            if not reply.get("tool_calls"):
                if not (reply.get("content") or "").strip():
                    term.note("the model sent back an empty reply - ask again, or raise MAX_TOKENS")
                break
            for call in reply["tool_calls"]:
                args, result = wire.run_tool(call)
                term.tool(call["function"]["name"], args, result)
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
            log.save(messages)  # a round is written only once all its results are in: --resume never finds half
        log.save(messages)
    except (Exception, KeyboardInterrupt) as stop:  # noqa: BLE001 - an API error or ctrl-c ends the turn, not the app
        term.note(f"turn stopped: {type(stop).__name__} {stop}"[:500])
        calls = next((i for i in range(len(messages) - 1, start, -1) if messages[i].get("tool_calls")), None)
        if calls and len(messages) - 1 - calls < len(messages[calls]["tool_calls"]):
            del messages[calls:]  # never saved, and a round missing results breaks every later request
    return messages


def main():
    if set(sys.argv[1:]) - {"--resume"}:
        raise SystemExit("usage: terse [--resume]\n  --resume  continue the last chat in this folder")
    if not (wire.URL and wire.KEY and wire.MODEL):
        raise SystemExit(f"terse: set BASE_URL, API_KEY and MODEL in the environment or in {wire.HOME / 'config'}")
    messages = [{"role": "system", "content": prompt("system", cwd=Path.cwd().as_posix())}]
    term.banner()
    if "--resume" in sys.argv and (found := log.chats()):
        messages = reopen(log.resume(found[0].stem) or messages, "resumed")
    while (text := term.ask({name: about for name, (about, _) in COMMANDS.items()})) is not None:
        if text.startswith("/") and text.split() == [text] and "/" not in text[1:]:  # "/etc/hosts is broken" is a prompt
            messages = command(text, messages)
        elif text:
            messages.append({"role": "user", "content": env() + text})
            log.save(messages)  # before anything can fail, so /rewind never loses the system prompt
            messages = turn(messages)
    term.goodbye()


if __name__ == "__main__":
    main()
