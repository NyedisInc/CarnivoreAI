
from __future__ import annotations

import json
import os
import re
import select
import shlex
import stat
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import structlog

from src.core.codex_config.strip_hooks import CODEX_DIR_ENV_VAR, default_codex_dir
from src.core.config_files_io import atomic_write
from src.core.safe_file_write import SafeFileWriteError, UnsafeFileTargetError, write_private_file
from src.core.test_write_guard import assert_test_write_allowed, running_under_test

logger = structlog.get_logger()

SCRIPT_NAME = "codex_carnivore_hook.py"
MATCHER = "mcp__.*carnivore.*"
HOOK_TIMEOUT = 2
RPC_TIMEOUT_S = 5.0

_TRUST_HASH_RE = re.compile(r'^\s*trusted_hash\s*=\s*"[^"]*"\s*$')

TrustQueryFn = Callable[[Path, str], Optional[Tuple[str, str]]]


def hook_command(state_dir: Path, python: str = sys.executable) -> str:
    script = Path(state_dir) / "bin" / SCRIPT_NAME
    return f"{shlex.quote(python)} -I {shlex.quote(str(script))}"


def _wanted_matcher(command: str) -> Dict[str, Any]:
    return {
        "matcher": MATCHER,
        "hooks": [
            {
                "type": "command",
                "command": command,
                "timeout": HOOK_TIMEOUT,
            }
        ],
    }


def _is_our_matcher(entry: Any) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return False
    return any(isinstance(h, dict) and SCRIPT_NAME in str(h.get("command") or "") for h in entry["hooks"])


def ensure_hook_script(state_dir: Path) -> Path:
    source = Path(__file__).with_name("carnivore_sentence_hook.py")
    data = source.read_bytes()
    target = Path(state_dir) / "bin" / SCRIPT_NAME
    if target.is_file() and not target.is_symlink():
        try:
            if target.read_bytes() == data:
                return target
        except OSError:
            pass
    write_private_file(Path(state_dir) / "bin", SCRIPT_NAME, data, 0o644)
    return target


def _resolve_codex_binary() -> Optional[str]:
    from src.core.provider_ledger import refresh_poke
    from src.core.sessions.codex_update import codex_install_candidates

    return refresh_poke.resolve_binary("codex", codex_install_candidates())


def _query_codex_hook_trust(codex_dir: Path, script_marker: str = SCRIPT_NAME) -> Optional[Tuple[str, str]]:
    codex_bin = _resolve_codex_binary()
    if not codex_bin:
        return None
    env = dict(os.environ)
    env["CODEX_HOME"] = str(codex_dir)
    bin_dir = str(Path(codex_bin).parent)
    cur_path = env.get("PATH", "")
    parts = [p for p in (bin_dir, "/opt/homebrew/bin", "/usr/local/bin", cur_path) if p]
    env["PATH"] = os.pathsep.join(parts)
    payload = "\n".join(
        json.dumps(msg)
        for msg in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "carnivore", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "hooks/list", "params": {}},
        )
    ) + "\n"
    try:
        proc = subprocess.Popen(
            [codex_bin, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=env,
            cwd=str(codex_dir),
        )
    except OSError as exc:
        logger.warning("codex_sentence_hook_rpc_spawn_failed", error=type(exc).__name__)
        return None

    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(payload)
        proc.stdin.flush()

        deadline = time.monotonic() + RPC_TIMEOUT_S
        fd = proc.stdout.fileno()
        buf = ""
        while time.monotonic() < deadline:
            remaining = max(0.01, deadline - time.monotonic())
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                break
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            buf += chunk.decode("utf-8", errors="replace")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("id") != 2:
                    continue
                for group in (msg.get("result") or {}).get("data") or []:
                    for hook in group.get("hooks") or []:
                        if script_marker in str(hook.get("command") or ""):
                            key = hook.get("key")
                            current_hash = hook.get("currentHash")
                            if isinstance(key, str) and isinstance(current_hash, str) and key and current_hash:
                                return key, current_hash
                return None
    except OSError:
        return None
    finally:
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
    return None


def _has_trust_entry(toml_path: Path, key: str) -> bool:
    try:
        parsed = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False
    state = (parsed.get("hooks") or {}).get("state")
    if not isinstance(state, dict):
        return False
    entry = state.get(key)
    return isinstance(entry, dict) and str(entry.get("trusted_hash") or "").startswith("sha256:")


def _upsert_trust_toml(toml_text: str, key: str, current_hash: str) -> Optional[str]:
    escaped_key = key.replace("\\", "\\\\").replace('"', '\\"')
    header = f'[hooks.state."{escaped_key}"]'
    hash_line = f'trusted_hash = "{current_hash}"\n'

    lines = toml_text.splitlines(keepends=True)
    header_idx: Optional[int] = None
    for idx, line in enumerate(lines):
        if line.strip() == header:
            header_idx = idx
            break

    if header_idx is None:
        prefix = toml_text
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        if prefix and not prefix.endswith("\n\n"):
            prefix += "\n"
        return f"{prefix}{header}\n{hash_line}"

    end_idx = len(lines)
    for idx in range(header_idx + 1, len(lines)):
        if lines[idx].lstrip().startswith("["):
            end_idx = idx
            break

    for idx in range(header_idx + 1, end_idx):
        if _TRUST_HASH_RE.match(lines[idx]):
            if lines[idx].strip() == hash_line.strip():
                return None
            lines[idx] = hash_line
            return "".join(lines)

    lines.insert(header_idx + 1, hash_line)
    return "".join(lines)


def _write_trust_entry(toml_path: Path, key: str, current_hash: str) -> bool:
    assert_test_write_allowed(toml_path)
    if toml_path.is_symlink():
        return False
    try:
        original = toml_path.read_text(encoding="utf-8") if toml_path.exists() else ""
        mode = stat.S_IMODE(toml_path.stat().st_mode) if toml_path.exists() else 0o600
    except OSError as exc:
        logger.warning("codex_sentence_trust_read_failed", path=str(toml_path), error=type(exc).__name__)
        return False

    try:
        if original:
            tomllib.loads(original)
        updated = _upsert_trust_toml(original, key, current_hash)
        if updated is None:
            return False
        tomllib.loads(updated)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        logger.warning("codex_sentence_trust_toml_invalid", path=str(toml_path), error=type(exc).__name__)
        return False

    try:
        atomic_write(toml_path, updated, mode=mode)
    except OSError as exc:
        logger.warning("codex_sentence_trust_write_failed", path=str(toml_path), error=type(exc).__name__)
        return False
    return True


def install_codex_home(
    codex_dir: Path,
    state_dir: Path,
    *,
    python: str = sys.executable,
    query_trust: Optional[TrustQueryFn] = None,
) -> str:
    if not codex_dir.is_dir() or codex_dir.is_symlink():
        return "no_codex"

    hooks_path = codex_dir / "hooks.json"
    toml_path = codex_dir / "config.toml"
    assert_test_write_allowed(hooks_path)

    try:
        ensure_hook_script(state_dir)
    except (OSError, SafeFileWriteError, UnsafeFileTargetError) as exc:
        logger.warning("codex_sentence_script_copy_failed", error=type(exc).__name__)
        return "failed"

    if hooks_path.is_symlink():
        return "failed"

    command = hook_command(state_dir, python=python)
    wanted = _wanted_matcher(command)

    if hooks_path.exists():
        try:
            raw = hooks_path.read_text(encoding="utf-8")
            doc = json.loads(raw) if raw.strip() else {}
            mode = stat.S_IMODE(hooks_path.stat().st_mode)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning("codex_sentence_hooks_unparseable", path=str(hooks_path), error=type(exc).__name__)
            return "failed"
        if not isinstance(doc, dict):
            return "failed"
    else:
        doc = {}
        mode = 0o644

    hooks_block = doc.get("hooks")
    if hooks_block is None:
        hooks_block = {}
    elif not isinstance(hooks_block, dict):
        return "failed"

    post_list = hooks_block.get("PostToolUse")
    if post_list is None:
        post_list = []
    elif not isinstance(post_list, list):
        return "failed"

    matcher_idx: Optional[int] = None
    for idx, entry in enumerate(post_list):
        if _is_our_matcher(entry):
            matcher_idx = idx
            break

    hooks_changed = False
    new_post_list = list(post_list)
    if matcher_idx is None:
        matcher_idx = len(new_post_list)
        new_post_list.append(wanted)
        hooks_changed = True
    elif new_post_list[matcher_idx] != wanted:
        new_post_list[matcher_idx] = wanted
        hooks_changed = True

    if hooks_changed:
        new_hooks_block = dict(hooks_block)
        new_hooks_block["PostToolUse"] = new_post_list
        new_doc = dict(doc)
        new_doc["hooks"] = new_hooks_block
        try:
            atomic_write(hooks_path, json.dumps(new_doc, indent=2, ensure_ascii=False) + "\n", mode=mode)
        except OSError as exc:
            logger.warning("codex_sentence_hooks_write_failed", path=str(hooks_path), error=type(exc).__name__)
            return "failed"

    expected_key = f"{hooks_path.resolve()}:post_tool_use:{matcher_idx}:0"
    if not hooks_changed and _has_trust_entry(toml_path, expected_key):
        return "unchanged"

    if query_trust is None and running_under_test():
        return "installed" if hooks_changed else "unchanged"

    resolver = query_trust or _query_codex_hook_trust
    trust_info = resolver(codex_dir, SCRIPT_NAME)
    trust_written = False
    if trust_info is not None:
        key, current_hash = trust_info
        trust_written = _write_trust_entry(toml_path, key, current_hash)

    return "installed" if (hooks_changed or trust_written) else "unchanged"


def _candidate_codex_homes(codex_dir: Optional[Path], config_path: Optional[Path]) -> list[Path]:
    homes: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        try:
            resolved = str(path.resolve())
        except OSError:
            resolved = str(path)
        if resolved not in seen and path.is_dir() and not path.is_symlink():
            seen.add(resolved)
            homes.append(path)

    primary = codex_dir if codex_dir is not None else default_codex_dir()
    _add(primary)

    if codex_dir is not None or os.environ.get(CODEX_DIR_ENV_VAR):
        return homes

    from src.config import settings
    from src.config.provider_accounts import profile_dir_for
    from src.core.provider_ledger import accounts_store

    cfg = config_path if config_path is not None else Path(settings.auth_config_file).expanduser()
    try:
        accounts = accounts_store.list_accounts(cfg)
    except (OSError, ValueError):
        return homes
    for account in accounts:
        if account.provider == "codex":
            _add(Path(profile_dir_for(account)).expanduser())
    return homes


def install_all(
    state_dir: Path,
    *,
    codex_dir: Optional[Path] = None,
    config_path: Optional[Path] = None,
    python: str = sys.executable,
    query_trust: Optional[TrustQueryFn] = None,
) -> Dict[str, str]:
    results: Dict[str, str] = {}
    for home in _candidate_codex_homes(codex_dir, config_path):
        results[str(home)] = install_codex_home(home, state_dir, python=python, query_trust=query_trust)
    if any(status == "installed" for status in results.values()):
        logger.info("codex_sentence_hook_installed", homes=results)
    return results
