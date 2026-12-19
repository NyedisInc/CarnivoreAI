
from __future__ import annotations

from types import SimpleNamespace

from src.core import session_restore_eval as ev
from src.core.session_journal_measure import Measurement
from src.core.session_restart_preview import WrapperOffer, build_restart_preview
from src.core.session_respawn import RESPAWN_TRANSCRIPT_MISSING
from src.core.session_transcript_presence import CONVERSATION_ABSENT, CONVERSATION_UNCHECKED


def _measurement(row: dict) -> Measurement:
    return Measurement(
        panes=(),
        listing_ok=True,
        listing_complete=True,
        rows=(row,),
        rows_ok=True,
        writers=(),
        writers_ok=True,
    )


def _wrappers():
    return [
        SimpleNamespace(id="claude", label="claude", family="claude", default=True),
        SimpleNamespace(id="codex-yolo-2", label="codex yolo", family="codex", default=False),
        SimpleNamespace(id="antigravity", label="Antigravity (Neon)", family="custom", default=True),
        SimpleNamespace(id="copilot", label="GitHub Copilot", family="custom", default=False),
    ]


def test_restore_offer_keeps_antigravity_wrapper_and_never_falls_back_to_claude(tmp_path):
    row = {
        "session_uuid": "u-agy",
        "tmux_name": "carnivore_SampleProj-13",
        "tmux_created_epoch": 1000,
        "working_dir": str(tmp_path),
        "agent_type": "antigravity",
        "agent_family": "custom",
        "claude_session_uuid": "00000000-0000-4000-8000-000000000011",
        "title": "Demo-Budgets",
    }
    cand = {"session_uuid": "u-agy", "tmux_name": "carnivore_SampleProj-13", "folder": str(tmp_path)}
    claude_table = ({"claude": frozenset()}, "claude", [{"id": "claude", "label": "claude"}])

    out = ev.evaluate_candidate(cand, row, _measurement(row), claude_table, all_wrappers=_wrappers())

    assert out is not None
    assert out["selectable"] is True
    assert out["wrapper_default"] == "antigravity"
    assert [o["id"] for o in out["wrapper_options"]] == ["antigravity"]


def test_restore_offer_blocks_missing_custom_wrapper_instead_of_reopening_as_claude(tmp_path):
    row = {
        "session_uuid": "u-gone",
        "tmux_name": "carnivore_Gone-1",
        "tmux_created_epoch": 1000,
        "working_dir": str(tmp_path),
        "agent_type": "deleted-cli",
        "agent_family": "custom",
        "claude_session_uuid": "00000000-0000-4000-8000-000000000011",
    }
    cand = {"session_uuid": "u-gone", "tmux_name": "carnivore_Gone-1", "folder": str(tmp_path)}
    claude_table = ({"claude": frozenset()}, "claude", [{"id": "claude", "label": "claude"}])

    out = ev.evaluate_candidate(cand, row, _measurement(row), claude_table, all_wrappers=_wrappers())

    assert out is not None
    assert out["selectable"] is False
    assert out["blocked"] == ev.BLOCK_NO_WRAPPER
    assert out["wrapper_default"] is None
    assert out["wrapper_options"] == []


def test_restore_offer_keeps_codex_wrapper_family(tmp_path, monkeypatch):
    row = {
        "session_uuid": "u-codex",
        "tmux_name": "carnivore_SampleProj-15",
        "tmux_created_epoch": 1000,
        "working_dir": str(tmp_path),
        "agent_type": "codex-yolo-2",
        "agent_family": "codex",
        "claude_session_uuid": "00000000-0000-7000-8000-000000000012",
    }
    cand = {"session_uuid": "u-codex", "tmux_name": "carnivore_SampleProj-15", "folder": str(tmp_path)}
    claude_table = ({"claude": frozenset()}, "claude", [{"id": "claude", "label": "claude"}])
    monkeypatch.setattr(
        "src.core.session_imported_restart.resume_directory",
        lambda *_a, **_kw: SimpleNamespace(refuses=False, offloaded=False, working_dir=str(tmp_path), detail=""),
    )

    out = ev.evaluate_candidate(cand, row, _measurement(row), claude_table, all_wrappers=_wrappers())

    assert out is not None
    assert out["selectable"] is True
    assert out["wrapper_default"] == "codex-yolo-2"
    assert [o["id"] for o in out["wrapper_options"]] == ["codex-yolo-2"]


def test_restart_preview_uses_offer_family_presence_instead_of_stored_claude_miss():
    uuid = "00000000-0000-4000-8000-000000000011"
    preview = build_restart_preview(
        name="carnivore_SampleProj-13",
        probe_ok=True,
        pane_dead="1",
        pane_start_command=f"command claude --resume {uuid}",
        stored_agent_type="claude",
        stored_agent_command=f"command claude --resume {uuid}",
        offers=[
            WrapperOffer(agent_type="claude", label="claude", command=f"command claude --resume {uuid}", family="claude"),
            WrapperOffer(agent_type="antigravity", label="Antigravity", command=f"agy --conversation {uuid}", family="custom"),
        ],
        presence_by_uuid={uuid: (CONVERSATION_ABSENT, "missing in claude")},
        presence_by_family_uuid={
            ("claude", uuid): (CONVERSATION_ABSENT, "missing in claude"),
            ("custom", uuid): (CONVERSATION_UNCHECKED, "custom store"),
        },
        resume_outcome="resumed",
    )

    by_id = {opt.agent_type: opt for opt in preview.options}
    assert by_id["claude"].kind == RESPAWN_TRANSCRIPT_MISSING
    assert by_id["claude"].actionable_now is False
    assert by_id["antigravity"].kind != RESPAWN_TRANSCRIPT_MISSING
    assert by_id["antigravity"].actionable_now is True
