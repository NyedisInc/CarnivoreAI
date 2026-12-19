
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional

from src.core.codex_helpers import constants as K
from src.core.codex_helpers import spawn_watch
from src.core.codex_helpers.update import BrewRun

TRIPLE = "aarch64-apple-darwin"
LIBRARY = "libvoice.dylib"
MACHO = b"\xcf\xfa\xed\xfe"


def make_npm(prefix: Path, version: str, *, nested: bool = True, platform_dir: str = "codex-darwin-arm64",
             triple: str = TRIPLE, exec_server: bool = False) -> Path:
    npm_root = prefix / "lib" / "node_modules"
    package = npm_root / "@openai" / "codex"
    base = (package / "node_modules" / "@openai") if nested else (npm_root / "@openai")
    for old in (package, npm_root / "@openai" / platform_dir):
        if old.exists():
            shutil.rmtree(old)
    (package / "bin").mkdir(parents=True, exist_ok=True)
    (package / "bin" / "codex.js").write_text("#!/usr/bin/env node\n" + "x" * (9143 - len("#!/usr/bin/env node\n")))
    (package / "package.json").write_text(json.dumps({"name": "@openai/codex", "version": version}))
    native = base / platform_dir / "vendor" / triple / "bin"
    native.mkdir(parents=True, exist_ok=True)
    for name in ("codex", K.HOST_NAME) + ((("codex-exec-server",)) if exec_server else ()):
        (native / name).write_bytes(MACHO + f" native {name} {version}".encode())
        (native / name).chmod(0o755)
    voice = native.parent / "codex-resources" / "voice" / "bin"
    voice.mkdir(parents=True, exist_ok=True)
    (voice / "codex-voice-host").write_bytes(MACHO + f" voice {version}".encode())
    (voice / "codex-voice-host").chmod(0o755)
    library = native.parent / "codex-resources" / "voice" / "lib" / LIBRARY
    library.parent.mkdir(parents=True, exist_ok=True)
    library.write_bytes(MACHO + f" library {version}".encode())
    bindir = prefix / "bin"
    bindir.mkdir(exist_ok=True)
    for tool in ("npm", "node"):
        (bindir / tool).write_text("#!/bin/sh\n")
        (bindir / tool).chmod(0o755)
    link = bindir / "codex"
    if link.is_symlink():
        link.unlink()
    link.symlink_to(package / "bin" / "codex.js")
    return link


def native_folders(npm_root: Path) -> Iterator[Path]:
    for base in (npm_root / "@openai" / "codex" / "node_modules" / "@openai", npm_root / "@openai"):
        yield from base.glob("codex-*/vendor/*/bin")


class FakeProcesses:

    def __init__(self, prefix: Path, view: str = "0.175.0") -> None:
        self.prefix, self.view, self.calls = prefix, view, []  # type: Path, str, List[List[str]]
        self.codesign_fails: Callable[[List[str]], Optional[str]] = lambda argv: None
        self.version_says: Optional[str] = None
        self.install_fails: Callable[[List[str]], bool] = lambda argv: False
        self.envs: List[Dict[str, str]] = []
        self.die_mid_install: Optional[str] = None
        self.on_live_install: Optional[Callable[[], None]] = None

    def __call__(self, argv, timeout, env) -> BrewRun:
        self.calls.append(list(argv))
        self.envs.append(dict(env))
        tool = os.path.basename(argv[0])
        if tool == "codesign":
            why = self.codesign_fails(list(argv))
            return BrewRun(3 if why else 0, "", why or "")
        if tool == "node":
            return self._codex_version(Path(argv[1]))
        if argv[1] == "view":
            return BrewRun(0, self.view + "\n", "")
        return self._install(argv)

    def _codex_version(self, entry: Path) -> BrewRun:
        if self.version_says:
            return BrewRun(0, f"codex-cli {self.version_says}\n", "")
        if not entry.read_text():
            return BrewRun(0, "", "")
        native = next(native_folders(entry.parents[1].parents[1]), None)
        said = re.search(rb"native codex (\S+)", (native / "codex").read_bytes()) if native and (native / "codex").is_file() else None
        return BrewRun(0, f"codex-cli {said.group(1).decode()}\n", "") if said else BrewRun(1, "", "could not start the native codex")

    def _install(self, argv) -> BrewRun:
        if self.install_fails(list(argv)):
            return BrewRun(1, "", "npm ERR! network")
        assert "--ignore-scripts" in argv and "--no-audit" in argv and "--no-fund" in argv and "--prefix" in argv, argv
        target = argv[-1].split("@")[-1]
        prefix = Path(argv[argv.index("--prefix") + 1])
        if prefix == self.prefix:
            spawn_watch.notify(os.getpid())
            if self.on_live_install:
                self.on_live_install()
        make_npm(prefix, target)
        if self.die_mid_install and prefix == self.prefix:
            return self._die()
        return BrewRun(0, "added 2 packages", "")

    def _die(self) -> BrewRun:
        npm_root = self.prefix / "lib" / "node_modules" / "@openai"
        if self.die_mid_install == "raises":
            raise OSError("npm could not be run")
        if self.die_mid_install == "node_modules_gone":
            shutil.rmtree(self.prefix / "lib" / "node_modules")
        if self.die_mid_install == "scope_gone":
            shutil.rmtree(npm_root)
        if self.die_mid_install == "package_gone":
            shutil.rmtree(npm_root / "codex")
        if self.die_mid_install == "native_gone":
            shutil.rmtree(next(native_folders(npm_root.parent)).parents[2])
        if self.die_mid_install == "link_gone":
            (self.prefix / "bin" / "codex").unlink()
        return BrewRun(-9, "", "killed", timed_out=True)

    def installs(self) -> List[List[str]]:
        return [c for c in self.calls if len(c) > 1 and c[1] == "install"]


def kill_install(prefix: Path, mode: str) -> None:
    lib = prefix / "lib" / "node_modules"
    if mode == "node_modules_gone":
        shutil.rmtree(lib)
    elif mode == "scope_gone":
        shutil.rmtree(lib / "@openai")
    elif mode == "package_gone":
        shutil.rmtree(lib / "@openai" / "codex")
        for beside in (lib / "@openai").glob("codex-*"):
            shutil.rmtree(beside)
    (prefix / "bin" / "codex").unlink()
