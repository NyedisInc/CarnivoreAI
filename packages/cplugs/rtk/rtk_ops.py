
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

RTK_REPO_URL = "https://github.com/rtk-ai/rtk"
ALL_HARNESSES: Tuple[str, ...] = ("claude", "codex", "antigravity", "gemini")

_BREW_CANDIDATES = ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")
_RTK_SYSTEM_CANDIDATES = ("/opt/homebrew/bin/rtk", "/usr/local/bin/rtk")
_CODEX_RTK_HOOK: Dict[str, Any] = {
    "matcher": "Bash",
    "hooks": [
        {
            "type": "command",
            "command": "rtk hook codex",
        }
    ],
}

_GAIN_FIELD_RE = {
    "total_commands": re.compile(r"^\s*Total commands:\s+(.+?)\s*$", re.M),
    "input_tokens": re.compile(r"^\s*Input tokens:\s+(.+?)\s*$", re.M),
    "output_tokens": re.compile(r"^\s*Output tokens:\s+(.+?)\s*$", re.M),
    "tokens_saved": re.compile(r"^\s*Tokens saved:\s+(.+?)\s*$", re.M),
}
_GAIN_ROW_RE = re.compile(r"^\s*(\d+)\.\s+(.+?)\s{2,}(\d+)\s+([0-9.]+[KMG]?)\s+([0-9.]+%)")


@dataclass(frozen=True)
class CmdResult:

    ok: bool
    returncode: int
    stdout: str
    stderr: str
    argv: Tuple[str, ...]


Runner = Callable[[Sequence[str], int], CmdResult]


def default_runner(argv: Sequence[str], timeout: int = 30) -> CmdResult:
    args = tuple(str(a) for a in argv)
    try:
        done = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return CmdResult(ok=False, returncode=127, stdout="", stderr=f"not found: {args[0]}", argv=args)
    except subprocess.TimeoutExpired:
        return CmdResult(ok=False, returncode=124, stdout="", stderr=f"timed out after {timeout}s", argv=args)
    except (OSError, PermissionError) as exc:
        return CmdResult(ok=False, returncode=126, stdout="", stderr=str(exc), argv=args)
    return CmdResult(
        ok=done.returncode == 0,
        returncode=done.returncode,
        stdout=(done.stdout or "").strip(),
        stderr=(done.stderr or "").strip(),
        argv=args,
    )


def _home_dir(home: Optional[Path]) -> Path:
    if home is not None:
        return Path(home)
    try:
        return Path.home()
    except (OSError, RuntimeError):
        return Path("/tmp")


def _safe_is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_is_symlink(path: Path) -> bool:
    try:
        return path.is_symlink()
    except OSError:
        return False


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        if not path.is_file():
            return None
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _iter_account_dirs(home: Path) -> List[Path]:
    root = home / ".carnivore" / "accounts"
    if not _safe_is_dir(root):
        return []
    try:
        return sorted(p for p in root.iterdir() if _safe_is_dir(p))
    except OSError:
        return []


def find_rtk(home: Optional[Path] = None) -> Optional[str]:
    h = _home_dir(home)
    candidates: List[str] = []
    if home is None:
        which = shutil.which("rtk")
        if which:
            candidates.append(which)
        candidates.extend(_RTK_SYSTEM_CANDIDATES)
    candidates.extend([str(h / ".cargo" / "bin" / "rtk"), str(h / ".local" / "bin" / "rtk")])
    for cand in candidates:
        if _safe_is_file(Path(cand)):
            return cand
    return None


def find_installer(home: Optional[Path] = None) -> Tuple[Optional[str], Optional[str]]:
    h = _home_dir(home)
    if home is None:
        brew = shutil.which("brew")
        if brew and _safe_is_file(Path(brew)):
            return "brew", brew
        for cand in _BREW_CANDIDATES:
            if _safe_is_file(Path(cand)):
                return "brew", cand
        cargo = shutil.which("cargo")
        if cargo and _safe_is_file(Path(cargo)):
            return "cargo", cargo
    local_cargo = h / ".cargo" / "bin" / "cargo"
    if _safe_is_file(local_cargo):
        return "cargo", str(local_cargo)
    return None, None


def read_version(rtk_bin: Optional[str], run_cmd: Runner = default_runner) -> Optional[str]:
    if not rtk_bin:
        return None
    res = run_cmd([rtk_bin, "--version"], 8)
    if not res.ok or not res.stdout:
        return None
    parts = res.stdout.splitlines()[0].strip().split()
    return parts[-1] if parts else res.stdout.strip()


def parse_gain_output(text: str) -> Dict[str, Any]:
    summary: Dict[str, Any] = {}
    for key, pattern in _GAIN_FIELD_RE.items():
        match = pattern.search(text or "")
        if match:
            summary[key] = match.group(1).strip()
    top: List[Dict[str, str]] = []
    for line in (text or "").splitlines():
        m = _GAIN_ROW_RE.match(line)
        if m:
            top.append({
                "rank": m.group(1),
                "command": m.group(2).strip(),
                "count": m.group(3),
                "saved": m.group(4),
                "pct": m.group(5),
            })
            if len(top) >= 5:
                break
    return {"summary": summary, "top_commands": top}


def read_gain(rtk_bin: Optional[str], run_cmd: Runner = default_runner) -> Dict[str, Any]:
    if not rtk_bin:
        return {"available": False, "summary": {}, "top_commands": []}
    res = run_cmd([rtk_bin, "gain"], 10)
    if not res.ok:
        return {"available": False, "summary": {}, "top_commands": []}
    parsed = parse_gain_output(res.stdout)
    return {"available": bool(parsed["summary"]), **parsed}


def _has_hook_command(doc: Optional[Dict[str, Any]], event: str, needle: str) -> bool:
    if not isinstance(doc, dict):
        return False
    hooks = doc.get("hooks")
    if not isinstance(hooks, dict):
        return False
    groups = hooks.get(event)
    if not isinstance(groups, list):
        return False
    for group in groups:
        if not isinstance(group, dict):
            continue
        inner = group.get("hooks")
        if not isinstance(inner, list):
            continue
        for entry in inner:
            if isinstance(entry, dict) and needle in str(entry.get("command") or ""):
                return True
    return False


def _claude_account_dirs(home: Path) -> List[Path]:
    out: List[Path] = []
    for d in _iter_account_dirs(home):
        if _safe_is_file(d / "settings.json") or _safe_is_symlink(d / "settings.json") or _safe_is_file(d / "CLAUDE.md") or _safe_is_symlink(d / "CLAUDE.md"):
            out.append(d)
    return out


def _codex_standalone_hook_files(home: Path) -> List[Path]:
    out: List[Path] = []
    for d in _iter_account_dirs(home):
        hp = d / "hooks.json"
        if _safe_is_file(hp) and not _safe_is_symlink(hp):
            out.append(hp)
    return out


def inspect_harnesses(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    h = _home_dir(home)

    claude_settings = h / ".claude" / "settings.json"
    claude_rtk_md = h / ".claude" / "RTK.md"
    claude_hook = _has_hook_command(_read_json(claude_settings), "PreToolUse", "rtk hook claude")
    claude_accounts = _claude_account_dirs(h)
    claude_accts_missing_md = [d.name for d in claude_accounts if not (_safe_is_file(d / "RTK.md") or _safe_is_symlink(d / "RTK.md"))]
    claude_connected = claude_hook and _safe_is_file(claude_rtk_md) and not claude_accts_missing_md
    claude_detail = f"PreToolUse hook {'active' if claude_hook else 'missing'}"
    if claude_accounts:
        synced = len(claude_accounts) - len(claude_accts_missing_md)
        claude_detail += f" · {synced}/{len(claude_accounts)} Carnivore accounts synced"

    codex_hooks = h / ".codex" / "hooks.json"
    codex_rtk_md = h / ".codex" / "RTK.md"
    codex_global_hook = _has_hook_command(_read_json(codex_hooks), "PreToolUse", "rtk hook codex")
    codex_acct_files = _codex_standalone_hook_files(h)
    codex_accts_wired = sum(1 for p in codex_acct_files if _has_hook_command(_read_json(p), "PreToolUse", "rtk hook codex"))
    codex_connected = codex_global_hook and _safe_is_file(codex_rtk_md) and codex_accts_wired == len(codex_acct_files)
    codex_detail = f"PreToolUse hook {'active' if codex_global_hook else 'missing'}"
    if codex_acct_files:
        codex_detail += f" · {codex_accts_wired}/{len(codex_acct_files)} Carnivore accounts wired"

    agy_plugin_hooks = h / ".gemini" / "config" / "plugins" / "rtk" / "hooks.json"
    agy_doc = _read_json(agy_plugin_hooks)
    agy_connected = False
    if isinstance(agy_doc, dict):
        rtk_block = agy_doc.get("rtk-rewrite")
        if isinstance(rtk_block, dict) and rtk_block.get("enabled", True):
            agy_connected = any(
                isinstance(entry, dict) and "rtk hook antigravity" in str(entry.get("command") or "")
                for group in (rtk_block.get("PreToolUse") or [])
                if isinstance(group, dict)
                for entry in (group.get("hooks") or [])
            )
    agy_detail = "Native plugin installed (~/.gemini/config/plugins/rtk)" if agy_connected else "Plugin not installed"

    gemini_settings = h / ".gemini" / "settings.json"
    gemini_hook_script = h / ".gemini" / "hooks" / "rtk-hook-gemini.sh"
    gemini_wired = _has_hook_command(_read_json(gemini_settings), "BeforeTool", "rtk-hook-gemini.sh")
    gemini_connected = gemini_wired and _safe_is_file(gemini_hook_script)
    gemini_detail = "BeforeTool hook active (~/.gemini/settings.json)" if gemini_connected else "BeforeTool hook not installed"

    return [
        {
            "id": "claude",
            "name": "Claude Code",
            "connected": claude_connected,
            "partial": claude_hook and not claude_connected,
            "detail": claude_detail,
            "config_path": str(claude_settings),
            "accounts": len(claude_accounts),
        },
        {
            "id": "codex",
            "name": "Codex / ChatGPT",
            "connected": codex_connected,
            "partial": (codex_global_hook or codex_accts_wired > 0) and not codex_connected,
            "detail": codex_detail,
            "config_path": str(codex_hooks),
            "accounts": len(codex_acct_files),
        },
        {
            "id": "antigravity",
            "name": "Google Antigravity",
            "connected": agy_connected,
            "partial": False,
            "detail": agy_detail,
            "config_path": str(agy_plugin_hooks),
            "accounts": 0,
        },
        {
            "id": "gemini",
            "name": "Gemini CLI",
            "connected": gemini_connected,
            "partial": gemini_wired and not gemini_connected,
            "detail": gemini_detail,
            "config_path": str(gemini_settings),
            "accounts": 0,
        },
    ]


def collect_status(home: Optional[Path] = None, run_cmd: Runner = default_runner) -> Dict[str, Any]:
    rtk_bin = find_rtk(home)
    version = read_version(rtk_bin, run_cmd=run_cmd)
    installer_kind, installer_path = find_installer(home)
    harnesses = inspect_harnesses(home)
    gain = read_gain(rtk_bin, run_cmd=run_cmd)
    connected_count = sum(1 for item in harnesses if item["connected"])
    return {
        "repo_url": RTK_REPO_URL,
        "installed": bool(rtk_bin),
        "binary_path": rtk_bin or "",
        "version": version or "",
        "installer": {"kind": installer_kind or "", "path": installer_path or ""},
        "harnesses": harnesses,
        "connected_count": connected_count,
        "total_harnesses": len(harnesses),
        "all_connected": bool(rtk_bin) and connected_count == len(harnesses),
        "gain": gain,
    }


def _normalize_harnesses(harnesses: Optional[Iterable[str]]) -> List[str]:
    if not harnesses:
        return list(ALL_HARNESSES)
    seen: List[str] = []
    for raw in harnesses:
        name = str(raw or "").strip().lower()
        if name in ALL_HARNESSES and name not in seen:
            seen.append(name)
    return seen or list(ALL_HARNESSES)


def install_rtk(home: Optional[Path] = None, *, upgrade: bool = False, run_cmd: Runner = default_runner) -> Dict[str, Any]:
    existing = find_rtk(home)
    if existing and not upgrade:
        return {
            "ok": True,
            "action": "already_installed",
            "binary_path": existing,
            "version": read_version(existing, run_cmd=run_cmd) or "",
            "message": f"rtk already installed at {existing}",
        }
    kind, tool = find_installer(home)
    if kind == "brew" and tool:
        subcmd = "upgrade" if existing else "install"
        res = run_cmd([tool, subcmd, "rtk"], 300)
        if not res.ok and subcmd == "upgrade" and "already installed" in (res.stderr + res.stdout).lower():
            res = CmdResult(ok=True, returncode=0, stdout=res.stdout, stderr=res.stderr, argv=res.argv)
        binary = find_rtk(home) or existing
        return {
            "ok": res.ok and bool(binary),
            "action": f"brew_{subcmd}",
            "binary_path": binary or "",
            "version": read_version(binary, run_cmd=run_cmd) or "",
            "message": res.stdout or res.stderr or (f"brew {subcmd} rtk completed" if res.ok else f"brew {subcmd} rtk failed"),
        }
    if kind == "cargo" and tool:
        res = run_cmd([tool, "install", "--git", RTK_REPO_URL, "--locked"], 600)
        binary = find_rtk(home) or existing
        return {
            "ok": res.ok and bool(binary),
            "action": "cargo_install",
            "binary_path": binary or "",
            "version": read_version(binary, run_cmd=run_cmd) or "",
            "message": res.stdout or res.stderr or ("cargo install rtk completed" if res.ok else "cargo install rtk failed"),
        }
    return {
        "ok": False,
        "action": "installer_missing",
        "binary_path": "",
        "version": "",
        "message": "Neither Homebrew (brew) nor Cargo was found. Install Homebrew (https://brew.sh) or Rust/Cargo, then retry.",
    }


def _patch_codex_hooks_file(path: Path, *, remove: bool = False) -> bool:
    doc = _read_json(path)
    if doc is None:
        return False
    hooks = doc.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        return False
    pre = hooks.get("PreToolUse")
    if not isinstance(pre, list):
        pre = []
        hooks["PreToolUse"] = pre
    if remove:
        kept = [
            group for group in pre
            if not (
                isinstance(group, dict)
                and any(isinstance(h, dict) and "rtk hook codex" in str(h.get("command") or "") for h in (group.get("hooks") or []))
            )
        ]
        if len(kept) == len(pre):
            return False
        if kept:
            hooks["PreToolUse"] = kept
        else:
            hooks.pop("PreToolUse", None)
        _write_json(path, doc)
        return True
    if _has_hook_command(doc, "PreToolUse", "rtk hook codex"):
        return False
    pre.append(_CODEX_RTK_HOOK)
    _write_json(path, doc)
    return True


def _sync_claude_account_rtk_md(home: Path, *, remove: bool = False) -> int:
    source = home / ".claude" / "RTK.md"
    changed = 0
    for acct_dir in _claude_account_dirs(home):
        target = acct_dir / "RTK.md"
        if remove:
            if _safe_is_symlink(target):
                try:
                    target.unlink()
                    changed += 1
                except OSError:
                    pass
            continue
        if not _safe_is_file(source):
            continue
        if _safe_is_file(target) and not _safe_is_symlink(target):
            continue
        try:
            if _safe_is_symlink(target):
                target.unlink()
            target.symlink_to(source)
            changed += 1
        except OSError:
            pass
    return changed


def wire_harnesses(
    harnesses: Optional[Iterable[str]] = None,
    *,
    home: Optional[Path] = None,
    run_cmd: Runner = default_runner,
) -> Dict[str, Any]:
    h = _home_dir(home)
    rtk_bin = find_rtk(home)
    if not rtk_bin:
        return {"ok": False, "steps": [], "error": "rtk binary is not installed yet"}
    chosen = _normalize_harnesses(harnesses)
    steps: List[Dict[str, Any]] = []
    all_ok = True
    for target in chosen:
        if target == "claude":
            res = run_cmd([rtk_bin, "init", "-g", "--auto-patch"], 30)
            synced = _sync_claude_account_rtk_md(h, remove=False)
            ok = res.ok
            msg = res.stdout or res.stderr or "Claude Code wired"
            if synced:
                msg = f"{msg} (synced RTK.md to {synced} Carnivore account(s))".strip()
            steps.append({"harness": "claude", "ok": ok, "message": msg})
            all_ok = all_ok and ok
        elif target == "codex":
            res = run_cmd([rtk_bin, "init", "-g", "--codex"], 30)
            patched = sum(1 for p in _codex_standalone_hook_files(h) if _patch_codex_hooks_file(p, remove=False))
            ok = res.ok
            msg = res.stdout or res.stderr or "Codex wired"
            if patched:
                msg = f"{msg} (patched {patched} Carnivore Codex account hook file(s))".strip()
            steps.append({"harness": "codex", "ok": ok, "message": msg})
            all_ok = all_ok and ok
        elif target == "antigravity":
            res = run_cmd([rtk_bin, "init", "-g", "--agent", "antigravity", "--auto-patch"], 30)
            steps.append({"harness": "antigravity", "ok": res.ok, "message": res.stdout or res.stderr or "Antigravity wired"})
            all_ok = all_ok and res.ok
        elif target == "gemini":
            res = run_cmd([rtk_bin, "init", "-g", "--gemini", "--auto-patch"], 30)
            steps.append({"harness": "gemini", "ok": res.ok, "message": res.stdout or res.stderr or "Gemini CLI wired"})
            all_ok = all_ok and res.ok
    return {"ok": all_ok, "steps": steps}


def unwire_harnesses(
    harnesses: Optional[Iterable[str]] = None,
    *,
    home: Optional[Path] = None,
    run_cmd: Runner = default_runner,
) -> Dict[str, Any]:
    h = _home_dir(home)
    rtk_bin = find_rtk(home)
    if not rtk_bin:
        return {"ok": False, "steps": [], "error": "rtk binary is not installed"}
    chosen = _normalize_harnesses(harnesses)
    steps: List[Dict[str, Any]] = []
    all_ok = True
    for target in chosen:
        if target == "claude":
            res = run_cmd([rtk_bin, "init", "-g", "--uninstall"], 30)
            removed = _sync_claude_account_rtk_md(h, remove=True)
            msg = res.stdout or res.stderr or "Claude Code disconnected"
            if removed:
                msg = f"{msg} (removed {removed} Carnivore account symlink(s))".strip()
            steps.append({"harness": "claude", "ok": res.ok, "message": msg})
            all_ok = all_ok and res.ok
        elif target == "codex":
            res = run_cmd([rtk_bin, "init", "-g", "--codex", "--uninstall"], 30)
            stripped = sum(1 for p in _codex_standalone_hook_files(h) if _patch_codex_hooks_file(p, remove=True))
            msg = res.stdout or res.stderr or "Codex disconnected"
            if stripped:
                msg = f"{msg} (cleaned {stripped} Carnivore Codex account hook file(s))".strip()
            steps.append({"harness": "codex", "ok": res.ok, "message": msg})
            all_ok = all_ok and res.ok
        elif target == "antigravity":
            res = run_cmd([rtk_bin, "init", "-g", "--agent", "antigravity", "--uninstall"], 30)
            steps.append({"harness": "antigravity", "ok": res.ok, "message": res.stdout or res.stderr or "Antigravity disconnected"})
            all_ok = all_ok and res.ok
        elif target == "gemini":
            res = run_cmd([rtk_bin, "init", "-g", "--gemini", "--uninstall"], 30)
            steps.append({"harness": "gemini", "ok": res.ok, "message": res.stdout or res.stderr or "Gemini CLI disconnected"})
            all_ok = all_ok and res.ok
    return {"ok": all_ok, "steps": steps}


def one_click_setup(
    harnesses: Optional[Iterable[str]] = None,
    *,
    upgrade: bool = False,
    home: Optional[Path] = None,
    run_cmd: Runner = default_runner,
) -> Dict[str, Any]:
    install_res = install_rtk(home=home, upgrade=upgrade, run_cmd=run_cmd)
    if not install_res["ok"]:
        return {
            "ok": False,
            "install": install_res,
            "wire": {"ok": False, "steps": []},
            "status": collect_status(home=home, run_cmd=run_cmd),
        }
    wire_res = wire_harnesses(harnesses=harnesses, home=home, run_cmd=run_cmd)
    return {
        "ok": bool(install_res["ok"] and wire_res["ok"]),
        "install": install_res,
        "wire": wire_res,
        "status": collect_status(home=home, run_cmd=run_cmd),
    }
