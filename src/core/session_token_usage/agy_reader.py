
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from src.core.agy.state import state_for_conversation
from src.models.session_token_usage import SessionTokenUsage

FAMILY_AGY = "agy"


def _int(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and value >= 0 else None


_EFFORT_SUFFIX_RE = re.compile(r"\s*\(([^()]+)\)\s*$")
_OVERRIDE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([kKmM%]?)\s*$")


def parse_auto_compact_override(raw: Any, raw_size: Optional[int]) -> Optional[int]:
    if not isinstance(raw, str):
        return None
    match = _OVERRIDE_RE.match(raw)
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2).lower()
    if amount <= 0:
        return None
    if unit == "%":
        if not raw_size or amount > 100:
            return None
        tokens = round(amount / 100.0 * raw_size)
    else:
        mult = 1_000 if unit == "k" else 1_000_000 if unit == "m" else 1
        tokens = round(amount * mult)
    if tokens <= 0:
        return None
    return min(tokens, raw_size) if raw_size else tokens


def _effective_context_window(window: Dict[str, Any], override: Any = None) -> tuple[Optional[int], Optional[int]]:
    raw_size = _int(window.get("context_window_size")) or None
    inp = _int(window.get("total_input_tokens"))
    current = window.get("current_usage") if isinstance(window.get("current_usage"), dict) else {}
    current_sum = (
        sum(_int(current.get(k)) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if current else None
    )
    pct_raw = window.get("used_percentage")
    pct = float(pct_raw) if isinstance(pct_raw, (int, float)) and not isinstance(pct_raw, bool) else None

    if pct is not None and 0.0 < pct < 100.0 and inp is not None and inp > 0:
        derived = inp / (pct / 100.0)
        rounded = round(derived)
        if rounded > 0 and abs(derived - rounded) < 1e-3 and (raw_size is None or rounded < raw_size):
            raw_used = (pct / 100.0 * raw_size) if raw_size else None
            if not current_sum or raw_used is None or abs(current_sum - inp) < abs(current_sum - raw_used):
                return rounded, inp

    cap = parse_auto_compact_override(override, raw_size)
    if cap is not None:
        size = cap
    elif (
        pct is not None and pct >= 100.0 and inp is not None and inp > 0 and raw_size and inp < raw_size
        and (not current_sum or abs(current_sum - inp) < abs(current_sum - raw_size))
    ):
        return inp, inp
    else:
        size = raw_size

    used = None
    if pct is not None and size:
        used = inp if (pct >= 100.0 and inp is not None and inp >= size) else round(pct / 100.0 * size)
    elif current_sum is not None:
        used = current_sum
    return size, used


def split_model_name(display: Any, effort: Any) -> tuple:
    name = display.strip() if isinstance(display, str) and display.strip() else None
    eff = effort.strip() if isinstance(effort, str) and effort.strip() else None
    match = _EFFORT_SUFFIX_RE.search(name or "")
    if match and name[:match.start()].strip():
        eff = eff or match.group(1).strip().lower()
        name = name[:match.start()].strip()
    return name, eff


def usage_from_state(state: Dict[str, Any]) -> SessionTokenUsage:
    window = state.get("context_window") if isinstance(state.get("context_window"), dict) else {}
    model = state.get("model") if isinstance(state.get("model"), dict) else {}
    cost = state.get("cost") if isinstance(state.get("cost"), dict) else {}
    size, used = _effective_context_window(window, state.get("auto_compact_override"))
    remaining = window.get("remaining_percentage")
    inp, out = _int(window.get("total_input_tokens")), _int(window.get("total_output_tokens"))
    name, effort = split_model_name(model.get("display_name"), model.get("effort"))
    return SessionTokenUsage(
        state="ok", family=FAMILY_AGY, model=model.get("id"), model_display_name=name,
        effort=effort, input_tokens=inp, output_tokens=out,
        total_tokens=(inp or 0) + (out or 0) if inp is not None or out is not None else None,
        cost_estimate_usd=cost.get("total_usd") if isinstance(cost.get("total_usd"), (int, float)) else None,
        context_used_tokens=used, context_window_tokens=size,
        context_remaining_pct=float(remaining) if isinstance(remaining, (int, float)) else None,
        as_of=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
    )


def read_agy_usage(state_dir: Path, conversation_uuid: Optional[str]) -> Optional[SessionTokenUsage]:
    state = state_for_conversation(state_dir, conversation_uuid)
    return usage_from_state(state) if state is not None else None
