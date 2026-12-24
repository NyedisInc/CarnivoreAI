
from __future__ import annotations

import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Coroutine

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.core.argent import codex_words  # noqa: E402
from src.core.crosstalk.codex_socket import socket_path  # noqa: E402

STARTUP_RPC_TIMEOUT_SECONDS = 30
SOCKET_READY_TIMEOUT_SECONDS = 15
STARTUP_LOG_TAIL_BYTES = 2048


def _open_server_log(socket_file: Path) -> tuple[int | None, Path]:
    log_path = socket_file.with_suffix(".log")
    flags = os.O_CREAT | os.O_TRUNC | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(str(log_path), flags, 0o600), log_path
    except OSError:
        return None, log_path


def _print_startup_log_tail(log_path: Path, max_bytes: int = STARTUP_LOG_TAIL_BYTES) -> None:
    try:
        with open(log_path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            tail = handle.read().decode("utf-8", errors="replace").strip()
    except OSError:
        return
    if tail:
        print(tail, file=sys.stderr)


async def _bootstrap_thread(path: Path, model: str | None, name: str,
                            policy: dict | None = None) -> str:
    import websockets

    from src.core.crosstalk.delivery.codex_appserver import _request

    async with websockets.unix_connect(str(path), open_timeout=5) as ws:
        await _request(ws, "initialize", {"clientInfo": {"name": "carnivore-codex-launch", "version": "1.0.0"},
                                          "capabilities": {}}, 1, timeout=STARTUP_RPC_TIMEOUT_SECONDS)
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "initialized", "params": {}}))
        params = {"cwd": os.getcwd(), "threadSource": "user"}
        if model:
            params["model"] = model
        if policy:
            params.update(policy)
        started = await _request(ws, "thread/start", params, 2, timeout=STARTUP_RPC_TIMEOUT_SECONDS)
        thread_id = str((started.get("thread") or {}).get("id") or "")
        if str(uuid.UUID(thread_id)) != thread_id:
            raise ValueError("app-server returned an invalid thread id")
        await _request(ws, "thread/name/set", {"threadId": thread_id, "name": name}, 3, timeout=STARTUP_RPC_TIMEOUT_SECONDS)
        return thread_id


async def _prepare_existing_thread(path: Path, command: str, source_id: str,
                                   model: str | None, policy: dict, cwd: str | None = None) -> str:
    import websockets

    from src.core.crosstalk.delivery.codex_appserver import _request

    if str(uuid.UUID(source_id)) != source_id:
        raise ValueError("invalid source thread id")
    async with websockets.unix_connect(str(path), open_timeout=5) as ws:
        await _request(ws, "initialize", {"clientInfo": {"name": "carnivore-codex-launch", "version": "1.0.0"},
                                          "capabilities": {}}, 1, timeout=STARTUP_RPC_TIMEOUT_SECONDS)
        await ws.send(json.dumps({"jsonrpc": "2.0", "method": "initialized", "params": {}}))
        params = {"threadId": source_id, "excludeTurns": True, **policy}
        if model:
            params["model"] = model
        if cwd:
            params["cwd"] = cwd
        result = await _request(ws, "thread/resume" if command == "resume" else "thread/fork", params, 2,
                                timeout=STARTUP_RPC_TIMEOUT_SECONDS)
        target_id = str((result.get("thread") or {}).get("id") or "")
        if str(uuid.UUID(target_id)) != target_id or (command == "resume" and target_id != source_id):
            raise ValueError("app-server returned an invalid thread id")
        return target_id


def _prepared_in_child(what: str, prepare: Callable[[], Coroutine[Any, Any, str]]) -> str | None:
    read_end, write_end = os.pipe()
    child = os.fork()
    if child == 0:
        status = 1
        try:
            os.close(read_end)
            for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                signal.signal(sig, signal.SIG_DFL)
            import asyncio

            import websockets

            try:
                os.write(write_end, asyncio.run(prepare()).encode("utf-8"))
                status = 0
            except (OSError, TimeoutError, websockets.WebSocketException, ValueError, KeyError, RuntimeError) as exc:
                detail = str(exc).strip()[:200]
                msg = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
                print(f"Codex thread {what} failed: {msg}", file=sys.stderr, flush=True)
        except Exception:
            traceback.print_exc()
        finally:
            os._exit(status)
    os.close(write_end)
    with os.fdopen(read_end, "rb") as answer:
        thread_id = answer.read().decode("utf-8")
    _, status = os.waitpid(child, 0)
    return thread_id if status == 0 and thread_id else None


def _requested_cwd(args: list[str]) -> str | None:
    for index, arg in enumerate(args):
        if arg in ("--cd", "-C") and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith("--cd="):
            return arg.split("=", 1)[1]
    return None


def _stop(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=3)


def run(spec: dict) -> int:
    session_id = os.environ.get("CLOUDECODE_SESSION_ID", "")
    path = socket_path(session_id)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    directory = path.parent.stat()
    if directory.st_uid != os.getuid() or directory.st_mode & 0o077:
        return 1
    if path.exists():
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(1)
            try:
                probe.connect(str(path))
            except OSError:
                path.unlink(missing_ok=True)
            else:
                return 1
    url = "unix://" + str(path)
    server = None
    tui = None
    socket_inode = None
    log_fd: int | None = None
    log_path = path.with_suffix(".log")
    stopped = False
    terminal_fd = sys.stdin.fileno()
    foreground_group = os.tcgetpgrp(terminal_fd)
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)

    def interrupt(signum: int, frame: object) -> None:
        nonlocal stopped
        del signum, frame
        stopped = True

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, interrupt)
    try:
        log_fd, log_path = _open_server_log(path)
        try:
            server = subprocess.Popen(
                ["codex", *codex_words.expand_words(spec["server"], os.environ), "app-server", "--listen", url],
                stdin=subprocess.DEVNULL,
                stdout=log_fd if log_fd is not None else subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                process_group=0,
            )
        finally:
            if log_fd is not None:
                os.close(log_fd)
                log_fd = None
        deadline = time.monotonic() + SOCKET_READY_TIMEOUT_SECONDS
        while not path.exists() and server.poll() is None and time.monotonic() < deadline and not stopped:
            time.sleep(0.05)
        if not path.exists() or stopped:
            if not stopped:
                _print_startup_log_tail(log_path)
            return server.poll() or 1
        socket_inode = path.stat().st_ino
        tui_args = codex_words.expand_words(spec["tui"], os.environ)
        if spec.get("bootstrap") is not None:
            thread_id = _prepared_in_child("startup", lambda: _bootstrap_thread(
                path, spec["bootstrap"]["model"], f"Carnivore {session_id}", spec.get("policy")))
            if thread_id is None:
                return 1
            tui_args = ["resume", thread_id, *tui_args]
        elif spec.get("policy") and len(tui_args) >= 2 and tui_args[0] in ("resume", "fork"):
            thread_id = _prepared_in_child("posture", lambda: _prepare_existing_thread(
                path, tui_args[0], tui_args[1], spec.get("model"), spec["policy"],
                _requested_cwd(tui_args[2:]) or (os.getcwd() if tui_args[0] == "fork" else None)))
            if thread_id is None:
                return 1
            tui_args = ["resume", thread_id, *tui_args[2:]]
        tui = subprocess.Popen(["codex", "--remote", url, *tui_args], process_group=0)
        os.tcsetpgrp(terminal_fd, tui.pid)
        watcher = select.poll()
        watcher.register(terminal_fd, select.POLLHUP | select.POLLERR)
        while not stopped and tui.poll() is None and server.poll() is None:
            if watcher.poll(250):
                stopped = True
        return tui.poll() if tui.poll() is not None else 1
    finally:
        if log_fd is not None:
            os.close(log_fd)
        try:
            os.tcsetpgrp(terminal_fd, foreground_group)
        except OSError:
            pass
        _stop(tui)
        _stop(server)
        if socket_inode is not None:
            try:
                if path.stat().st_ino == socket_inode:
                    path.unlink()
            except FileNotFoundError:
                pass
            log_path.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(run(json.loads(sys.argv[1])))
