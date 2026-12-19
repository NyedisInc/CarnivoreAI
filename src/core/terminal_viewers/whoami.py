
from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional

from src.core.computers.this_label import this_label
from src.core.owner_identity.names import OwnerNames, owner_names
from src.core.terminal_viewers.device import generic_label
from src.core.terminal_viewers.tracker import TRACKER, SessionViewers, Viewer

LINKED_PHONE_LABEL = "linked phone"


def device_label(viewer: Viewer, device_names: Mapping[str, str]) -> str:
    if viewer.peer_label:
        return viewer.peer_label
    if viewer.phone_link:
        return LINKED_PHONE_LABEL
    if viewer.device_id and device_names.get(viewer.device_id):
        return device_names[viewer.device_id]
    return generic_label(viewer.info)


def describe_viewer(viewer: Viewer, device_names: Mapping[str, str]) -> Dict[str, Any]:
    named = bool(viewer.peer_label) or viewer.phone_link or bool(viewer.device_id and device_names.get(viewer.device_id))
    return {
        "device": device_label(viewer, device_names), "client": viewer.info.client, "form": viewer.info.form, "os": viewer.info.os,
        "can_type": viewer.can_type, "named": named, "device_id": viewer.device_id,
    }


def watching(snapshot: SessionViewers, device_names: Mapping[str, str]) -> Dict[str, Any]:
    last: Optional[Dict[str, Any]] = None
    typist: Optional[Viewer] = None
    if snapshot.last_input is not None:
        typist, seconds, still_open = snapshot.last_input
        last = {**describe_viewer(typist, device_names), "seconds_ago": int(seconds), "still_open": still_open}
    others: List[Dict[str, Any]] = []
    for viewer in snapshot.open:
        if viewer == typist:
            continue
        described = describe_viewer(viewer, device_names)
        if described not in others:
            others.append(described)
    return {"last_input": last, "other_viewers": others, "viewer_count": len(snapshot.open)}


def build(names: OwnerNames, computer_name: str, snapshot: Optional[SessionViewers], device_names: Mapping[str, str]) -> Dict[str, Any]:
    answer: Dict[str, Any] = {"owner": {"name": names.name or None, "aliases": list(names.aliases)}, "computer": {"name": computer_name}}
    if snapshot is not None:
        answer["watching"] = watching(snapshot, device_names)
    return answer


def stored_device_names(read_preferences: Callable[[], Mapping[str, Any]]) -> Dict[str, str]:
    values = read_preferences().get("values")
    names = values.get("device_names") if isinstance(values, Mapping) else None
    return {k: v for k, v in names.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(names, Mapping) else {}


def answer_for(read_preferences: Callable[[], Mapping[str, Any]], session_id: Optional[str]) -> Dict[str, Any]:
    snapshot = TRACKER.snapshot(session_id) if session_id else None
    return build(owner_names(), this_label(), snapshot, stored_device_names(read_preferences))
