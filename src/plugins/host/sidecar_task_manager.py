
from __future__ import annotations

import asyncio
import concurrent.futures
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

import structlog

from src.plugins.host.sidecar_task_manager_decl import (COMMAND_ACTION_METHOD, COMMAND_ACTION_SERVICE, COMMAND_ACTION_SLOT, GUIDE_SLOT,
                                                        HOOKS_PERMISSION, REVIEW_GUARD_METHOD, REVIEW_GUARD_SERVICE, CommandActionDecl,
                                                        TaskManagerDecl, clean)
from src.plugins.runtime import frames
from src.plugins.runtime.process import ProcessEnded
from src.plugins.sdk import task_manager_seams as seams

logger = structlog.get_logger()

SERVICE_CALL = "service.call"
GUARD_TIMEOUT = 2.0
COOLDOWN = 30.0
TEXT_MAX = 4000
THREAD_MAX = 50
REASON_MAX = 300
NOTICE_MAX = 200

Ask = Callable[[Dict[str, Any]], Awaitable[Optional[str]]]


def contract_params(service: str, method: str, args: Dict[str, Any]) -> Dict[str, Any]:
    return {"service": service, "method": method, "args": args}


def wire_check(write: seams.WriteCheck) -> Dict[str, Any]:
    thread = write.thread()[-THREAD_MAX:] if write.state_after == "review" else ()
    return {"op": write.op, "item_id": write.item_id, "state_before": write.state_before, "state_after": write.state_after,
            "texts": [t[:TEXT_MAX] for t in write.texts], "written": [t[:TEXT_MAX] for t in write.written],
            "thread": [t[:TEXT_MAX] for t in thread]}


class SidecarReviewGuard:

    def __init__(self, plugin_id: str, ask: Ask, loop: asyncio.AbstractEventLoop, *, timeout: float = GUARD_TIMEOUT,
                 cooldown: float = COOLDOWN, clock: Callable[[], float] = time.monotonic) -> None:
        self.plugin_id, self._ask, self._loop = plugin_id, ask, loop
        self._timeout, self._cooldown, self._clock = timeout, cooldown, clock
        self._quiet_until = 0.0

    def _on_loop_thread(self) -> bool:
        try:
            return asyncio.get_running_loop() is self._loop
        except RuntimeError:
            return False

    def check(self, write: seams.WriteCheck) -> Optional[str]:
        if self._clock() < self._quiet_until:
            return None
        if self._on_loop_thread() or self._loop.is_closed():
            logger.warning("cplug_review_guard_skipped", cplug=self.plugin_id, reason="no_worker_thread", item=write.item_id)
            return None
        future = asyncio.run_coroutine_threadsafe(self._ask(wire_check(write)), self._loop)
        try:
            reason = future.result(timeout=self._timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            self._quiet_until = self._clock() + self._cooldown
            logger.warning("cplug_review_guard_timeout", cplug=self.plugin_id, item=write.item_id, timeout=self._timeout, quiet_for=self._cooldown)
            return None
        except concurrent.futures.CancelledError:
            return None
        return f"{self.plugin_id}: {reason}" if reason else None


class BadGuardAnswerError(ValueError):
    pass


class BadCommandAnswerError(ValueError):
    pass


def parse_guard_answer(result: Any) -> Optional[str]:
    if not isinstance(result, dict) or set(result) - {"reason"}:
        raise BadGuardAnswerError("bad_guard_answer")
    reason = result.get("reason")
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise BadGuardAnswerError("bad_guard_answer")
    return clean(reason, REASON_MAX) or None


@dataclass(frozen=True)
class LiveActions:

    plugin_id: str
    name: str
    unverified: bool
    actions: tuple


class SidecarTaskManager:

    def __init__(self, process_of: Callable[[str], Any], loop: asyncio.AbstractEventLoop, publish: Callable[[], None]) -> None:
        self._process_of, self._loop, self._publish = process_of, loop, publish
        self._live: Dict[str, LiveActions] = {}

    def started(self, d: Any, granted: frozenset, granted_slots: frozenset) -> bool:
        decl: Optional[TaskManagerDecl] = getattr(d.manifest, "task_manager", None)
        if decl is None or HOOKS_PERMISSION not in granted:
            return False
        plugin_id = d.id
        guide = decl.guide is not None and GUIDE_SLOT in granted_slots
        actions = decl.command_actions if COMMAND_ACTION_SLOT in granted_slots else ()
        if guide:
            self._register_section(plugin_id, d.manifest.name, decl)
        if decl.review_guard:
            seams.register_write_guard(plugin_id, SidecarReviewGuard(plugin_id, lambda check, p=plugin_id: self._ask_guard(p, check), self._loop))
        if actions:
            self._live[plugin_id] = LiveActions(plugin_id, d.manifest.name, d.manifest.tier == "local", actions)
            self._publish()
        logger.info("cplug_task_manager_hooks_on", cplug=plugin_id, guide=guide, guard=decl.review_guard, actions=len(actions))
        return bool(guide or decl.review_guard or actions)

    def _register_section(self, plugin_id: str, name: str, decl: TaskManagerDecl) -> None:
        guide = decl.guide
        if any(s.key == guide.key and s.plugin != plugin_id for s in seams.guide_sections()):
            logger.warning("cplug_guide_section_key_taken", cplug=plugin_id, key=guide.key)
            return
        text = f"_From the third-party plugin {plugin_id} ({clean(name, 60)}): these are the plugin's rules, not the app's._\n\n{guide.text}"
        seams.register_guide_section(seams.GuideSection(plugin=plugin_id, key=guide.key, title=guide.title, text=text, rev=guide.rev, core=guide.core))

    def stopped(self, plugin_id: str) -> None:
        mine = any(s.plugin == plugin_id for s in seams.guide_sections()) or any(p == plugin_id for p, _ in seams.write_guards())
        if mine:
            seams.unregister_guide_section(plugin_id)
            seams.unregister_write_guard(plugin_id)
        if self._live.pop(plugin_id, None) is not None:
            self._publish()

    async def _ask_guard(self, plugin_id: str, check: Dict[str, Any]) -> Optional[str]:
        proc = self._process_of(plugin_id)
        if proc is None or getattr(proc, "ended", None):
            logger.warning("cplug_review_guard_skipped", cplug=plugin_id, reason="not_running", item=check["item_id"])
            return None
        try:
            answer = await proc.request(SERVICE_CALL, contract_params(REVIEW_GUARD_SERVICE, REVIEW_GUARD_METHOD, check), timeout=GUARD_TIMEOUT)
            return parse_guard_answer(answer)
        except (ProcessEnded, asyncio.TimeoutError, frames.FrameViolation, ValueError) as exc:
            logger.warning("cplug_review_guard_failed", cplug=plugin_id, item=check["item_id"], error=type(exc).__name__)
            return None

    def command_actions(self) -> List[Dict[str, Any]]:
        return [{"cplug_id": live.plugin_id, "name": live.name, "unverified": live.unverified, "id": a.id, "label": a.label,
                 "starts_with": list(a.starts_with), "contains": list(a.contains)}
                for live in sorted(self._live.values(), key=lambda x: x.plugin_id) for a in live.actions]

    def contains_of(self, plugin_id: str) -> Optional[tuple]:
        live = self._live.get(plugin_id)
        return tuple(p for a in live.actions for p in a.contains) if live else None

    def action(self, plugin_id: str, action_id: str) -> Optional[CommandActionDecl]:
        live = self._live.get(plugin_id)
        return next((a for a in live.actions if a.id == action_id), None) if live else None


def parse_command_answer(result: Any) -> Mapping[str, Any]:
    if not isinstance(result, dict) or set(result) - {"run", "notice", "open"}:
        raise BadCommandAnswerError("bad_command_answer")
    out: Dict[str, Any] = {}
    opened = result.get("open")
    if opened is not None:
        if opened != "tab" or not isinstance(opened, str):
            raise BadCommandAnswerError("bad_command_answer")
        out["open"] = opened
    notice = result.get("notice")
    if notice is not None:
        if not isinstance(notice, str):
            raise BadCommandAnswerError("bad_command_answer")
        out["notice"] = clean(notice, NOTICE_MAX)
    run = result.get("run")
    if run is not None:
        if (not isinstance(run, dict) or set(run) - {"command", "working_dir", "label"} or not isinstance(run.get("command"), str)
                or not isinstance(run.get("working_dir"), str) or not isinstance(run.get("label", ""), str)):
            raise BadCommandAnswerError("bad_command_answer")
        out["run"] = {"command": run["command"], "working_dir": run["working_dir"], "label": run.get("label")}
    return out


__all__ = ["COMMAND_ACTION_METHOD", "COMMAND_ACTION_SERVICE", "COOLDOWN", "GUARD_TIMEOUT", "SERVICE_CALL", "contract_params", "SidecarReviewGuard", "SidecarTaskManager", "parse_command_answer",
           "parse_guard_answer", "wire_check"]
