
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import pytest

from src.core.codex_helpers import constants as K

UNAPPROVED = "0381;6afe2b09;;71394CAA-954A-47EF-9BB1-D0FA4C0A57C5"
APPROVED = "03c1;6afe2b09;;71394CAA-954A-47EF-9BB1-D0FA4C0A57C5"

needs_xattr = pytest.mark.skipif(sys.platform != "darwin" or not os.path.exists(K.XATTR_PATH),
                                 reason="quarantine attributes are a macOS feature")

_ANSWERS = '''
import os, sys
open(sys.argv[0] + ".pid", "w").write(str(os.getpid()))
open(sys.argv[0] + ".argv", "w").write(" ".join(sys.argv[1:]))
out = sys.stdout.buffer
out.write(bytes.fromhex("000012040000000000000400100000000500004000000600004000"))
out.flush()
preface = b"PRI * HTTP/2.0\\r\\n\\r\\nSM\\r\\n\\r\\n"
if sys.stdin.buffer.read(len(preface)) != preface:
    sys.exit(0)
out.write(bytes.fromhex("00000408000000000000ff0001") + bytes.fromhex("000000040100000000"))
out.flush()
sys.stdin.buffer.read()
'''

_HANGS = '''
import os, sys, time
open(sys.argv[0] + ".pid", "w").write(str(os.getpid()))
time.sleep(600)
'''


def _shebang_python() -> str:
    for candidate in (sys.executable, os.path.realpath(sys.executable)):
        if candidate and " " not in candidate:
            return candidate
    return "/usr/bin/env python3"


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!{_shebang_python()}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def make_install(root: Path, host: Optional[str] = "answers") -> Path:
    folder = root / "codex" / "0.170.0" / "bin"
    folder.mkdir(parents=True)
    codex = _script(folder / "codex", "print('codex-cli 0.170.0')\n")
    _script(folder / "codex-exec-server", "import time\ntime.sleep(600)\n")
    if host is not None:
        set_host(codex, host)
    return codex


def set_host(codex: Path, behavior: str) -> Path:
    return _script(codex.parent / K.HOST_NAME, _ANSWERS if behavior == "answers" else _HANGS)


def host_argv(codex: Path) -> str:
    return (codex.parent / (K.HOST_NAME + ".argv")).read_text()


def quarantine(path: Path, flag: str) -> None:
    subprocess.run([K.XATTR_PATH, "-w", K.QUARANTINE_ATTR, flag, str(path)], check=True)


def host_pid(codex: Path) -> int:
    return int((codex.parent / (K.HOST_NAME + ".pid")).read_text())


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
