
from structlog.testing import capture_logs

from src.core.attention.evidence import REASON_EVIDENCE_DISAGREES, STATE_UNKNOWN
from src.core.attention.resolve import resolve_attention
from src.core.screens.capture import PASSES_BEFORE_FILING
from src.core.screens.store import list_screens

from tests.attention.test_screen_demand import record
from tests.attention.test_screen_demand_reader import Rig
from tests.python.screens.test_capture import rig as capture_rig

UNKNOWN_FOOTER = "  Pick one\n  > option a\n    option b\n\n  swipe to choose\n"


def attached(monkeypatch, tmp_path, registry):
    rig = Rig(monkeypatch)
    rig.registry = registry
    cap, alerts, path, _ = capture_rig(tmp_path)
    rig.reader._new_screens = cap

    def capture(socket, name, history=0):
        rig.captures += 1
        return UNKNOWN_FOOTER

    monkeypatch.setattr(type(rig.reader), "_capture", staticmethod(capture))
    return rig, path


def test_a_waiting_record_with_no_known_dialog_files_the_screen_after_three_read_passes_and_the_light_stays_unknown(
        monkeypatch, tmp_path):
    rig, path = attached(monkeypatch, tmp_path, record("waiting", waiting_for="input needed"))
    with capture_logs() as logs:
        passes = [rig.read() for _ in range(PASSES_BEFORE_FILING)]
    verdict = resolve_attention(passes[-1])
    assert (verdict.state, verdict.reason) == (STATE_UNKNOWN, REASON_EVIDENCE_DISAGREES)
    assert len([e for e in logs if e["event"] == "waiting_record_without_known_dialog"]) == 1
    assert [row["trigger"] for row in list_screens(path)] == ["waiting_no_dialog"]
    assert rig.captures == PASSES_BEFORE_FILING


def test_a_pass_the_reader_skips_reads_no_screen_for_the_capture_and_files_nothing(monkeypatch, tmp_path):
    rig, path = attached(monkeypatch, tmp_path, record("busy"))
    rig.read()
    reads = rig.captures
    for _ in range(PASSES_BEFORE_FILING + 2):
        rig.read()
    assert rig.captures == reads == 1 and list_screens(path) == []
