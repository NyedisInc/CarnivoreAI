#!/usr/bin/env python3

import json
import os
import re
import shlex
import sys

EXEMPT = frozenset({"git", "gh", "ls", "cat", "head", "tail", "grep", "rg", "sed", "awk", "wc", "echo", "cd", "pwd", "mkdir", "mv", "cp", "rm",
                    "touch", "find", "which", "cut", "tr", "sort", "uniq", "seq", "xargs", "tee", "export", "set", "unset", "local", "break",
                    "continue", "return", "basename", "dirname", "realpath", "stat", "date", "shasum", "sha256sum", "md5", "jq", "yq", "printf",
                    "read", "sysctl", "sw_vers", "uname", "ps", "pgrep", "lsof", "env", "id", "whoami", "pbcopy", "pbpaste", "open", "chmod",
                    "chown", "ln", "readlink", "mktemp", "gofmt",
                    "ssh", "scp", "sftp", "rsync", "mosh", "sleep", "true", "false", "test", "[", "[["})
WRAPPERS = frozenset({"timeout", "gtimeout", "time", "nice", "ionice", "caffeinate", "nohup", "command", "exec", "env"})
FLOW_WORDS = frozenset({"until", "while", "do", "done", "if", "then", "else", "elif", "fi", "esac", "coproc", "!", "{", "}"})
_HEADERS = frozenset({"for", "case", "select", "function"})
_BUILTINS = frozenset({"trap", "kill", "wait", "umask", "setopt", "unsetopt", "shopt", "ulimit", "shift", "exit", "declare", "typeset", "readonly",
                       "alias", "unalias", "let", "hash", "disown", "jobs", "emulate"})
HEAVY_PROGRAMS = frozenset({"webpack", "tsc", "make", "xcodebuild", "gradle", "gradlew", "mvn", "pytest", "vitest", "jest", "playwright",
                            "ffmpeg", "blender", "remotion"})
HEAVY_ARGS = {"npm": {"build", "test"}, "pnpm": {"build", "test"}, "yarn": {"build", "test"}, "bun": {"build", "test"}, "vite": {"build"},
              "next": {"build"}, "cargo": {"build", "test"}, "go": {"build", "test"}, "swift": {"build", "test"}, "docker": {"build"}}
MARK = "///"
RED_MARK = "\x1b[31m///\x1b[0m"
LOCAL_HOSTS = ("localhost", "127.0.0.1")
TIMEOUT_S = 1.5
SHORT_TIMEOUT_S = 0.25
FLAG_PATTERNS = ("|".join(sorted(HEAVY_PROGRAMS)), "(" + "|".join(sorted([*HEAVY_ARGS, "node"])) + ").*(build|test)",
                 'timeout[^":]', '"timeout": *[0-9]{6}', '"run_in_background": *true')
_SAFE_WORD = re.compile(r"^[A-Za-z0-9_.@:/-]{1,60}$")
_INTERPRETERS = frozenset({"python", "python3", "python3.12", "python3.11", "node", "bun", "deno", "ruby", "perl", "bash", "sh", "zsh"})
_INLINE_FLAGS = frozenset({"-c", "-e", "--eval"})
_SCRIPT_ENDS = (".sh", ".py", ".mjs", ".js", ".ts")
_HELPERS = frozenset({"curl", "uptime", "nc", "ping", "nl", "diff", "comm", "column", "du", "df", "vm_stat", "source"})
_RANK_HEAVY, _RANK_SCRIPT, _RANK_INTERPRETER, _RANK_OTHER, _RANK_HELPER = 40, 30, 20, 10, 5
_PUNCTUATION = ";&|()<>\n"
_OPERATOR = re.compile(r"&&|\|\||\|&|;;|&>>?|[<>]+[&|]?|[;&|()\n]")
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)(?:\[[^\]]*\])?\+?=(.*)", re.S)
_PROGRAM = re.compile(r"(?!-)(?=[^A-Za-z$]*[A-Za-z$])[\w.+~$@{}:-]+\Z")
_FUNCTION = re.compile(r"(?:^|[;&|{\n])[ \t]*([A-Za-z_]\w*)[ \t]*\(\)")
_SYNTAX = re.compile(r"""
    (?P<joined>\\\n)
  | (?P<keep>'[^']*'|"(?:\\[\s\S]|[^"\\])*"|\\.)
  | (?P<arithmetic>\$\(\((?:[^()]|\([^()]*\))*\)\)|\(\([^()]*\)\))
  | (?<!<)<<(?!<)-?[ \t]*\\?(?P<quote>['"]?)(?P<tag>[A-Za-z_][\w.-]*)(?P=quote)
  | (?P<comment>(?<![^\s;&|()])\#[^\n]*)
  | (?P<qualifier>(?<=[^\s$<>;&|()=])\([ND./@]{1,3}\))  # a zsh glob qualifier, ``*(N)``
  | (?P<backtick>`)
  | (?P<newline>\n)
""", re.X)


def _strip_syntax(command):
    out, tags, pos = [], [], 0
    while True:
        found = _SYNTAX.search(command, pos)
        if found is None:
            return "".join(out) + command[pos:]
        out.append(command[pos:found.start()])
        pos = found.end()
        if found["keep"]:
            out.append(found["keep"])
        elif found["tag"]:
            tags.append(found["tag"])
        elif found["newline"]:
            out.append("\n")
            while tags:
                end = re.compile(rf"^\t*{re.escape(tags.pop(0))}$", re.M).search(command, pos)
                pos = end.end() if end else len(command)
        else:
            out.append(" ; " if found["backtick"] else " 0 " if found["arithmetic"] else " ")


def _segments(command):
    lexer = shlex.shlex(_strip_syntax(command), posix=True, punctuation_chars=_PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    found, words, opened, redirect = [], [], [], False
    for token in list(lexer):
        if not token or not set(token) <= set(_PUNCTUATION):
            if redirect:
                redirect = False
            else:
                words.append(token)
            continue
        for op in _OPERATOR.findall(token):
            if op == "(":
                if redirect or (words and words[-1].endswith("$")):
                    opened.append(words)
                else:
                    found.append(words)
                    opened.append([])
                words, redirect = [], False
            elif op == ")":
                if opened:
                    found.append(words)
                    words = opened.pop()
                else:
                    words = []
            elif op[0] in "<>" or op.startswith("&>"):
                redirect = True
                if words and words[-1].isdigit():
                    words.pop()
            else:
                found.append(words)
                words = []
    return [w for w in found + [words] + opened if w]


def _unwrap_words(words, values):
    while words:
        head = words[0]
        assignment = _ASSIGNMENT.match(head)
        if assignment:
            values[assignment[1]] = assignment[2]
            words = words[1:]
            continue
        if head in FLOW_WORDS:
            words = words[1:]
            continue
        base = os.path.basename(head)
        if base in ("timeout", "gtimeout"):
            rest = words[1:]
            while rest and rest[0].startswith("-"):
                flag = rest[0]
                rest = rest[2:] if flag in ("-k", "-s", "--kill-after", "--signal") and len(rest) > 1 else rest[1:]
            words = rest[1:] if len(rest) >= 2 else []
            continue
        if base in ("time", "nohup", "command", "exec"):
            if base == "command" and words[1:2] in (["-v"], ["-V"]):
                return []
            rest = words[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            words = rest
            continue
        if base in ("nice", "caffeinate", "env"):
            rest = words[1:]
            while rest and (rest[0].startswith("-") or ("=" in rest[0] and base == "env")):
                flag = rest[0]
                rest = rest[2:] if flag in ("-n", "-u", "-t") and len(rest) > 1 else rest[1:]
            words = rest
            continue
        break
    return words


def _raw_programs(command):
    result = []
    for words in _segments(command):
        while words and (_ASSIGNMENT.match(words[0]) or words[0] in FLOW_WORDS):
            words = words[1:]
        if words and words[0] not in _HEADERS:
            result.append((os.path.basename(words[0]), words[1:]))
    return result


def _inline_script(args):
    i = 0
    while i < len(args) - 1 and args[i].startswith(("-", "+")):
        if re.fullmatch(r"-[a-z]*c", args[i]):
            return args[i + 1]
        i += 2 if args[i].endswith("o") else 1
    return None


def _programs(command):
    result, values, functions = [], {}, set(_FUNCTION.findall(command))
    for words in _segments(command):
        words = _unwrap_words(words, values)
        if not words or words[0] in _HEADERS or words[0] in functions:
            continue
        head = words[0]
        if head.startswith("$"):
            head = values.get(head.strip("${}")) or head
        base = os.path.basename(head)
        if base in _BUILTINS or not (base in EXEMPT or _PROGRAM.match(base)):
            continue
        script = _inline_script(words[1:]) if base in ("bash", "sh", "zsh") else None
        if script is not None:
            try:
                result.extend(_programs(script))
                continue
            except ValueError:
                pass
        result.append((base, words[1:]))
    return result


def is_exempt(command):
    try:
        parts = _programs(command)
    except ValueError:
        return False
    if not parts:
        return True
    for name, args in parts:
        if name == "curl" and args and all(any(h in a for h in LOCAL_HOSTS) for a in args if "://" in a) and any("://" in a for a in args):
            continue
        if name not in EXEMPT:
            return False
    return True


def _heavy_program(name, args):
    name = name.lower()
    return (name in HEAVY_PROGRAMS or bool(HEAVY_ARGS.get(name, set()) & set(args))
            or (name in ("node", "bun") and any("build" in a for a in args)))


def is_heavy(command):
    try:
        return any(_heavy_program(name, args) for name, args in _programs(command))
    except ValueError:
        return False


def _seconds(text):
    scale = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    try:
        return float(text[:-1]) * scale[text[-1]] if text[-1] in scale else float(text)
    except (ValueError, IndexError):
        return 0.0


def expects_long(command, background=False, timeout_ms=None):
    if background is True or (isinstance(timeout_ms, (int, float)) and not isinstance(timeout_ms, bool) and timeout_ms > 120000):
        return True
    try:
        parts = _raw_programs(command)
    except ValueError:
        return False
    for name, args in parts:
        if name in ("timeout", "gtimeout"):
            words = [a for a in args if not a.startswith("-")]
            if words and _seconds(words[0]) > 120:
                return True
    return False


def _is_generic_inline(name, args):
    if name not in _INTERPRETERS:
        return False
    if not args:
        return True
    for arg in args:
        if arg == "-" or arg in _INLINE_FLAGS:
            return True
        if arg == "-m" or not arg.startswith("-"):
            break
    return False


def _module(args):
    for i, arg in enumerate(args[:-1]):
        if arg == "-m":
            return args[i + 1]
        if not arg.startswith("-"):
            break
    return ""


def _segment_priority(name, args):
    module = _module(args) if name in _INTERPRETERS else ""
    if _heavy_program(name, args) or module in HEAVY_PROGRAMS:
        return _RANK_HEAVY
    if name in _HELPERS or module == "json.tool":
        return _RANK_HELPER
    script = next((a for a in args if not a.startswith("-")), "") if name in _INTERPRETERS else name
    if script.endswith(_SCRIPT_ENDS) or "/" in name:
        return _RANK_SCRIPT
    if name in _INTERPRETERS:
        return _RANK_INTERPRETER
    return _RANK_OTHER


def _format_shape(name, args):
    words = [name]
    positional = [a for a in args if not a.startswith("-")]
    if name in _INTERPRETERS and args and args[0] == "-m" and len(args) >= 2:
        mod = args[1]
        words.append(re.sub(r"\d+", "N", mod) if _SAFE_WORD.match(mod) else "<arg>")
    elif positional:
        first = positional[0]
        words.append("<path>" if first.startswith(("/", "~")) else (re.sub(r"\d+", "N", first) if _SAFE_WORD.match(first) else "<arg>"))
        if name in ("npm", "pnpm", "yarn", "bun") and first == "run" and len(positional) > 1:
            words.append(re.sub(r"\d+", "N", positional[1]) if _SAFE_WORD.match(positional[1]) else "<arg>")
    words += sorted({a.split("=", 1)[0][:30] for a in args if a.startswith("-") and _SAFE_WORD.match(a.split("=", 1)[0].lstrip("-") or "x")})[:4]
    return " ".join(words)[:120]


def shape(command):
    try:
        parts = _programs(command)
    except ValueError:
        return None
    candidates = []
    unread = False
    for idx, (name, args) in enumerate(parts):
        if name in EXEMPT:
            continue
        if name.startswith("$") or _is_generic_inline(name, args):
            unread = True
            continue
        candidates.append((_segment_priority(name, args), -idx, name, args))
    if not candidates:
        return None
    rank, _, best_name, best_args = max(candidates)
    if unread and rank <= _RANK_HELPER:
        return None
    return _format_shape(best_name, best_args)


def known_heavy(command):
    try:
        return any(_segment_priority(name, args) == _RANK_HEAVY for name, args in _programs(command))
    except ValueError:
        return False


def shape_lines(command_shape):
    safe = re.sub(r"[^A-Za-z0-9_ ./@:<>-]", ".", command_shape)
    name, _, rest = safe.partition(" ")
    return [name + '[^"]' if rest else name, safe]


def wanted(command, background, timeout_ms, flag_lines):
    if known_heavy(command) or expects_long(command, background, timeout_ms):
        return True
    named = shape(command)
    return named is not None and shape_lines(named)[1] in flag_lines


def work_folder(command, cwd):
    try:
        parts = _programs(command)
    except ValueError:
        return cwd
    folder = cwd
    for name, args in parts:
        target = next((a for a in args if not a.startswith("-")), "") if name == "cd" else ""
        if target:
            folder = os.path.normpath(os.path.join(folder, os.path.expanduser(target)))
    return folder


def _env(name):
    return os.environ.get("CARNIVORE_" + name) or os.environ.get("CLOUDECODE_" + name) or ""


def ask(path, payload, wait=TIMEOUT_S):
    url, token, session = _env("HOOK_URL"), _env("HOOK_TOKEN"), _env("SESSION_ID")
    if not (url and token and session and "/api/v1/" in url):
        return None
    import urllib.request

    base = url.split("/api/v1/", 1)[0]
    request = urllib.request.Request(base + "/api/v1/pack/jobs/" + path, data=json.dumps(payload).encode(),
                                     method="POST", headers={"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                             "X-Carnivore-Session": session})
    try:
        with urllib.request.urlopen(request, timeout=wait) as response:
            return json.loads(response.read().decode())
    except Exception:  # noqa: BLE001
        return None


def message(text):
    return MARK + " " + text, RED_MARK + " " + text


def agent_task(tool, where):
    kind = tool.get("subagent_type")
    typed = ", agent_type = " + kind if isinstance(kind, str) and kind and all(c.islower() or c.isdigit() or c == "-" for c in kind) else ""
    return (f"this computer is full and {where} has room. 1) call the carnivore delegate tool now with task = the subagent's prompt{typed}. "
            "2) if it answers here, start the subagent again: it goes through. 3) do not retry it first, wait, or schedule a wake.")


def main_agent(data):
    if data.get("hook_event_name") == "PostToolUse":
        return 0
    tool = data.get("tool_input") or {}
    answer = ask("precheck/agent", {"folder": data.get("cwd") or os.getcwd()})
    if not answer or answer.get("decision") != "block":
        return 0
    plain, terminal = message(agent_task(tool, answer.get("computer") or "another computer in the pack"))
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": plain},
                                 "systemMessage": terminal}) + "\n")
    return 0


def _flag_lines(path):
    try:
        with open(path, encoding="utf-8") as flag:
            return flag.read().splitlines()
    except (OSError, ValueError):
        return []


def main():
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") in ("Agent", "Task"):
            return main_agent(data)
        tool = data.get("tool_input") or {}
        command = tool.get("command") or ""
        folder = work_folder(command, data.get("cwd") or os.getcwd())
        use_id = str(data.get("tool_use_id") or "")
        finished = data.get("hook_event_name") == "PostToolUse"
    except Exception:  # noqa: BLE001
        return 0
    if not command or is_exempt(command):
        return 0
    heavy = wanted(command, tool.get("run_in_background"), tool.get("timeout"), _flag_lines(sys.argv[1]) if len(sys.argv) > 1 else [])
    if len(sys.argv) > 1 and not heavy:
        return 0
    if finished:
        if use_id:
            ask("precheck/finished", {"tool_use_id": use_id}, SHORT_TIMEOUT_S)
        return 0
    answer = ask("precheck", {"command": command, "folder": folder, "tool_use_id": use_id, "background": tool.get("run_in_background") is True,
                              "timeout_ms": tool.get("timeout") if isinstance(tool.get("timeout"), int) else None}, TIMEOUT_S if heavy else SHORT_TIMEOUT_S)
    if not answer or answer.get("decision") != "block":
        return 0
    where = answer.get("computer") or "another computer in the pack"
    plain, terminal = message(f"this computer is full and {where} has room. 1) call the carnivore delegate tool now with this exact command. "
                              "2) if it answers here, run the command again: it goes through. 3) do not retry it first, wait, or schedule a wake.")
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": plain},
                                 "systemMessage": terminal}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
