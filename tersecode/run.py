"""tersecode: minimal, fast, zero-dependency coding agent for the terminal."""
import atexit
import hashlib
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path

HOME = Path(os.environ.get("TERSE_HOME") or Path.home() / ".terse")
_cfg = {p[0].strip(): p[2].strip() for r in ((HOME / "config").read_text(encoding="utf-8").splitlines() if (HOME / "config").is_file() else ()) if (p := r.strip().partition("="))[1] and p[0] and not p[0].startswith("#")} | dict(os.environ)
URL, KEY, MODEL, WINDOW, REPLY, LIMIT = _cfg.get("BASE_URL", "").rstrip("/"), _cfg.get("API_KEY", ""), _cfg.get("MODEL", ""), int(_cfg.get("CONTEXT_WINDOW") or 128_000), int(_cfg.get("MAX_TOKENS") or 32_000), 10_000
FOLDER, ENV_END, SUMMARY, SUMMARY_END = HOME / "chats" / f"{(HERE := Path.cwd().resolve()).name}-{hashlib.sha1(str(HERE).encode()).hexdigest()[:6]}", "\n</env>\n\n", "<terse-summary>", "</terse-summary>"
chat, saved, _conn, _sh, out, totals = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}", 0, None, None, sys.stdout, {}
_OVERFLOW = re.compile(r"HTTP (400|413):.*(context|token|length|too long|maximum)", re.IGNORECASE | re.DOTALL)
SYS_PROMPT, COMPACT_PROMPT = "You are terse, a coding agent in {cwd}. Change code directly. Use bash to read/search (cat, sed -n, grep -n) and run commands; batch independent commands. Raise timeout_s over 60s when needed. Use write_file to create/overwrite and str_replace to edit. Re-read files in later turns. Clipped output saves to a file. Reply briefly when done.", "Summarise the chat above so the agent can continue: goal, edits (paths/symbols), findings, open errors, next step. Short bullets."
[s.reconfigure(errors="replace") for s in (sys.stdout, sys.stderr) if hasattr(s, "reconfigure")]
WIN, _JOB_INFO = None, None
if sys.platform == "win32":
    import ctypes
    WIN = ctypes.windll.kernel32
    WIN.GetStdHandle.restype, WIN.CreateJobObjectW.restype, WIN.CloseHandle.argtypes, WIN.AssignProcessToJobObject.argtypes, WIN.TerminateJobObject.argtypes, WIN.SetInformationJobObject.argtypes = ctypes.c_void_p, ctypes.c_void_p, [ctypes.c_void_p], [ctypes.c_void_p, ctypes.c_void_p], [ctypes.c_void_p, ctypes.c_uint], [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    _JOB_INFO = (ctypes.c_char * (144 if sys.maxsize > 2**32 else 112))(); ctypes.c_uint32.from_buffer(_JOB_INFO, 16).value = 0x2000
    WIN.GetConsoleMode(WIN.GetStdHandle(-11), ctypes.byref(_m := ctypes.c_ulong())) and WIN.SetConsoleMode(WIN.GetStdHandle(-11), _m.value | 4)
else:
    with suppress(ImportError): __import__("readline")
UTF = "utf" in (sys.stdout.encoding or "").lower(); YOU, AGENT, TOOL, RAIL, MORE, HEAD = ("› ◆ ┃ │ … ▸" if UTF else "> * | | ... >").split()
COPPER, TEAL, LILAC, DIM, BOLD, RST = "\x1b[38;2;224;122;80m", "\x1b[38;2;45;212;191m", "\x1b[38;2;167;139;250m", "\x1b[38;2;154;143;132m", "\x1b[1m", "\x1b[0m"
_tty, _say = (lambda: bool(getattr(out, "isatty", lambda: False)())), (lambda s="": (out.write(s + "\n"), out.flush()))
_p, note = (lambda s, c="": f"{c}{s}{RST}" if c and _tty() else s), (lambda s, c=DIM: (_say(), s and _say(_p(s, c))))
answer = lambda t: (note(f"{AGENT} terse", BOLD + COPPER), [_say("  " + re.sub(r"\*\*([^*]+)\*\*", lambda m: _p(m[1], BOLD), re.sub(r"`([^`]+)`", lambda m: _p(m[1], LILAC), r))) for r in t.strip().splitlines()])
size, typed = (lambda m: len(json.dumps({k: v for k, v in m.items() if k != "reasoning_content"}))), (lambda c: str(c or "").split(ENV_END, 1)[-1] if str(c or "").startswith("<env>") else str(c or ""))
floor = lambda ms: next((i + 1 for i in range(len(ms) - 1, -1, -1) if ms[i]["role"] == "user" and str(ms[i].get("content")).startswith(SUMMARY)), 0)
save, replace = (lambda m: _append("m", m[saved:], len(m)) if len(m) > saved else None), (lambda m: _append("c", m, len(m)))
def _json(raw):
    try: return json.loads(raw)
    except json.JSONDecodeError: return {"arguments": raw}
def read(prompt_text):
    lines = []
    while True:
        try: line = input(_p("  ", DIM) if lines else _p(prompt_text, BOLD + TEAL))
        except EOFError: return None
        except KeyboardInterrupt:
            if not lines: return None
            lines.clear(); _say(); continue
        lines.append(line.removesuffix("\\"))
        if not line.endswith("\\"): return "\n".join(lines).strip()
def show_tool(name, args, result):
    shown = (str(next(iter(args.values()))) if isinstance(args, dict) and len(args) == 1 else json.dumps(args)).replace("\n", " ")
    w, cut = max(40, (os.get_terminal_size().columns if _tty() else 120) - 4), lambda s, n: s if len(s) <= n else s[: n - 1] + ("…" if UTF else "...")
    _say(); _say(_p(f"{TOOL} {name} ", BOLD + LILAC) + _p(cut(shown, max(16, w - len(name) - 3)), DIM)); lines = result.strip().splitlines() or ["(no output)"]
    [_say(_p(f"{RAIL} {cut(ln, w)}", DIM)) for ln in lines[:10]]; len(lines) > 10 and _say(_p(f"{RAIL} {MORE} {len(lines) - 10} more lines", LILAC))
@contextmanager
def busy(label):
    _tty() and (out.write(f"\r{_p(HEAD, COPPER)} {_p(label, DIM)}"), out.flush())
    try: yield
    finally: _tty() and (out.write("\r\x1b[2K"), out.flush())
def _append(op, value, count):
    global saved
    FOLDER.mkdir(parents=True, exist_ok=True)
    with open(FOLDER / f"{chat}.tlog", "a", encoding="utf-8") as f: f.write(f"\n{op} {json.dumps(value)}")
    saved = count
def load(name):
    ms = []
    for line in (FOLDER / f"{name}.tlog").read_text(encoding="utf-8").splitlines():
        op, _, data = line.partition(" ")
        if isinstance(v := _json(data), list):
            if op == "m": ms += v
            elif op == "r" and v and isinstance(v[0], int): del ms[v[0]:]
            elif op == "c": ms = list(v)
    return ms
def resume(name):
    global chat, saved
    if ms := load(name): chat, saved = name, len(ms)
    return ms
def _drop_conn():
    global _conn
    if _conn:
        with suppress(OSError): _conn[1].close()
        _conn = None
def post(payload):
    import http.client
    from urllib.parse import urlsplit
    global _conn
    p = urlsplit(URL); target, path, body = (p.scheme, p.hostname, p.port), p.path.rstrip("/") + "/chat/completions" + (f"?{p.query}" if p.query else ""), json.dumps(payload).encode()
    hdrs = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json", "User-Agent": "tersecode", "Connection": "keep-alive"} | ({"api-subscription-key": KEY} if "sarvam" in URL.lower() else {})
    stale = (http.client.RemoteDisconnected, http.client.BadStatusLine, http.client.CannotSendRequest, BrokenPipeError, ConnectionResetError)
    attempt = 0
    while attempt < 3:
        if not (reused := bool(_conn and _conn[0] == target)): _drop_conn(); _conn = (target, (http.client.HTTPSConnection if p.scheme == "https" else http.client.HTTPConnection)(p.hostname, p.port, timeout=600))
        try:
            _conn[1].request("POST", path, body, hdrs); res = _conn[1].getresponse(); raw = res.read()
            if res.status < 400 and isinstance(d := _json(raw.decode(errors="replace")), dict) and not d.get("error") and isinstance((d.get("choices") or [None])[0], dict) and isinstance(d["choices"][0].get("message"), dict): return d
            err = RuntimeError(f"{'HTTP ' + str(res.status) if res.status >= 400 else 'API error'}: {raw.decode(errors='replace')[:500]}")
            if 400 <= res.status < 500 and res.status not in (408, 409, 429): raise err from None
            ra = res.getheader("retry-after") or ""; pause = min(float(ra), 60) if ra.isascii() and ra.replace(".", "", 1).isdigit() else 2**attempt
            if res.status < 400: _drop_conn()
        except (OSError, http.client.HTTPException) as exc:
            _drop_conn(); err, pause = exc, 2**attempt
            if reused and isinstance(exc, stale): continue
        except BaseException: _drop_conn(); raise
        if attempt == 2: raise err from None
        time.sleep(pause); attempt += 1
    raise RuntimeError("Request failed")
def ask_model(messages, **extra):
    r = post({"model": MODEL, "messages": messages, "tools": SCHEMAS, "max_tokens": REPLY, **extra}); u = r.get("usage") or {}
    return {k: v for k, v in r["choices"][0]["message"].items() if v not in (None, [])}, {"in": u.get("prompt_tokens"), "cached": (u.get("prompt_tokens_details") or {}).get("cached_tokens"), "out": u.get("completion_tokens"), "thinking": (u.get("completion_tokens_details") or {}).get("reasoning_tokens")}
def clip(text, spill=False, capped=False):
    if len(text) <= LIMIT: return text
    hint = "Ask for the part you need, e.g. sed -n '100,140p' FILE or grep -n PATTERN FILE."
    if spill: (HOME / "out").mkdir(parents=True, exist_ok=True); (path := HOME / "out" / f"{time.strftime('%H%M%S')}-{os.urandom(4).hex()}.txt").write_text(text, encoding="utf-8", errors="replace"); hint = f"{'Output (first 2 MB)' if capped else 'Full output'} saved to {path.as_posix()} — inspect with sed -n or grep -n."
    return f"{text[:LIMIT // 2]}\n\n[{len(text) - LIMIT} of {len(text)} chars cut from the middle. {hint}]\n\n{text[-LIMIT // 2:]}"
BASH = ...
_LOOP = 'exec 3<&0 </dev/null; __wd="$PWD"; __run(){ builtin eval "$1"; }\nwhile IFS= builtin read -r -u 3 __t; do __c=""\n while IFS= builtin read -r -u 3 __l && [ "$__l" != "$__t" ]; do __c+="$__l"$\'\\n\'; done\n builtin printf \'%s:S\\n\' "$__t"; __run "$__c"; __r=$?; IFS=$\' \\t\\n\'; builtin set +euf +o pipefail 2>/dev/null; builtin cd -- "$__wd" >/dev/null 2>&1; builtin printf \'\\n%s:E %d\\n\' "$__t" "$__r"\ndone\n'
def _kill(proc=None):
    global _sh
    if proc is None:
        if not _sh: return
        proc, _sh = _sh[:3], None
    p, job, ok = proc
    if WIN: (ok and WIN.TerminateJobObject(job, 1)) or p.kill()
    else:
        with suppress(ProcessLookupError): os.killpg(p.pid, 9)
    try: p.wait(timeout=2)
    except Exception: p.kill(); p.wait()  # noqa: BLE001
    job and WIN.CloseHandle(job)
atexit.register(_kill)
def _spawn(cmd, **kw):
    import subprocess
    p, job, ok = None, None, False
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, **kw)
        if WIN and (job := WIN.CreateJobObjectW(None, None)): WIN.SetInformationJobObject(job, 9, _JOB_INFO, len(_JOB_INFO)); ok = bool(WIN.AssignProcessToJobObject(job, int(p._handle)))
        return p, job, ok
    except BaseException: _kill((p, job, ok)) if p else (job and WIN.CloseHandle(job)); raise
def bash(command, timeout_s=60):
    import shutil
    import subprocess
    global _sh, BASH
    timeout_s, deadline = max(1, min(timeout_s, 600)), time.monotonic() + max(1, min(timeout_s, 600))
    if BASH is ...: git = sys.platform == "win32" and shutil.which("git"); BASH = (next((str(p / "bin" / "bash.exe") for p in Path(git).resolve().parents if (p / "bin" / "bash.exe").is_file()), None) if git else None) or shutil.which("bash")
    if not BASH:
        p, job, ok = _spawn(command, shell=True, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        try: text = p.communicate(timeout=timeout_s)[0]
        except BaseException as stop:
            _kill((p, job, ok))
            if not isinstance(stop, subprocess.TimeoutExpired): raise
            return f"Timed out after {timeout_s} s and was stopped. Narrow the command down, or raise timeout_s (max 600)."
        job and WIN.CloseHandle(job); return clip((text or "(no output)") + (f"\n[exit code {p.returncode}]" if p.returncode else ""), spill=True)
    for _ in range(2):
        if not (_sh and _sh[0].poll() is None and _sh[3] == os.getcwd()):
            _kill(); p, job, ok = _spawn([BASH, "--norc", "--noprofile", "-c", _LOOP], stdin=subprocess.PIPE)
            st = {"s": None, "e": None, "on": False, "chunks": [], "size": 0, "cap": False, "rc": None, "done": threading.Event()}
            def reader(p=p, st=st):
                while line := p.stdout.readline():
                    if (s := st["s"]) and line.startswith(s): st["on"] = True
                    elif (e := st["e"]) and line.startswith(e): st["rc"], st["on"], st["s"], st["e"] = int(line[len(e):].strip() or 0), False, None, None; st["done"].set()
                    elif st["on"]:
                        if st["size"] < 2_000_000: st["chunks"].append(line); st["size"] += len(line)
                        else: st["cap"] = True
                st["s"], st["e"], st["on"] = None, None, False; st["done"].set()
            threading.Thread(target=reader, daemon=True).start(); _sh = (p, job, ok, os.getcwd(), st)
        p, _, _, _, st = _sh; tok = f"__TERSE_{os.urandom(8).hex()}__"
        st.update(chunks=[], size=0, cap=False, rc=None, on=False, s=(tok + ":S").encode(), e=(tok + ":E ").encode()); st["done"].clear()
        try:
            p.stdin.write(f"{tok}\n{command.replace(chr(13) + chr(10), chr(10))}\n{tok}\n".encode()); p.stdin.flush()
            if not st["done"].wait(max(0.1, deadline - time.monotonic())): _kill(); return f"Timed out after {timeout_s} s and was stopped. Narrow the command down, or raise timeout_s (max 600)."
            break
        except BrokenPipeError: _kill(); continue
        except BaseException: _kill(); raise
    text = b"".join(st["chunks"]).decode("utf-8", errors="replace").replace("\r\n", "\n")
    if (rc := st["rc"]) is None:
        try: p.wait(timeout=max(0.1, deadline - time.monotonic())); rc = p.returncode; _kill()
        except subprocess.TimeoutExpired: _kill(); return f"Timed out after {timeout_s} s and was stopped. Narrow the command down, or raise timeout_s (max 600)."
    elif text.endswith("\n"): text = text[:-1]
    return clip((text or "(no output)") + (f"\n[exit code {rc}]" if rc else ""), spill=True, capped=st["cap"])
def write_file(path, content): Path(path).parent.mkdir(parents=True, exist_ok=True); Path(path).write_bytes(content.encode("utf-8")); return f"Wrote {path}"
def str_replace(path, old_str, new_str, allow_multi_edit=False):
    text, (old, new) = Path(path).read_bytes().decode("utf-8"), (s.replace("\r\n", "\n") for s in (old_str, new_str))
    find = re.compile(re.escape(old).replace("\\\n", "\r?\n"))
    if not (hits := len(find.findall(text)) if old else 0): return f"Error: {path} does not contain old_str"
    if hits > 1 and not allow_multi_edit: return f"Error: old_str matches {hits} times in {path}. Add nearby lines so it matches once, or set allow_multi_edit."
    Path(path).write_bytes(find.sub(lambda h: new.replace("\n", "\r\n" if "\r\n" in (h[0] if "\n" in h[0] else text) else "\n"), text).encode("utf-8")); return f"Replaced {hits} match(es) in {path}"
TOOLS, JSON = {"bash": (bash, "Run a shell command (stdout+stderr). Detach daemons: nohup CMD > LOG 2>&1 &", {"command": (str, "Command"), "timeout_s": (int, "Timeout seconds (default 60, max 600)")}),
               "write_file": (write_file, "Create or overwrite a file.", {"path": (str, "Path"), "content": (str, "Content")}),
               "str_replace": (str_replace, "Replace exact text in a file (must match once unless allow_multi_edit).", {"path": (str, "Path"), "old_str": (str, "Old text"), "new_str": (str, "New text"), "allow_multi_edit": (bool, "Replace all")})}, {str: "string", bool: "boolean", int: "integer"}
SCHEMAS = [{"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object", "required": [a for a, (t, _) in spec.items() if t is str], "properties": {a: {"type": JSON[t], "description": h} for a, (t, h) in spec.items()}}}} for n, (_, d, spec) in TOOLS.items()]
def run_tool(call):
    name = call["function"]["name"]
    try: args = json.loads(call["function"]["arguments"])
    except json.JSONDecodeError as e: return {}, f"Error: invalid JSON ({e})."
    if name not in TOOLS: return args, f"Error: unknown tool '{name}'. Use: {', '.join(TOOLS)}."
    fn, _, spec = TOOLS[name]
    if not isinstance(args, dict) or any(k in spec and type(v) is not spec[k][0] for k, v in args.items()): return args, f"Error: {name} takes {', '.join(f'{a}: {JSON[t]}' for a, (t, _) in spec.items())}."
    try: result = fn(**args)
    except Exception as e: return args, f"Error: {name} raised {type(e).__name__}: {e}"  # noqa: BLE001
    return args, result if result.strip() else "(empty)"
def env():
    branch, ceil = "none (not a git repo)", {Path(c).resolve() for c in os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep) if c}
    for d in (cur := Path.cwd(), *cur.parents):
        if d != cur and ceil and d.resolve() in ceil: break
        if os.path.exists(g := d / ".git"):
            g = (d / ref[7:].strip()).resolve() if g.is_file() and (ref := g.read_text(encoding="utf-8", errors="replace").strip()).startswith("gitdir:") else g
            with suppress(OSError): branch = h[16:] if (h := (g / "HEAD").read_text(encoding="utf-8", errors="replace").strip()).startswith("ref: refs/heads/") else "(detached)"
            break
    return f"<env>\ntime: {time.strftime('%Y-%m-%d %H:%M')}\ngit branch: {branch}{ENV_END}"
def compact(messages, force=False):
    tail, cut = 0, 1
    for i in range(len(messages) - 1, 0, -1):
        if (tail := tail + size(messages[i]) // 3) > WINDOW * (0.15 if force else 0.35): cut = i; break
    while cut < len(messages) and (messages[cut]["role"] == "tool" or messages[cut - 1].get("tool_calls")): cut += 1
    if (cut := min(cut, max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=0))) <= max(2, floor(messages)): note("nothing old enough to compact yet"); return False
    req = [{**m, "content": (m.get("content") or "")[:500] + "\n[trimmed]"} if force and m["role"] == "tool" and len(m.get("content") or "") > 500 else m for m in messages[:cut]]
    req = [*req[:-1], {"role": "user", "content": f"{req[-1]['content']}\n\n{COMPACT_PROMPT}"}] if req[-1]["role"] == "user" else [*req, {"role": "user", "content": COMPACT_PROMPT}]
    try:
        with busy("compacting"): msg, _ = ask_model(req, tool_choice="none")
        if not (msg.get("content") or "").strip(): raise RuntimeError("empty summary")
    except Exception as f: note(f"compaction failed ({type(f).__name__})"); return False  # noqa: BLE001
    head, last = f"{SUMMARY}\nEarlier in this chat (compacted):\n\n{msg['content']}\n{SUMMARY_END}\n\nRecent messages follow.", max(i for i, m in enumerate(messages) if m["role"] == "user")
    folded = [last] if last < cut else []
    while messages[cut]["role"] == "user": folded.append(cut); cut += 1
    for t in (messages[i]["content"] for i in folded): head += "\n\n" + (t.partition(SUMMARY_END)[2].strip() if t.startswith(SUMMARY) else typed(t))
    new = [messages[0], {"role": "user", "content": head.strip()}, *messages[cut:]]
    if not force and sum(map(size, new)) >= sum(map(size, messages)): note("nothing old enough to compact yet"); return False
    sys_msg, before = messages[0], len(messages)
    try: replace(new); messages[:] = new
    except OSError as f: note(f"compaction save failed ({type(f).__name__})"); return False
    except KeyboardInterrupt:
        if (FOLDER / f"{chat}.tlog").is_file() and (c := resume(chat)): c[0] = sys_msg if c[0].get("role") == "system" else c[0]; messages[:] = c
        raise
    note(f"{TOOL} compacted: {before} messages down to {len(messages)}", BOLD + COPPER); return True
def turn(messages, text):
    start, auto_pre, auto_ovf = len(messages), True, True
    try:
        messages.append({"role": "user", "content": env() + text}); save(messages)
        while True:
            if auto_pre and sum(map(size, messages)) // 3 > WINDOW - min(REPLY, WINDOW // 4): auto_pre, start = compact(messages), max(i for i, m in enumerate(messages) if m["role"] == "user")
            try:
                for tries in range(3):
                    with busy("thinking"): reply, usage = ask_model(messages)
                    totals.update({k: totals.get(k, 0) + (v or 0) for k, v in usage.items()})
                    if reply.get("tool_calls") or (reply.get("content") or "").strip() or tries == 2: break
            except RuntimeError as err:
                if auto_ovf and _OVERFLOW.search(str(err)) and compact(messages, force=True): auto_ovf, start = False, max(i for i, m in enumerate(messages) if m["role"] == "user"); continue
                raise
            (s := " · ".join(f"{v:,} {k}" for k, v in usage.items() if v)) and note(s)
            if not reply.get("tool_calls") and not (reply.get("content") or "").strip(): note("the model sent back an empty reply - ask again, or raise MAX_TOKENS"); break
            messages.append(reply); (reply.get("content") or "").strip() and answer(reply["content"])
            if not reply.get("tool_calls"): break
            for c in reply["tool_calls"]: args, res = run_tool(c); show_tool(c["function"]["name"], args, res); messages.append({"role": "tool", "tool_call_id": c["id"], "content": res})
            save(messages)
        save(messages)
    except (Exception, KeyboardInterrupt) as stop:  # noqa: BLE001
        note(f"turn stopped: {type(stop).__name__} {stop}"[:500])
        if (calls := next((i for i in range(len(messages) - 1, start, -1) if messages[i].get("tool_calls")), None)) and len(messages) - 1 - calls < len(messages[calls]["tool_calls"]): del messages[calls:]
def main():
    if set(sys.argv[1:]) - {"--resume"}: raise SystemExit("usage: terse [--resume]")
    if not (URL and KEY and MODEL): raise SystemExit(f"terse: set BASE_URL, API_KEY and MODEL in env or {HOME / 'config'}")
    messages, btxt = [{"role": "system", "content": SYS_PROMPT.format(cwd=Path.cwd().as_posix())}], _p(f"{HEAD} terse", BOLD + COPPER) + _p("   yolo mode · \\ for newline · ctrl-d to quit", DIM)
    if opened := (next((m for p in sorted(FOLDER.glob("*.tlog"), key=lambda x: x.stat().st_mtime, reverse=True) if (m := resume(p.stem))), None) if "--resume" in sys.argv else None):
        opened[0] = messages[0] if opened[0].get("role") == "system" else opened[0]; messages = opened
        for m in messages[floor(messages):]:
            if m["role"] == "tool" and len(t := m.get("content") or "") > 300 and "[trimmed:" not in t: m["content"] = t[:300] + f"\n\n[trimmed: {len(t) - 300} more chars. Run it again if you need them.]"
        _tty() and out.write("\x1b[2J\x1b[H"); _say(); _say(btxt); note(f"resumed · {len(messages)} messages · {sum(m['role'] == 'user' for m in messages)} turns")
        res = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
        for m in messages:
            if m["role"] == "user": note(f"{YOU} {typed(m['content']).strip()}", BOLD + TEAL)
            elif m["role"] == "assistant": (m.get("content") or "").strip() and answer(m["content"]); [show_tool(c["function"]["name"], _json(c["function"]["arguments"]), res.get(c["id"], "")) for c in m.get("tool_calls") or []]
    else: _say(); _say(btxt)
    while (text := (_say(), t if (t := read(f"{YOU} ")) is not None else (_say() and None))[1]) is not None:
        if text == "/compact":
            with suppress(KeyboardInterrupt): compact(messages)
        elif text: turn(messages, text)
    totals and note("tokens  " + " · ".join(f"{v:,} {k}" for k, v in totals.items() if v), COPPER); _say()
if __name__ == "__main__": main()
