
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable, Dict, List, Mapping, Optional, Tuple

import structlog

from src.core.mcp.protocol import METHOD_NOT_FOUND, _error
from src.core.shared_helpers.launch_file import find_program, search_path

logger = structlog.get_logger()

PROTOCOL_VERSION = "2025-11-25"
MAX_LINE_BYTES = 32 * 1024 * 1024
START_TIMEOUT_S = 60.0
STOP_GRACE_S = 3.0
STUCK_S = 300.0
TICK_S = 15.0

CAPABILITIES = ("tools", "prompts", "resources", "completions")
LISTS = {"tools": ("tools/list",), "prompts": ("prompts/list",), "resources": ("resources/list", "resources/templates/list")}

ENV_NAMES = ("HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "HTTP_PROXY", "HTTPS_PROXY",
             "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS")

HELPER_ERROR = -32000
NOT_SUPPORTED = "not supported: this helper is shared by many agents"


class HelperError(RuntimeError):
    pass


@dataclass
class Call:

    owner: str
    caller_id: Any
    progress_token: Any = None
    inbox: "asyncio.Queue[Optional[dict]]" = field(default_factory=asyncio.Queue)


def child_env(entry: Mapping[str, Any]) -> Dict[str, str]:
    env = {name: os.environ[name] for name in ENV_NAMES if name in os.environ}
    return {**env, "PATH": search_path(), **(entry.get("env") or {})}


class HelperProcess:

    def __init__(self, name: str, entry: Mapping[str, Any], made_from: Tuple[Any, ...],
                 on_free: Callable[["HelperProcess"], None], on_stuck: Callable[["HelperProcess"], None],
                 on_exit: Callable[["HelperProcess"], None]) -> None:
        self.name = name
        self.made_from = made_from
        self.calls: Dict[int, Call] = {}
        self.info: Dict[str, Any] = {}
        self.lists: Dict[str, dict] = {}
        self.stopping = False
        self.closed = False
        self._entry = entry
        self._on_free = on_free
        self._on_stuck = on_stuck
        self._on_exit = on_exit
        self._next = 0
        self._heard = 0.0
        self._cut = False
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader: Optional["asyncio.Task[None]"] = None

    async def start(self) -> None:
        program = find_program(self._entry["command"])
        if program is None:
            raise HelperError(f"the shared {self.name} helper's program was not found")
        try:
            self._proc = await asyncio.create_subprocess_exec(
                program, *(self._entry.get("args") or []), env=child_env(self._entry), cwd=os.path.expanduser("~"),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                limit=MAX_LINE_BYTES)
        except OSError as exc:
            raise HelperError(f"the shared {self.name} helper could not be started ({type(exc).__name__})") from exc
        self._reader = asyncio.create_task(self._read(self._proc), name=f"shared-helper-{self.name}")
        try:
            async with asyncio.timeout(START_TIMEOUT_S):
                self.info = await self._ask("initialize", {
                    "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                    "clientInfo": {"name": "carnivore-shared-helper", "version": "1"}})
                self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
                for ability, methods in LISTS.items():
                    if ability in (self.info.get("capabilities") or {}):
                        for method in methods:
                            await self._remember_list(method)
        except (HelperError, TimeoutError) as exc:
            await self.stop()
            raise HelperError(f"the shared {self.name} helper did not start") from exc
        except asyncio.CancelledError:
            self.stopping = True
            if self._proc.returncode is None:
                self._proc.kill()
            raise
        if self.closed:
            raise HelperError(f"the shared {self.name} helper stopped while starting")

    async def _remember_list(self, method: str) -> None:
        try:
            result = await self._ask(method, {})
        except HelperError:
            if self.closed:
                raise
            return
        if not result.get("nextCursor"):
            self.lists[method] = result

    async def _ask(self, method: str, params: dict) -> dict:
        async for message in self.call("", {"jsonrpc": "2.0", "id": 0, "method": method, "params": params}):
            if message is not None and "id" in message:
                if isinstance(message.get("result"), dict):
                    return message["result"]
                break
        raise HelperError(f"the shared {self.name} helper refused {method}")

    def initialize_result(self) -> dict:
        able = self.info.get("capabilities") or {}
        return {**self.info, "capabilities": {name: {} for name in CAPABILITIES if name in able}}

    async def call(self, owner: str, message: Mapping[str, Any]) -> AsyncGenerator[Optional[dict], None]:
        if self.closed or self._proc is None or self._proc.stdin is None:
            raise HelperError(f"the shared {self.name} helper is not running")
        self._next += 1
        number = self._next
        params = message.get("params")
        meta = params.get("_meta") if isinstance(params, dict) else None
        call = Call(owner, message.get("id"))
        if isinstance(meta, dict) and "progressToken" in meta:
            call.progress_token = meta["progressToken"]
            params = {**params, "_meta": {**meta, "progressToken": number}}
        forwarded: Dict[str, Any] = {"jsonrpc": "2.0", "id": number, "method": message["method"]}
        if params is not None:
            forwarded["params"] = params
        self.calls[number] = call
        try:
            self._write(forwarded)
            while True:
                try:
                    note = await asyncio.wait_for(call.inbox.get(), TICK_S)
                except TimeoutError:
                    yield None
                    continue
                if note is None:
                    return
                yield note
                if "method" not in note:
                    return
        finally:
            if number in self.calls:
                self._abandon(number, "the caller went away")

    def cancel(self, owner: str, caller_id: Any, reason: Any = None) -> bool:
        for number, call in self.calls.items():
            if call.owner == owner and call.caller_id == caller_id and type(call.caller_id) is type(caller_id):
                self._abandon(number, reason if isinstance(reason, str) else "cancelled by the caller")
                call.inbox.put_nowait(None)
                return True
        return False

    def _abandon(self, number: int, reason: str) -> None:
        del self.calls[number]
        self._write({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": number, "reason": reason}})
        self._next += 1
        self.calls[self._next] = Call("", None)
        self._write({"jsonrpc": "2.0", "id": self._next, "method": "ping"})
        asyncio.get_running_loop().call_later(STUCK_S, self._check_stuck, number, self._next)

    def _check_stuck(self, cancelled: int, ping: int) -> None:
        if ping not in self.calls:
            return
        loop = asyncio.get_running_loop()
        older = any(call.owner and number < cancelled for number, call in self.calls.items())
        left = STUCK_S if older else self._heard + STUCK_S - loop.time()
        if left > 0:
            loop.call_later(left, self._check_stuck, cancelled, ping)
            return
        logger.warning("shared_helper_stuck", helper=self.name, open_calls=len(self.calls))
        self._on_stuck(self)

    def abandoned(self) -> bool:
        return bool(self.calls) and not any(call.owner for call in self.calls.values())

    def _write(self, message: dict) -> None:
        stdin = self._proc.stdin if self._proc else None
        if stdin is not None and not stdin.is_closing():
            stdin.write(json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n")

    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while line := await proc.stdout.readline():
                self._heard = asyncio.get_running_loop().time()
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self._route(message)
        except ValueError:
            logger.warning("shared_helper_message_too_large", helper=self.name)
            proc.kill()
        self.closed = True
        open_calls = self.end_calls()
        try:
            await asyncio.wait_for(proc.wait(), STOP_GRACE_S)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        logger.info("shared_helper_ended", helper=self.name, pid=proc.pid, exit_code=proc.returncode,
                    asked_to_stop=self.stopping, open_calls=open_calls)
        self._on_exit(self)

    def end_calls(self) -> int:
        open_calls, self.calls = self.calls, {}
        for call in open_calls.values():
            call.inbox.put_nowait(_error(call.caller_id, HELPER_ERROR, f"the shared {self.name} helper stopped during this call; "
                                         "it was not sent again, so check before you repeat it"))
        self._cut = self._cut or bool(open_calls)
        return len(open_calls)

    def _route(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            number = message.get("id")
            call = self.calls.pop(number, None) if type(number) is int else None
            if call is not None:
                call.inbox.put_nowait({**message, "id": call.caller_id})
                if not self.calls:
                    self._on_free(self)
        elif "id" in message:
            if method == "ping":
                self._write({"jsonrpc": "2.0", "id": message["id"], "result": {}})
                return
            logger.warning("shared_helper_asked_its_caller", helper=self.name, method=str(method)[:64])
            self._write(_error(message["id"], METHOD_NOT_FOUND, NOT_SUPPORTED))
        elif method == "notifications/progress":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            token = params.get("progressToken")
            call = self.calls.get(token) if type(token) is int else None
            if call is not None and call.progress_token is not None:
                call.inbox.put_nowait({**message, "params": {**params, "progressToken": call.progress_token}})
        elif method.endswith("/list_changed"):
            self.lists.clear()

    async def stop(self) -> None:
        self.stopping = True
        proc = self._proc
        if proc is None or self._reader is None:
            return
        steps: List[Callable[[], None]] = [proc.stdin.close, proc.terminate, proc.kill]
        if self.calls or self._cut:
            steps = steps[1:]
        for step in steps:
            if proc.returncode is None:
                try:
                    step()
                except ProcessLookupError:
                    pass
            done, _ = await asyncio.wait({self._reader}, timeout=STOP_GRACE_S)
            if done:
                return
