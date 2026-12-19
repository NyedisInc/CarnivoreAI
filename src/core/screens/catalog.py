
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

READER_PANE_MARKERS = "pane_markers"
READER_STARTUP_MARKERS = "startup_markers"
READER_DIALOG_EXTRACT = "dialog_extract"
READER_CODEX_PANE = "codex_pane"
READER_AGENT_MANIFEST = "agent_manifest"
READERS: Tuple[str, ...] = (READER_PANE_MARKERS, READER_STARTUP_MARKERS, READER_DIALOG_EXTRACT, READER_CODEX_PANE,
                            READER_AGENT_MANIFEST)

FEED_LIGHT = "light"
FEED_STARTUP_GATE = "startup_gate"
FEED_INBOX = "inbox"
FEED_AUTO_ANSWER = "auto_answer"
FEED_NEVER = "never"
FEEDS: Tuple[str, ...] = (FEED_LIGHT, FEED_STARTUP_GATE, FEED_INBOX, FEED_AUTO_ANSWER, FEED_NEVER)

FAMILY_CLAUDE = "claude"
FAMILY_CODEX = "codex"
FAMILY_CLI = "cli"


SCREEN_PERMISSION = "permission"
SCREEN_ASK = "ask_user_question"
SCREEN_PLAN = "plan_approval"
SCREEN_RESTING_PROMPT = "resting_prompt"
SCREEN_LOGIN_CODE = "login_code"
SCREEN_CODEX_APPROVAL = "codex_approval"
SCREEN_CODEX_RESTING_PROMPT = "codex_resting_prompt"


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class Screen:

    id: str
    family: str
    readers: Tuple[str, ...]
    feeds: Tuple[str, ...]


_SCREENS: Dict[str, Screen] = {}


def register(screen_id: str, *, family: str, reader: str, feed: str) -> Screen:
    if reader not in READERS or feed not in FEEDS or not screen_id or not family:
        raise CatalogError("bad registration: id=%r family=%r reader=%r feed=%r" % (screen_id, family, reader, feed))
    held = _SCREENS.get(screen_id)
    if held is not None and held.family != family:
        raise CatalogError("screen %r is %r and %r" % (screen_id, held.family, family))
    readers = tuple(dict.fromkeys((held.readers if held else ()) + (reader,)))
    feeds = tuple(dict.fromkeys((held.feeds if held else ()) + (feed,)))
    _SCREENS[screen_id] = Screen(screen_id, family, readers, feeds)
    return _SCREENS[screen_id]


def all_screens() -> Tuple[Screen, ...]:
    load_all_readers()
    return tuple(sorted(_SCREENS.values(), key=lambda s: (s.family, s.id)))


def counts_by_family() -> Dict[str, int]:
    out: Dict[str, int] = {}
    for screen in all_screens():
        out[screen.family] = out.get(screen.family, 0) + 1
    return dict(sorted(out.items()))


def load_all_readers() -> None:
    import src.core.agent_manifests.engine  # noqa: F401, PLC0415
    import src.core.approvals.auto_answer.catalog  # noqa: F401, PLC0415
    import src.core.approvals.codex_update_prompt  # noqa: F401, PLC0415
    import src.core.approvals.extract  # noqa: F401, PLC0415
    import src.core.approvals.held_peer_message  # noqa: F401, PLC0415
    import src.core.attention.codex_pane  # noqa: F401, PLC0415
    import src.core.attention.pane_markers  # noqa: F401, PLC0415
    import src.core.attention.startup_undecoded  # noqa: F401, PLC0415
    import src.core.session_startup_gate  # noqa: F401, PLC0415
    for builtin in _builtin_manifests():
        for rule in builtin.rules:
            if rule.state == "blocked":
                register("%s:%s" % (builtin.id, rule.id), family=builtin.id, reader=READER_AGENT_MANIFEST, feed=FEED_LIGHT)


def _builtin_manifests() -> tuple:
    from src.core.agent_manifests import engine  # noqa: PLC0415

    return engine._builtin_manifests()
