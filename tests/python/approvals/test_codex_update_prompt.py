
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

from src.core.approvals.answer import Choice, answer_dialog
from src.core.approvals.auto_answer import catalog, rules
from src.core.approvals.extract import extract_dialog
from src.core.approvals.startup_extract import answer_needs_owner
from src.core.beast_prompts.engine import eligible_dialog
from src.core.session_startup_gate import detect_startup_prompt, startup_screen_kind
from tests.python.approvals.auto_helpers import FixedPolicy, make_engine
from tests.python.approvals.pane_sim import ENTER, PaneSim

SCREEN = (Path(__file__).resolve().parents[2] / "fixtures" / "startup_screens" / "codex_update_prompt.txt").read_text()


class Presses:

    def __init__(self) -> None:
        self.labels: List[str] = []

    async def __call__(self, session_id: str, fingerprint: str, label: str, options: Optional[List[str]] = None) -> None:
        self.labels.append(label)


def feed(text: str, *, family: str = "codex", readings: int = 1, policy: Optional[Any] = None) -> Presses:
    presses = Presses()

    async def info(_sid: str) -> Any:
        return SimpleNamespace(session=SimpleNamespace(id=_sid, working_dir="/tmp/x"), agent_family=family, startup_gate=None, tmux_session="t")

    engine = make_engine(answer=presses, info=info, policy=policy)
    dialog = extract_dialog(text, "codex")
    reading = SimpleNamespace(stale=False, evidence=SimpleNamespace(dialog=dialog, identity=("s", "n", 1, 9)))

    async def go() -> None:
        for _ in range(readings):
            task = engine.on_observation(SimpleNamespace(session_id="ses_1"), reading)
            if task is not None:
                await task

    asyncio.run(go())
    return presses


def with_cursor_on(row: int) -> str:
    out = []
    for line in SCREEN.splitlines():
        stripped = line.lstrip("› ").lstrip()
        out.append(f"› {stripped}" if stripped.startswith(f"{row}. ") else (f"  {stripped}" if stripped[:2] in ("1.", "2.", "3.") else line))
    return "\n".join(out)


def test_the_menu_decodes_is_named_by_the_gate_and_is_owner_only() -> None:
    dialog = extract_dialog(SCREEN, "codex")
    assert dialog is not None and dialog.startup_kind == "codex_update" and dialog.cursor == 0
    assert [r.label for r in dialog.rows] == ["Update now (runs `brew upgrade --cask codex`)", "Skip", "Skip until next version"]
    assert startup_screen_kind(SCREEN) == "codex_update" and detect_startup_prompt(SCREEN) is True
    seen = SimpleNamespace(stale=False, evidence=SimpleNamespace(dialog=dialog, startup_screen=None))
    assert answer_needs_owner(dialog) and eligible_dialog(seen) is None
    assert rules.rule_for(dialog).info.id == catalog.RULE_CODEX_UPDATE_SKIP


def test_it_presses_skip_once_per_launch_in_both_modes() -> None:
    assert feed(SCREEN, readings=3).labels == ["Skip"]
    assert feed(SCREEN, policy=FixedPolicy(off=[catalog.RULE_CODEX_UPDATE_SKIP])).labels == []


def test_the_default_grid_ticks_the_rule_in_beast_off_and_beast_on() -> None:
    from src.core.approvals import beast_grid

    row = beast_grid.row_for(beast_grid.ROW_CODEX_UPDATE_SKIP)
    assert (row.default(beast_grid.MODE_OFF), row.default(beast_grid.MODE_ON)) == (True, True)


def test_a_screen_without_the_skip_row_does_not_match() -> None:
    no_skip = SCREEN.replace("  2. Skip\n", "").replace("  3. Skip until next version", "  2. Skip until next version")
    renamed = SCREEN.replace("  2. Skip\n", "  2. Dismiss\n")
    for broken in (no_skip, renamed):
        assert extract_dialog(broken, "codex") is None
        assert feed(broken).labels == []


def test_the_two_choice_form_the_issue_names_is_answered_too() -> None:
    two = SCREEN.replace("  3. Skip until next version\n", "")
    assert [r.label for r in extract_dialog(two, "codex").rows][1:] == ["Skip"]
    assert feed(two).labels == ["Skip"]


def test_a_screen_that_offers_any_other_choice_is_never_answered() -> None:
    extra = SCREEN.replace("  3. Skip until next version\n", "  3. Skip until next version\n  4. Remind me tomorrow\n")
    swapped = SCREEN.replace("Skip until next version", "Never ask again")
    assert extract_dialog(extra, "codex") is None and extract_dialog(swapped, "codex") is None
    assert feed(extra).labels == [] and feed(swapped).labels == []


def test_the_rule_never_answers_a_claude_row_or_a_claude_family_read() -> None:
    assert feed(SCREEN, family="claude").labels == []
    assert extract_dialog(SCREEN, "claude") is None


def test_an_ordinary_update_notice_in_output_is_not_this_screen() -> None:
    quoted = "Update available · 1.0 → 1.1\nsee the changelog"
    assert extract_dialog(quoted, "codex") is None and startup_screen_kind(quoted) is None


@pytest.mark.parametrize("highlighted", [1, 2, 3])
def test_the_answer_lands_on_skip_whichever_row_is_highlighted_and_never_enters_another(highlighted: int) -> None:
    pane = PaneSim(with_cursor_on(highlighted))
    dialog = extract_dialog(pane.render(), "codex")
    assert dialog is not None and dialog.cursor == highlighted - 1

    asyncio.run(answer_dialog(family="codex", fingerprint=dialog.fingerprint, choice=Choice(option="Skip"), capture=pane.capture, send=pane.send))

    assert pane.pressed == 1
    assert pane.keys.count(ENTER) == 1 and pane.keys[-1] == ENTER
    assert pane.cursor == 1


def test_attention_reader_extracts_codex_update_dialog_despite_false_pane_flags() -> None:
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from src.core.attention.codex_reader import CodexEvidence
    from src.core.attention.evidence import Evidence, EvidenceIdentity, FAMILY_CODEX
    from src.core.attention.registry_record import REG_ABSENT, _empty_record
    from src.core.attention.transcript_facts import FACTS_UNREADABLE, TranscriptFacts
    from src.core.attention.watcher import WatchTarget
    from src.core.attention_reader import AttentionEvidenceReader
    from src.core.session_status import LIVENESS_LIVE

    now = datetime.now(timezone.utc)
    reader = AttentionEvidenceReader(
        SimpleNamespace(tmux_socket_name=lambda: "cloude"),
        instance_for=lambda _sid: ("carnivore_sample-proj-21", 1),
    )
    reader._screen_text = lambda socket, name, pane_row: SCREEN  # type: ignore[method-assign]
    reader._capture = lambda socket, name, lines: SCREEN  # type: ignore[method-assign]
    reader._startup_screen = lambda *args, **kwargs: None  # type: ignore[method-assign]
    reader._suggestion = lambda *args, **kwargs: None  # type: ignore[method-assign]

    evidence = Evidence(
        tmux_liveness=LIVENESS_LIVE,
        agent_family=FAMILY_CODEX,
        registry=_empty_record(REG_ABSENT, "test"),
        transcript=TranscriptFacts(verdict=FACTS_UNREADABLE),
        pane=None,
        now=now,
        codex=CodexEvidence(),
        identity=EvidenceIdentity(socket="cloude", tmux_name="carnivore_sample-proj-21", epoch=1, pane_pid=99, conversation_uuid=None),
    )
    target = WatchTarget(key="carnivore_sample-proj-21@1", session_id="ses_codex_upd")
    out = reader._with_screen(target, evidence, "cloude", "carnivore_sample-proj-21", {"pid": 99}, now, forced=True)
    assert out.dialog is not None
    assert out.dialog.startup_kind == "codex_update"
    assert [r.label for r in out.dialog.rows][1] == "Skip"
