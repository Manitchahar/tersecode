"""Settings, the model API, and the four tools the model can call."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("TERSE_HOME") or Path.home() / ".terse")
if (HOME / "config").is_file():  # KEY=VALUE lines; real environment variables win
    for raw in (HOME / "config").read_text(encoding="utf-8").splitlines():
        key, sep, value = raw.strip().partition("=")
        if key and sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())
URL = os.environ.get("BASE_URL", "").rstrip("/")
KEY = os.environ.get("API_KEY", "")
MODEL = os.environ.get("MODEL", "")
WINDOW = int(os.environ.get("CONTEXT_WINDOW") or 128_000)
REPLY = int(os.environ.get("MAX_TOKENS") or 32_000)  # Sarvam stops at 2,048 tokens unless asked for more
LIMIT = 10_000


def post(payload):
    import http.client
    import urllib.error
    import urllib.request

    body = json.dumps(payload).encode()
    headers = {"Authorization": f"Bearer {KEY}", "api-subscription-key": KEY,
               "Content-Type": "application/json", "User-Agent": "tersecode"}
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(URL + "/chat/completions", body, headers), timeout=600) as r:
                return json.load(r)
        except urllib.error.HTTPError as error:
            if attempt == 2 or (error.code < 500 and error.code not in (408, 409, 429)):
                raise RuntimeError(f"HTTP {error.code}: {error.read().decode(errors='replace')[:500]}") from None
            pause = error.headers.get("retry-after") or ""
        except (OSError, http.client.HTTPException):
            if attempt == 2:
                raise
            pause = ""
        numeric = pause.isascii() and pause.replace(".", "", 1).isdigit()
        time.sleep(min(float(pause), 60) if numeric else 2**attempt)


def ask_model(messages, **extra):
    reply = post({"model": MODEL, "messages": messages, "tools": SCHEMAS, "max_tokens": REPLY, **extra})
    usage = reply.get("usage") or {}
    return {k: v for k, v in reply["choices"][0]["message"].items() if v not in (None, [])}, {  # [] fails strict APIs
        "in": usage.get("prompt_tokens"),
        "cached": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
        "out": usage.get("completion_tokens"),
        "thinking": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
    }


def clip(text):
    if len(text) <= LIMIT:
        return text
    return (f"{text[:LIMIT // 2]}\n\n[{len(text) - LIMIT} of {len(text)} chars cut from the middle. Ask for the part "
            f"you need, e.g. sed -n '100,140p' FILE or grep -n PATTERN FILE.]\n\n{text[-LIMIT // 2:]}")


GIT = sys.platform == "win32" and shutil.which("git")  # Windows: run commands in the Git Bash that ships with git
BASH = next((str(p / "bin" / "bash.exe") for p in Path(GIT).resolve().parents if (p / "bin" / "bash.exe").is_file()),
            None) if GIT else None


def bash(command):
    try:
        done = subprocess.run([BASH, "-c", command] if BASH else command, shell=not BASH, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60)
    except subprocess.TimeoutExpired:
        return "Timed out after 60 s and was stopped. Narrow the command down, e.g. search this folder, not /."
    code = f"\n[exit code {done.returncode}]" if done.returncode else ""
    return clip((done.stdout + done.stderr or "(no output)") + code)


def read_file(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return clip(f.read())


def write_file(path, content):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    return f"Wrote {path}"


def str_replace(path, old_str, new_str, allow_multi_edit=False):
    with open(path, encoding="utf-8", newline="") as f:  # newline="": every byte outside the match stays as it was
        text = f.read()
    old, new = (s.replace("\r\n", "\n") for s in (old_str, new_str))  # read_file shows the model \n only,
    find = re.compile(re.escape(old).replace("\\\n", "\r?\n"))  # so its \n matches either line ending
    hits = len(find.findall(text)) if old else 0
    if not hits:
        return f"Error: {path} does not contain old_str"
    if hits > 1 and not allow_multi_edit:
        return f"Error: old_str matches {hits} times in {path}. Add nearby lines so it matches once, or set allow_multi_edit."

    def swap(hit):  # each match keeps its own line endings; a one-line match takes the file's
        return new.replace("\n", "\r\n" if "\r\n" in (hit[0] if "\n" in hit[0] else text) else "\n")

    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(find.sub(swap, text))
    return f"Replaced {hits} match(es) in {path}"


TOOLS = {  # name: (function, what it does, {argument: (type, meaning)}); every str argument is required
    "bash": (bash, "Run a shell command; returns stdout and stderr together.", {"command": (str, "The command")}),
    "read_file": (read_file, "Return the text of a file.", {"path": (str, "File to read")}),
    "write_file": (write_file, "Create a file, or overwrite it, with this exact content.",
                   {"path": (str, "File to write"), "content": (str, "Everything the file should contain")}),
    "str_replace": (str_replace, "Swap exact text in a file. old_str must occur once; widen it with nearby lines if not.",
                    {"path": (str, "File to edit"), "old_str": (str, "Exact text now in the file"),
                     "new_str": (str, "What replaces it"), "allow_multi_edit": (bool, "Replace every occurrence instead")}),
}
SCHEMAS = [{"type": "function", "function": {"name": name, "description": about, "parameters": {
    "type": "object", "required": [a for a, (t, _) in args.items() if t is str],
    "properties": {a: {"type": "string" if t is str else "boolean", "description": d} for a, (t, d) in args.items()},
}}} for name, (_, about, args) in TOOLS.items()]


def run_tool(call):
    name = call["function"]["name"]
    try:
        args = json.loads(call["function"]["arguments"])
    except json.JSONDecodeError as broken:
        return {}, f"Error: the arguments were not valid JSON ({broken})."
    if name not in TOOLS:
        return args, f"Error: there is no tool called '{name}'. Use one of: {', '.join(TOOLS)}."
    fn, _, spec = TOOLS[name]
    if not isinstance(args, dict) or any(k in spec and not isinstance(v, spec[k][0]) for k, v in args.items()):
        kinds = ", ".join(f"{a}: {'string' if t is str else 'boolean'}" for a, (t, _) in spec.items())
        return args, f"Error: {name} takes a JSON object with {kinds}."  # open(1) would close stdout; "false" is truthy
    try:
        result = fn(**args)
    except Exception as failure:  # noqa: BLE001 - a failing tool is news for the model, not a crash
        return args, f"Error: {name} raised {type(failure).__name__}: {failure}"
    return args, result if result.strip() else "(empty)"  # Sarvam rejects a blank tool result with HTTP 400
