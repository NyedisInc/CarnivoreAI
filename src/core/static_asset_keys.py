
from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path
from typing import Callable, Iterable, Optional

KEY_LENGTH = 12

STATIC_PREFIX = "/static/"

IMMUTABLE = "public, max-age=31536000, immutable"

REVALIDATE = "no-cache, must-revalidate"

_SRC_TAG = re.compile(r"""<[a-zA-Z][^>]*\bsrc\s*=\s*["'](/static/[^"']*)["']""")
_LINK_TAG = re.compile(
    r"""<link\b[^>]*\bhref\s*=\s*["'](/static/[^"']*)["']""", re.IGNORECASE
)

_LOCK = threading.Lock()

DEFAULT_CLIENT_DIR = Path(__file__).resolve().parent.parent.parent / "client"

SHELL_NAME = "index.html"

EXTRA_SHELL_NAMES: tuple[str, ...] = ("popout.html",)

KEYED_PAGE_NAMES: tuple[str, ...] = (*EXTRA_SHELL_NAMES, "style-guide.html", "setup.html")

MODULE_DIR = "dist"

MODULE_FAMILIES: dict[str, str] = {
    "app.js": "chunk-",
    "popout.js": "popout-chunk-",
    "style-guide.js": "style-guide-chunk-",
}

_MODULE_PATH = re.compile(rf"{MODULE_DIR}/@([0-9a-f]{{{KEY_LENGTH}}})/([^/]+)")

_MODULE_BUILDS: dict[tuple[str, str], tuple[str, dict[str, str]]] = {}

_KEY_CACHE: dict[str, tuple[int, int, str]] = {}

_PATH_CACHE: dict[tuple[str, str], Optional[Path]] = {}


StatFile = Callable[[Path], os.stat_result]


def content_key(path: Path, *, stat_file: StatFile = Path.stat) -> Optional[str]:
    try:
        stat_result = stat_file(path)
    except OSError:
        return None
    stamp = (stat_result.st_size, stat_result.st_mtime_ns)
    cache_id = str(path)
    with _LOCK:
        cached = _KEY_CACHE.get(cache_id)
        if cached is not None and (cached[0], cached[1]) == stamp:
            return cached[2]
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:KEY_LENGTH]
    except OSError:
        return None
    with _LOCK:
        _KEY_CACHE[cache_id] = (stamp[0], stamp[1], digest)
    return digest


def key_is_current(path: Path, key: str) -> bool:
    if not key:
        return False
    return content_key(path) == key


def cache_control_for(path: Optional[Path], requested_key: str) -> str:
    if path is None or not key_is_current(path, requested_key):
        return REVALIDATE
    return IMMUTABLE


def url_to_path(url: str, client_dir: Path) -> Optional[Path]:
    if not url.startswith(STATIC_PREFIX):
        return None
    cache_id = (url, str(client_dir))
    with _LOCK:
        if cache_id in _PATH_CACHE:
            return _PATH_CACHE[cache_id]
    candidate = (client_dir / url[len(STATIC_PREFIX):]).resolve()
    try:
        candidate.relative_to(client_dir.resolve())
    except ValueError:
        candidate = None
    with _LOCK:
        _PATH_CACHE[cache_id] = candidate
    return candidate


def module_build_key(entry: str, client_dir: Path, *, stat_file: StatFile = Path.stat) -> str:
    root, prefix = client_dir / MODULE_DIR, MODULE_FAMILIES[entry]
    try:
        names = sorted(n for n in os.listdir(root) if n == entry or (n.startswith(prefix) and n.endswith(".js")))
    except OSError:
        return ""
    files = {name: content_key(root / name, stat_file=stat_file) or "" for name in names}
    if entry not in files or not all(files.values()):
        return ""
    folded = "".join(f"{name} {key}\n" for name, key in files.items())
    build = hashlib.sha256(folded.encode("utf-8")).hexdigest()[:KEY_LENGTH]
    with _LOCK:
        _MODULE_BUILDS[(str(client_dir), entry)] = (build, files)
    return build


def split_module_path(path: str) -> tuple[str, str]:
    match = _MODULE_PATH.fullmatch(path)
    return (f"{MODULE_DIR}/{match[2]}", match[1]) if match else (path, "")


def module_cache_control(path: str, build: str, client_dir: Path) -> str:
    name = path.rpartition("/")[2]
    with _LOCK:
        held = next((files[name] for (root, _), (key, files) in _MODULE_BUILDS.items()
                     if key == build and root == str(client_dir) and name in files), "")
    return cache_control_for(client_dir / path, held)


def render(html: str, client_dir: Path, *, stat_file: StatFile = Path.stat) -> str:
    def rewrite(match: "re.Match[str]") -> str:
        url = match.group(1)
        if "?" in url:
            return match.group(0)
        folder, _, name = url.rpartition("/")
        if folder == STATIC_PREFIX + MODULE_DIR and name in MODULE_FAMILIES:
            build = module_build_key(name, client_dir, stat_file=stat_file)
            return match.group(0).replace(url, f"{folder}/@{build}/{name}", 1) if build else match.group(0)
        path = url_to_path(url, client_dir)
        if path is None:
            return match.group(0)
        key = content_key(path, stat_file=stat_file)
        if not key:
            return match.group(0)
        return match.group(0).replace(url, f"{url}?v={key}", 1)

    return _LINK_TAG.sub(rewrite, _SRC_TAG.sub(rewrite, html))


def shell_fingerprint(html: str) -> tuple[float, int]:
    digest = hashlib.sha256(html.encode("utf-8")).digest()
    return (float(int.from_bytes(digest[:6], "big")), len(html))


def iter_static_urls(html: str) -> Iterable[str]:
    found = [(m.start(), m.group(1)) for m in _SRC_TAG.finditer(html)]
    found += [(m.start(), m.group(1)) for m in _LINK_TAG.finditer(html)]
    for _, url in sorted(found):
        yield url


def warm(client_dir: Path, shell: Path) -> int:
    try:
        html = shell.read_text(encoding="utf-8")
    except OSError:
        return 0
    return sum(1 for url in iter_static_urls(render(html, client_dir)) if "?v=" in url)


_SHELL_PATHS_CACHE: dict[str, tuple[int, int, tuple[Path, ...]]] = {}


def _shell_asset_paths(client_dir: Path, name: str = SHELL_NAME) -> tuple[Path, ...]:
    shell = client_dir / name
    try:
        stat_result = shell.stat()
    except OSError:
        return ()
    stamp = (stat_result.st_size, stat_result.st_mtime_ns)
    cache_id = f"{client_dir}|{name}"
    with _LOCK:
        cached = _SHELL_PATHS_CACHE.get(cache_id)
        if cached is not None and cached[:2] == stamp:
            return cached[2]
    try:
        html = shell.read_text(encoding="utf-8")
    except OSError:
        return ()
    paths = [shell]
    for url in iter_static_urls(html):
        path = url_to_path(url.split("?", 1)[0], client_dir)
        if path is not None:
            paths.append(path)
    result = tuple(paths)
    with _LOCK:
        _SHELL_PATHS_CACHE[cache_id] = (stamp[0], stamp[1], result)
    return result


def client_build_key(client_dir: Path = DEFAULT_CLIENT_DIR, *, stat_file: StatFile = Path.stat) -> str:
    paths = _shell_asset_paths(client_dir)
    if not paths:
        return ""
    for name in EXTRA_SHELL_NAMES:
        previous = set(paths)
        paths += tuple(p for p in _shell_asset_paths(client_dir, name) if p not in previous)
    folded = hashlib.sha256()
    for path in paths:
        if path.parent.name == MODULE_DIR and path.name in MODULE_FAMILIES:
            key = module_build_key(path.name, path.parent.parent, stat_file=stat_file)
            if not key:
                return ""
        else:
            key = content_key(path, stat_file=stat_file) or "-"
        folded.update(key.encode("ascii"))
        folded.update(b"\n")
    return folded.hexdigest()[:KEY_LENGTH]


def reset_for_tests() -> None:
    with _LOCK:
        _KEY_CACHE.clear()
        _PATH_CACHE.clear()
        _SHELL_PATHS_CACHE.clear()
        _MODULE_BUILDS.clear()
