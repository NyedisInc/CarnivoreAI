
from __future__ import annotations

import os
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

import structlog

from src.core import conversation_writers as cw
from src.core.session_journal_measure import Measurement
from src.core.claude_folder_trust import TRUST_UNKNOWN, folder_trust, load_trust_map
from src.core.session_restore_offer import NEVER_OFFERED
from src.core.agent_families import get_family
from src.core.session_agent_infer import strip_per_run_flags
from src.core.session_restore_rules import (
    WRAPPER_FROM_ROW,
    WRAPPER_INFERRED_DEFAULT,
    WRAPPER_NONE,
    choose_wrapper,
    missing_flags,
    pick_conversation,
)

logger = structlog.get_logger()

SHELL_FAMILY: str = "shell"
KIND_GONE: str = "gone"
KIND_HUSK: str = "husk"

BLOCK_ELSEWHERE: str = "already_running_elsewhere"
BLOCK_UNIDENTIFIED: str = "unidentified_claude_here"
BLOCK_WRITERS_UNMEASURED: str = "writers_unmeasured"
BLOCK_NO_CONVERSATION: str = "no_conversation"
BLOCK_TRANSCRIPT_MISSING: str = "transcript_missing"
BLOCK_OFFLOADED: str = "offloaded"
BLOCK_NAME_IN_USE: str = "name_in_use"
BLOCK_NO_WRAPPER: str = "no_wrapper"
BLOCK_PRESENCE_UNMEASURED: str = "presence_unmeasured"
BLOCK_ROW_MISSING: str = "row_missing"

WRAPPER_FROM_SHELL_FAMILY: str = "shell_family_default"

_WRITER_TO_BLOCK = {
    cw.CONFLICT_LIVE_WRITER: BLOCK_ELSEWHERE,
    cw.CONFLICT_SAME_DIR_UNIDENTIFIED: BLOCK_UNIDENTIFIED,
}


def wrapper_table() -> Tuple[Dict[str, FrozenSet[str]], Optional[str], List[Dict[str, str]]]:
    from src.core.session_agent_infer import _is_claude_family, wrapper_flag_signature
    from src.config import wrapper_reader

    sigs: Dict[str, FrozenSet[str]] = {}
    options: List[Dict[str, str]] = []
    default_id: Optional[str] = None
    for w in wrapper_reader.configured_wrappers():
        wid = getattr(w, "id", None)
        if not wid or not _is_claude_family(w):
            continue
        sigs[wid] = frozenset(wrapper_flag_signature(w))
        options.append({"id": wid, "label": getattr(w, "label", None) or wid})
        if getattr(w, "default", False) and default_id is None:
            default_id = wid
    return sigs, default_id, options


def _is_shell_row(row: Mapping[str, Any]) -> bool:
    return str(row.get("agent_family") or "").strip().lower() == SHELL_FAMILY


def _wrapper_family(wrapper: Any) -> str:
    raw = wrapper.get("family") if isinstance(wrapper, dict) else getattr(wrapper, "family", None)
    name = str(raw).strip().lower() if raw else ""
    return name or "claude"


def _choose_non_claude_wrapper(
    row: Mapping[str, Any],
    all_wrappers: Optional[List[Any]] = None,
) -> Optional[Tuple[Optional[str], str, str, List[Dict[str, str]]]]:
    from src.config import wrapper_reader

    row_family = str(row.get("agent_family") or "").strip().lower()
    row_type = str(row.get("agent_type") or "").strip()
    if row_family == "claude":
        return None
    configured = all_wrappers if all_wrappers is not None else list(wrapper_reader.configured_wrappers())
    by_id = {getattr(w, "id", None): w for w in configured if getattr(w, "id", None)}
    direct = by_id.get(row_type) if row_type else None
    direct_family = _wrapper_family(direct) if direct is not None else ""

    if not row_family:
        if not direct_family or direct_family == "claude":
            return None
        target_family = direct_family
    else:
        target_family = row_family

    if target_family == "custom":
        if direct is not None and direct_family == "custom":
            wid = str(getattr(direct, "id"))
            label = str(getattr(direct, "label", None) or wid)
            return wid, WRAPPER_FROM_ROW, "the recorded custom launch profile", [{"id": wid, "label": label}]
        return None, WRAPPER_NONE, f"configured wrapper {row_type or 'custom'!r} is not installed", []

    matched = [w for w in configured if getattr(w, "id", None) and _wrapper_family(w) == target_family]
    opts = [{"id": str(getattr(w, "id")), "label": str(getattr(w, "label", None) or getattr(w, "id"))} for w in matched]
    if not opts:
        return None, WRAPPER_NONE, f"no configured {target_family} wrapper is installed", []
    ids = {o["id"] for o in opts}
    if row_type in ids:
        return row_type, WRAPPER_FROM_ROW, f"the recorded {target_family} wrapper", opts
    default_w = next((w for w in matched if getattr(w, "default", False)), matched[0])
    chosen = str(getattr(default_w, "id"))
    return chosen, WRAPPER_INFERRED_DEFAULT, f"the default {target_family} wrapper", opts


def _name_held_by_other_instance(row: Mapping[str, Any], m: Measurement) -> bool:
    from src.core.session_recreate_presence import epoch_marks_other_instance

    name, epoch = row.get("tmux_name"), row.get("tmux_created_epoch")
    held = [p for p in m.panes if p.name == name]
    return bool(held) and all(epoch_marks_other_instance(epoch, p.epoch) for p in held)


def _kind_and_block(row: Mapping[str, Any], m: Measurement) -> Tuple[Optional[str], Optional[str], str]:
    from src.core.session_recreate_presence import TMUX_GONE, TMUX_PRESENT, tmux_presence
    from src.core.tmux_backend import SESSION_PREFIX

    if not m.listing_ok:
        return KIND_GONE, BLOCK_PRESENCE_UNMEASURED, "the tmux listing did not run"
    name, epoch = row.get("tmux_name"), row.get("tmux_created_epoch")
    same = [p for p in m.panes if p.name == name and p.epoch == epoch]
    if same:
        if not same[0].dead:
            return None, None, "running"
        return KIND_HUSK, None, "its pane is still on the socket with the process exited"
    presence = tmux_presence(
        name, listing_ok=m.listing_ok, listing_complete=m.listing_complete,
        names=[p.name for p in m.panes], namespace_prefix=SESSION_PREFIX,
    )
    if presence.outcome == TMUX_GONE:
        return KIND_GONE, None, "its tmux session is gone"
    if presence.outcome == TMUX_PRESENT and _name_held_by_other_instance(row, m):
        return KIND_GONE, None, "its tmux session is gone; the name now belongs to another session"
    if presence.outcome == TMUX_PRESENT:
        return KIND_GONE, BLOCK_NAME_IN_USE, f"another session is using the name {name}"
    return KIND_GONE, BLOCK_PRESENCE_UNMEASURED, presence.detail


def evaluate_candidate(
    candidate: Mapping[str, Any],
    row: Optional[Mapping[str, Any]],
    m: Measurement,
    wrappers: Tuple[Dict[str, FrozenSet[str]], Optional[str], List[Dict[str, str]]],
    *,
    trust_map: Optional[Mapping[str, Any]] = None,
    all_wrappers: Optional[List[Any]] = None,
) -> Optional[Dict[str, Any]]:
    from src.core.session_imported_restart import resume_directory

    sigs, default_id, options = wrappers
    base = {
        "session_uuid": candidate.get("session_uuid"),
        "instance": candidate.get("instance"),
        "title": (row or {}).get("title") or candidate.get("title"),
        "tmux_name": (row or {}).get("tmux_name") or candidate.get("tmux_name"),
        "group": candidate.get("group"),
        "last_seen_live": candidate.get("last_seen_live"),
        "last_work_at": (row or {}).get("last_work_at") or candidate.get("last_work_at"),
        "was_working": candidate.get("was_working"),
        "source": candidate.get("source"),
        "lost_reason": candidate.get("reason"),
        "wrapper_options": options,
        "agent_type": (row or {}).get("agent_type") or candidate.get("agent_type"),
        "argv": candidate.get("argv"),
        "conversation_measured": candidate.get("conversation_measured"),
        "conversation_recorded": candidate.get("conversation_recorded"),
        "observed_flags": candidate.get("observed_flags"),
        "plain_terminal_measured": candidate.get("plain_terminal_measured"),
    }
    if row is None:
        return {**base, "kind": KIND_GONE, "selectable": False, "blocked": BLOCK_ROW_MISSING,
                "detail": "the session's record could not be read"}
    kind, block, where = _kind_and_block(row, m)
    if kind is None:
        return None
    recorded = row.get("claude_session_uuid")
    measured = candidate.get("conversation_measured")
    if kind == KIND_HUSK:
        conversation, conv_source, agree = recorded, "recorded", (measured in (None, recorded))
    else:
        conversation, conv_source, agree = pick_conversation(measured, recorded)
    raw_flags = candidate.get("observed_flags")
    observed = strip_per_run_flags(raw_flags) if raw_flags is not None else None
    shell = _is_shell_row(row)
    non_claude = False
    if shell:
        shell_wrapper = get_family(SHELL_FAMILY).default_wrapper_id
        chosen, wsource, wdetail = (
            shell_wrapper, WRAPPER_FROM_SHELL_FAMILY,
            "a plain shell comes back as a fresh shell in its folder",
        )
        options = [*options, {"id": shell_wrapper, "label": SHELL_FAMILY}]
        base["wrapper_options"] = options
    else:
        non_claude_pick = _choose_non_claude_wrapper(row, all_wrappers=all_wrappers)
        if non_claude_pick is not None:
            non_claude = True
            chosen, wsource, wdetail, options = non_claude_pick
            base["wrapper_options"] = options
        else:
            chosen, wsource, wdetail = choose_wrapper(row.get("agent_type"), observed, sigs, default_id)
    folder = candidate.get("folder") or row.get("working_dir")
    out = {
        **base, "kind": kind, "where": where,
        "conversation": conversation, "conversation_source": conv_source,
        "conversation_recorded": recorded, "conversation_measured": measured,
        "conversation_agree": agree,
        "shell": shell, "folder": folder, "observed_flags": sorted(observed) if observed is not None else None,
        "wrapper_default": chosen, "wrapper_source": wsource, "wrapper_detail": wdetail,
        "wrapper_drops": {
            o["id"]: [] if (shell or non_claude) else sorted(missing_flags(observed, sigs.get(o["id"])))
            for o in options
        },
    }
    if block is None and not conversation and not shell:
        block, where = BLOCK_NO_CONVERSATION, "no conversation is recorded for this session"
    if block is None and kind == KIND_GONE and not shell:
        directory = resume_directory(folder, conversation, family=row.get("agent_family"))
        if directory.refuses:
            block, where = (BLOCK_OFFLOADED if directory.offloaded else BLOCK_TRANSCRIPT_MISSING), directory.detail or "the conversation file is missing"
        elif directory.working_dir:
            out["folder"] = folder = directory.working_dir
    if block is None and not shell and not m.writers_ok:
        block, where = BLOCK_WRITERS_UNMEASURED, "running claude processes could not be listed"
    if block is None and not shell:
        conflict = cw.writer_conflict(conversation, os.path.realpath(folder) if folder else None, m.writers)
        if conflict:
            block, where = _WRITER_TO_BLOCK.get(conflict[0], BLOCK_ELSEWHERE), conflict[1]
    if block is None and not chosen:
        block, where = BLOCK_NO_WRAPPER, wdetail
    out.update({"selectable": block is None, "blocked": block, "detail": where,
                "folder_trust": folder_trust(out.get("folder"), trust_map) if trust_map is not None
                else TRUST_UNKNOWN})
    return out


def has_agent_sign(item: Mapping[str, Any]) -> bool:
    return bool(item.get("conversation") or item.get("conversation_measured") or item.get("conversation_recorded")
                or item.get("argv") or item.get("agent_type") or item.get("observed_flags")
                or item.get("plain_terminal_measured") is False)


def worth_opening(items: List[Mapping[str, Any]]) -> bool:
    return any(i.get("selectable") or has_agent_sign(i) for i in items)


def evaluate_offer(offer: Mapping[str, Any], m: Measurement) -> List[Dict[str, Any]]:
    from src.config import wrapper_reader

    rows = {r.get("session_uuid"): r for r in m.rows} if m.rows_ok else {}
    wrappers = wrapper_table()
    all_wrappers = list(wrapper_reader.configured_wrappers())
    trust_map = load_trust_map()
    out = []
    for c in offer.get("candidates") or []:
        row = rows.get(c.get("session_uuid"))
        if row is not None and row.get("lifecycle_source") in NEVER_OFFERED:
            continue
        item = evaluate_candidate(c, row, m, wrappers,
                                  trust_map=trust_map,
                                  all_wrappers=all_wrappers)
        if item is not None and item.get("kind") != KIND_HUSK:
            out.append(item)
    out.sort(key=lambda i: 0 if i.get("selectable") else 1)
    return out
