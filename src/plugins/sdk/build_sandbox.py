
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, List, Sequence

from src.plugins.runtime import sandbox
from src.plugins.runtime.sandbox import SandboxUnavailable

__all__ = ["SandboxUnavailable", "node_command", "short_env"]


def short_env(out_dir: Path, **extra: str) -> Dict[str, str]:
    return {"PATH": sandbox.SAFE_PATH, "HOME": str(out_dir.parent), "LANG": "en_US.UTF-8", **extra}


def node_command(script: Path, args: Sequence[str], *, tool_reads: Sequence[Path], content: Path, out_dir: Path) -> List[str]:
    node = sandbox._find_node()
    sandbox.require_backend()
    layout = sandbox.Layout(
        interpreter=node, stdlib_root=node.parent.parent, runtime_dir=script.parent, code_dir=content, data_dir=out_dir.parent, runtime_kind="node",
        read_roots=(*tool_reads, *sandbox._homebrew_dependency_roots(node)), exec_paths=(node,), files_name=out_dir.name)
    sandbox.ready_files_dir(out_dir)
    cmd = [str(node), str(script), *args]
    if sys.platform != "darwin":
        return sandbox.build_polyglot_command(layout, None, cmd)
    if not os.path.exists("/usr/bin/sandbox-exec"):
        raise SandboxUnavailable("sandbox-exec is not available")
    try:
        return ["/usr/bin/sandbox-exec", "-p", sandbox.render_profile(layout), *cmd]
    except ValueError as exc:
        raise SandboxUnavailable(f"{exc}. rename that folder (no quotes, brackets, semicolons or backslashes) and build again") from exc
