
from __future__ import annotations

import os
import re
import shlex
import subprocess
from typing import Dict, List, Optional, Tuple

from src.core.machine_stats import libproc_snapshot

MAX_LABEL_LEN = 28

_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SAFE_CHARS_RE = re.compile(r"[^a-z0-9._ -]+")
_PY_VER_RE = re.compile(r"^python(\d+(\.\d+)?)?$")

_AGENT_EXES = frozenset({"claude", "codex", "agy", "antigravity", "gemini"})
_SHELL_EXES = frozenset({"zsh", "bash", "sh", "dash", "fish", "ksh", "tcsh", "csh", "tmux", "login", "script"})
_RENDER_EXES = frozenset({"blender", "ffmpeg", "ffprobe", "handbrake", "handbrakecli", "magick", "convert", "sox", "gs"})
_DB_EXES = frozenset({"postgres", "postmaster", "mysqld", "mariadbd", "redis-server", "mongod", "sqlite3", "clickhouse-server"})
_BUILD_EXES = frozenset({
    "clang", "clang++", "gcc", "g++", "cc", "c++", "ld", "lld", "rustc", "swiftc", "swift",
    "xcodebuild", "make", "gmake", "cmake", "ninja", "esbuild", "swc", "tsc", "vite",
    "webpack", "rollup", "parcel", "turbo", "bazel", "gradle", "mvn", "javac", "go", "cargo",
    "docker", "podman", "docker-buildx", "buildkitd", "tar", "gzip", "zstd", "xz", "zip", "unzip", "rsync",
})
_TEST_EXES = frozenset({"pytest", "vitest", "jest", "mocha", "playwright", "cypress", "k6"})
_BROWSER_TOKENS = (
    ("google chrome helper", "chrome helper"),
    ("google chrome", "chrome"),
    ("brave browser helper", "brave helper"),
    ("brave browser", "brave"),
    ("chromium helper", "chromium helper"),
    ("chromium", "chromium"),
    ("electron helper", "electron helper"),
    ("electron", "electron"),
    ("safari", "safari"),
    ("firefox", "firefox"),
    ("webkit", "webkit"),
)

_NODE_TOOLS: Dict[str, Tuple[str, str]] = {
    "claude": ("claude", "agent"),
    "codex": ("codex", "agent"),
    "agy": ("agy", "agent"),
    "gemini": ("gemini", "agent"),
    "vitest": ("vitest", "test"),
    "jest": ("jest", "test"),
    "playwright": ("playwright", "test"),
    "mocha": ("mocha", "test"),
    "vite": ("vite", "build"),
    "tsc": ("tsc", "build"),
    "svelte-check": ("svelte-check", "build"),
    "svelte-kit": ("svelte-kit", "build"),
    "eslint": ("eslint", "build"),
    "prettier": ("prettier", "build"),
    "webpack": ("webpack", "build"),
    "esbuild": ("esbuild", "build"),
    "rollup": ("rollup", "build"),
    "next": ("next", "build"),
    "nuxt": ("nuxt", "build"),
    "astro": ("astro", "build"),
    "remotion": ("remotion", "render"),
    "electron": ("electron", "browser"),
    "npm": ("npm", "build"),
    "npx": ("npx", "build"),
    "pnpm": ("pnpm", "build"),
    "yarn": ("yarn", "build"),
    "tsx": ("tsx", "runtime"),
    "ts-node": ("ts-node", "runtime"),
    "tailwindcss": ("tailwind", "build"),
    "typescript-language-server": ("tsserver", "build"),
    "tsserver": ("tsserver", "build"),
}

_PY_MODULES: Dict[str, Tuple[str, str]] = {
    "pytest": ("pytest", "test"),
    "unittest": ("unittest", "test"),
    "mypy": ("mypy", "build"),
    "ruff": ("ruff", "build"),
    "flake8": ("flake8", "build"),
    "black": ("black", "build"),
    "pylint": ("pylint", "build"),
    "pip": ("pip", "build"),
    "venv": ("venv", "build"),
    "uvicorn": ("uvicorn", "runtime"),
    "gunicorn": ("gunicorn", "runtime"),
    "http": ("http.server", "runtime"),
    "src.main": ("carnivore-server", "system"),
    "src.core.mcp_bridge": ("mcp-bridge", "mcp"),
}

_PY_SCRIPTS: Dict[str, Tuple[str, str]] = {
    "pytest": ("pytest", "test"),
    "ruff": ("ruff", "build"),
    "mypy": ("mypy", "build"),
    "flake8": ("flake8", "build"),
    "black": ("black", "build"),
    "uvicorn": ("uvicorn", "runtime"),
    "gunicorn": ("gunicorn", "runtime"),
    "celery": ("celery", "runtime"),
    "pip": ("pip", "build"),
    "pip3": ("pip", "build"),
    "poetry": ("poetry", "build"),
    "uv": ("uv", "build"),
    "aws": ("aws", "tool"),
    "ansible": ("ansible", "tool"),
    "jupyter": ("jupyter", "runtime"),
    "mcp-bridge": ("mcp-bridge", "mcp"),
}

_GIT_SUBS = frozenset({
    "status", "diff", "fetch", "pull", "push", "clone", "gc", "repack", "pack-objects",
    "fsck", "commit", "rebase", "merge", "log", "grep", "checkout", "worktree", "bundle",
    "rev-list", "index-pack", "upload-pack", "receive-pack", "ls-files", "submodule",
})

_PKG_SUBS = frozenset({"test", "build", "dev", "lint", "check", "install", "ci", "pack", "publish", "preview"})
_TOOL_SUBS: Dict[str, frozenset] = {
    "cargo": frozenset({"build", "test", "check", "clippy", "run", "doc", "fmt", "install"}),
    "go": frozenset({"build", "test", "run", "vet", "mod", "generate", "install"}),
    "docker": frozenset({"build", "buildx", "compose", "run", "exec", "pull", "push", "ps", "logs"}),
    "brew": frozenset({"install", "upgrade", "update", "reinstall", "cleanup"}),
    "gh": frozenset({"pr", "issue", "run", "release", "api", "repo", "auth"}),
    "terraform": frozenset({"plan", "apply", "init", "validate", "destroy"}),
}


def _clean_label(text: str) -> str:
    cleaned = _SAFE_CHARS_RE.sub(" ", text.lower()).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:MAX_LABEL_LEN].strip() or "process"


def _basename(token: str) -> str:
    base = os.path.basename(token.rstrip("/\\"))
    if base.startswith("-"):
        base = base.lstrip("-")
    return base.lower()


def _split_argv(command: str) -> List[str]:
    text = (command or "").strip()
    if not text:
        return []
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _ENV_ASSIGN_RE.match(tok):
            i += 1
            continue
        if _basename(tok) == "env" and i + 1 < len(tokens):
            i += 1
            while i < len(tokens) and (tokens[i].startswith("-") or _ENV_ASSIGN_RE.match(tokens[i])):
                i += 1
            continue
        break
    return tokens[i:]


def _match_browser(command: str) -> Optional[Tuple[str, str]]:
    low = command.lower()
    exe_part = low.split(" -", 1)[0]
    for needle, label in _BROWSER_TOKENS:
        if needle in exe_part:
            return (label, "browser")
    return None


def _summarize_python(rest: List[str]) -> Tuple[str, str]:
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok == "-m" and i + 1 < len(rest):
            mod = rest[i + 1].strip().lower()
            for prefix, pair in _PY_MODULES.items():
                if mod == prefix or mod.startswith(prefix + "."):
                    return pair
            root = mod.split(".", 1)[0]
            if root in _PY_MODULES:
                return _PY_MODULES[root]
            return ("python", "runtime")
        if tok == "-c":
            return ("python", "runtime")
        if tok.startswith("-"):
            i += 1
            continue
        base = _basename(tok)
        if base in _PY_SCRIPTS:
            return _PY_SCRIPTS[base]
        if "mcp_bridge" in base or "mcp-bridge" in base:
            return ("mcp-bridge", "mcp")
        return ("python", "runtime")
    return ("python", "runtime")


def _summarize_node(exe: str, rest: List[str]) -> Tuple[str, str]:
    for tok in rest:
        if tok.startswith("-"):
            continue
        base = _basename(tok)
        stem = base[:-3] if base.endswith(".js") else (base[:-4] if base.endswith((".mjs", ".cjs")) else base)
        if stem in _NODE_TOOLS:
            return _NODE_TOOLS[stem]
        if "mcp" in stem and "bridge" in stem:
            return ("mcp-bridge", "mcp")
        parts = [p.lower() for p in tok.replace("\\", "/").split("/") if p]
        for seg in reversed(parts[-3:]):
            s = seg[:-3] if seg.endswith(".js") else seg
            if s in _NODE_TOOLS:
                return _NODE_TOOLS[s]
        break
    return (exe, "runtime")


def _summarize_pkg_runner(exe: str, rest: List[str]) -> Tuple[str, str]:
    non_flags = [t for t in rest if not t.startswith("-")]
    if not non_flags:
        return (exe, "build")
    first = non_flags[0].lower()
    if exe in ("npx", "bunx"):
        tool = _basename(first)
        if tool in _NODE_TOOLS:
            return _NODE_TOOLS[tool]
        return (exe, "build")
    if first == "run" and len(non_flags) >= 2:
        script = non_flags[1].lower()
        if script in _PKG_SUBS:
            role = "test" if script == "test" else "build"
            return (f"{exe} {script}", role)
        return (f"{exe} run", "build")
    if first in _PKG_SUBS:
        role = "test" if first == "test" else "build"
        return (f"{exe} {first}", role)
    return (exe, "build")


def summarize_process(command: str) -> Tuple[str, str]:
    if not command or not command.strip():
        return ("process", "tool")
    browser = _match_browser(command)
    if browser is not None:
        return browser
    tokens = _split_argv(command)
    if not tokens:
        return ("process", "tool")
    exe = _basename(tokens[0])
    rest = tokens[1:]

    if _PY_VER_RE.match(exe):
        return _summarize_python(rest)
    if exe in ("node", "bun", "deno"):
        return _summarize_node(exe, rest)
    if exe in ("npm", "pnpm", "yarn", "npx", "bunx"):
        return _summarize_pkg_runner(exe, rest)
    if exe == "git":
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"):
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            sub = tok.lower()
            if sub in _GIT_SUBS:
                return (f"git {sub}", "git")
            break
        return ("git", "git")
    if exe in _TOOL_SUBS:
        allowed = _TOOL_SUBS[exe]
        for tok in rest:
            if tok.startswith("-"):
                continue
            sub = tok.lower()
            if sub in allowed:
                role = "test" if sub == "test" else ("build" if exe in _BUILD_EXES else "tool")
                return (f"{exe} {sub}", role)
            break
        return (exe, "build" if exe in _BUILD_EXES else "tool")
    if exe in _AGENT_EXES:
        return (exe, "agent")
    if exe in _TEST_EXES:
        return (exe, "test")
    if exe in _RENDER_EXES:
        return (exe, "render")
    if exe in _SHELL_EXES:
        return (exe, "shell")
    if exe in _DB_EXES:
        return (exe, "db")
    if exe in _BUILD_EXES:
        return (exe, "build")
    if "mcp" in exe and "bridge" in exe:
        return ("mcp-bridge", "mcp")
    return (_clean_label(exe), "tool")


def read_commands() -> Dict[int, str]:
    snap = libproc_snapshot.snapshot(max_age=2.0)
    if snap is not None:
        return {row.pid: row.command for row in snap}
    try:
        done = subprocess.run(["ps", "-o", "pid=,args=", "-ax"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    if done.returncode != 0:
        return {}
    out: Dict[int, str] = {}
    for line in done.stdout.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        pid_text, _, cmd = stripped.partition(" ")
        if pid_text.isdigit() and cmd:
            out[int(pid_text)] = cmd.strip()
    return out
