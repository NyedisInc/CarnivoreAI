
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.core.attention.evidence import FAMILY_CLAUDE, Evidence, EvidenceIdentity
from src.core.attention.ledger import AttentionLedger
from src.core.attention.registry_record import parse_registry_record
from src.core.attention.transcript_facts import read_transcript_facts
from src.core.attention.watcher import AttentionWatcher, WatchTarget
from src.core.session_status import LIVENESS_LIVE

START = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
KEY = "cloude_light@1788294271"
SESSION_UUID = "0b7c4a52-5d0e-4a8b-9d53-6f0f3c2e9a11"
CWD = "/Users/alex/cloude-projects/ses_light"


def stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (at.microsecond // 1000)


def record(kind: str, at: datetime, **extra: Any) -> Dict[str, Any]:
    base = {"parentUuid": "5e1c0a9e-6c7b-4d0f-8a39-0f3a5d8e2b41", "isSidechain": False, "type": kind, "timestamp": stamp(at),
            "uuid": "a4f9e3d2-1b0c-4e5f-9a8b-7c6d5e4f3a2b", "userType": "external", "entrypoint": "cli", "cwd": CWD,
            "sessionId": SESSION_UUID, "version": "2.1.266", "gitBranch": "master"}
    base.update(extra)
    return base


def prompt(at: datetime) -> Dict[str, Any]:
    return record("user", at, promptId="7a6b5c4d-3e2f-4a1b-8c9d-0e1f2a3b4c5d", message={"role": "user", "content": "go"})


def answer(at: datetime) -> Dict[str, Any]:
    return record("assistant", at, message={"role": "assistant", "content": [{"type": "text", "text": "ok"}]})


def turn_end(at: datetime) -> Dict[str, Any]:
    return record("system", at, subtype="turn_duration", durationMs=4200, isMeta=False)


def held_by_rig_clock(rig: "Rig") -> Any:
    from src.core.attention.light_hold import LightHold

    return LightHold(clock=lambda: (rig.now - START).total_seconds())


@dataclass
class Rig:

    tmp: Path
    hold: Optional[Callable[["Rig"], Any]] = None
    status: str = "busy"
    status_since: datetime = START
    records: List[Dict[str, Any]] = field(default_factory=list)
    identity: Optional[EvidenceIdentity] = None
    observations: List[Any] = field(default_factory=list)
    toasts: List[str] = field(default_factory=list)
    unread: int = 0
    now: datetime = START

    def __post_init__(self) -> None:
        self.target = WatchTarget(session_id="ses_light", key=KEY)
        self.path = self.tmp / "t.jsonl"
        self.watcher = AttentionWatcher(
            list_targets=lambda: [self.target], read_evidence=self._read,
            raise_toast=lambda _t, kind, _tr: self.toasts.append(kind),
            set_unread=lambda *_a: setattr(self, "unread", self.unread + 1), on_busy_edge=lambda *_a: None,
            on_observation=lambda _t, obs: self.observations.append(obs), ledger=AttentionLedger(),
            now=lambda: self.now, tick_seconds=0.0, registry_directory="/nonexistent-for-this-test", **self._hooks())

    def _hooks(self) -> Dict[str, Any]:
        return {"light_hold": self.hold(self)} if self.hold else {}

    def _read(self, _target: WatchTarget, now: datetime) -> Evidence:
        self.path.write_text("".join(json.dumps(r) + "\n" for r in self.records), encoding="utf-8")
        payload = {"sessionId": SESSION_UUID, "cwd": CWD, "pid": 51292, "startedAt": 1789095742551, "version": "2.1.266",
                   "kind": "interactive", "entrypoint": "cli", "tmux": "cloude_light:@205.%205", "status": self.status,
                   "updatedAt": int(self.status_since.timestamp() * 1000), "statusUpdatedAt": int(self.status_since.timestamp() * 1000)}
        return Evidence(tmux_liveness=LIVENESS_LIVE, agent_family=FAMILY_CLAUDE, identity=self.identity,
                        registry=parse_registry_record(payload, path_pid=None),
                        transcript=read_transcript_facts(str(self.path), now=now), pane=None, now=now)

    def tick(self, advance: float = 1.0) -> Any:
        self.now = self.now + timedelta(seconds=advance)
        asyncio.run(self.watcher.tick_once())
        return self.observations[-1]
