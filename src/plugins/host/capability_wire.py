
from __future__ import annotations

import json
from typing import Any, Dict, FrozenSet, Mapping, Optional, Sequence, Tuple

from src.plugins.host.dev_lease import CapabilityBaseline, widening_reasons


class _Malformed(ValueError):
    pass


def _strs(raw: Any) -> Tuple[str, ...]:
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise _Malformed("expected a list of strings")
    return tuple(raw)


def _set(raw: Any) -> FrozenSet[str]:
    return frozenset(_strs(raw))


def _obj(raw: Any) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise _Malformed("expected an object")
    return raw


def _rows(raw: Any, width: int) -> FrozenSet[Tuple[str, ...]]:
    if not isinstance(raw, list):
        raise _Malformed("expected a list of rows")
    out = {_strs(r) for r in raw}
    if any(len(r) != width for r in out):
        raise _Malformed("a row has the wrong width")
    return frozenset(out)


def _steps(raw: Any) -> Tuple[Tuple[str, str], ...]:
    if not isinstance(raw, list):
        raise _Malformed("expected a list of steps")
    steps = tuple(_strs(st) for st in raw)
    if any(len(st) != 2 for st in steps):
        raise _Malformed("a step has the wrong width")
    return steps  # type: ignore[return-value]


def _macros(raw: Any) -> FrozenSet[Tuple[str, Tuple[Tuple[str, str], ...]]]:
    if not isinstance(raw, list) or not all(isinstance(m, list) and len(m) == 2 and isinstance(m[0], str) for m in raw):
        raise _Malformed("expected a list of macros")
    return frozenset((m[0], _steps(m[1])) for m in raw)


def _channel(raw: Any) -> Tuple[str, str, str, Tuple[Tuple[str, str], ...], str]:
    if not isinstance(raw, list) or len(raw) != 5 or not all(isinstance(raw[i], str) for i in (0, 1, 2, 4)):
        raise _Malformed("expected a channel row")
    return raw[0], raw[1], raw[2], _steps(raw[3]), raw[4]


def _int(raw: Any) -> int:
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise _Malformed("expected an integer")
    return raw


def _ai(raw: Any) -> Dict[str, Tuple[str, int, int]]:
    out: Dict[str, Tuple[str, int, int]] = {}
    for k, v in _obj(raw).items():
        if not isinstance(v, list) or len(v) != 3 or not isinstance(v[0], str):
            raise _Malformed("expected an AI feature row")
        out[k] = (v[0], _int(v[1]), _int(v[2]))
    return out


def _timers(raw: Any) -> Dict[str, int]:
    if not isinstance(raw, list) or not all(isinstance(t, list) and len(t) == 2 and isinstance(t[0], str) for t in raw):
        raise _Malformed("expected a list of timers")
    return {t[0]: _int(t[1]) for t in raw}


def _pair_sets(raw: Any) -> Dict[str, Tuple[FrozenSet[str], FrozenSet[str]]]:
    out: Dict[str, Tuple[FrozenSet[str], FrozenSet[str]]] = {}
    for k, v in _obj(raw).items():
        if not isinstance(v, list) or len(v) != 2:
            raise _Malformed("expected a view row")
        out[k] = (_set(v[0]), _set(v[1]))
    return out


def _decode(doc: Mapping[str, Any]) -> CapabilityBaseline:
    net: Dict[str, Tuple[FrozenSet[str], Tuple[str, ...], str]] = {}
    for host, v in _obj(doc["network_hosts"]).items():
        if not isinstance(v, list) or len(v) != 3 or not isinstance(v[2], str):
            raise _Malformed("expected a network host row")
        net[host] = (_set(v[0]), _strs(v[1]), v[2])
    lan: Dict[str, Tuple[FrozenSet[str], Tuple[str, ...]]] = {}
    for entry, v in _obj(doc["lan_hosts"]).items():
        if not isinstance(v, list) or len(v) != 2:
            raise _Malformed("expected a LAN row")
        lan[entry] = (_set(v[0]), _strs(v[1]))
    if not isinstance(doc["tier0"], bool) or not isinstance(doc["trust"], str) or not isinstance(doc["run_mode"], str):
        raise _Malformed("expected tier0, trust and run_mode")
    return CapabilityBaseline(
        permissions=_set(doc["permissions"]), network_hosts=net, lan_hosts=lan, secrets=_set(doc["secrets"]), trust=doc["trust"],
        services_consumes=_set(doc["services_consumes"]),
        services_provides={k: _set(v) for k, v in _obj(doc["services_provides"]).items()},
        events_emit=_set(doc["events_emit"]), events_allowed=_set(doc["events_allowed"]), subscriptions=_set(doc["subscriptions"]),
        tools=_rows(doc["tools"], 2), webhooks=_rows(doc["webhooks"], 3),  # type: ignore[arg-type]
        channels=frozenset(_channel(c) for c in doc["channels"]), macros=_macros(doc["macros"]),
        command_macros=_macros(doc["command_macros"]), harnesses=_set(doc["harnesses"]), ai_features=_ai(doc["ai_features"]),
        tier0=doc["tier0"], run_mode=doc["run_mode"], run_cmd=_strs(doc["run_cmd"]), routes=_set(doc["routes"]),
        timers=_timers(doc["timers"]), views=_pair_sets(doc["views"]), topics=_set(doc["topics"]),
        data=_rows(doc["data"], 8), owns_files=_set(doc["owns_files"]),  # type: ignore[arg-type]
        ui_contribute_slots=_set(doc["ui_contribute_slots"]),
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def baseline_from_wire(raw: Any) -> Optional[CapabilityBaseline]:
    if not isinstance(raw, Mapping):
        return None
    try:
        decoded = _decode(raw)
        same = _canonical(decoded.as_wire()) == _canonical(dict(raw))
    except (_Malformed, KeyError, TypeError, ValueError):
        return None
    return decoded if same else None


def widening(old_wire: Any, new_wire: Any) -> Sequence[str]:
    old, new = baseline_from_wire(old_wire), baseline_from_wire(new_wire)
    if old is None or new is None:
        return ["snapshot:unreadable"]
    return widening_reasons(old, new)
