
from datetime import datetime, timezone
from types import SimpleNamespace

from structlog.testing import capture_logs

from src.core.state_audit.recorder import StateAudit
from src.core.state_audit.store import StateAuditStore, read_days

DAY1 = datetime(2026, 12, 10, 23, 59, 58, tzinfo=timezone.utc)
DAY2 = datetime(2026, 12, 11, 0, 0, 2, tzinfo=timezone.utc)


def obs(state, reason, tier, family, at):
    return SimpleNamespace(verdict=SimpleNamespace(state=state, reason=reason, tier=tier),
                           evidence=SimpleNamespace(agent_family=family), observed_at=at)


class Clock:

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def rig(tmp_path):
    clock = Clock()
    path = tmp_path / "state_audit.db"
    audit = StateAudit(StateAuditStore(path), submit=lambda fn, *a: fn(*a), monotonic=clock, flush_seconds=60.0)
    return audit, clock, path


def test_counts_every_family_by_day_and_shape(tmp_path):
    audit, clock, path = rig(tmp_path)
    for family in ("claude", "codex", None):
        audit.observe("s1", obs("unknown", "registry_absent", "none", family, DAY1))
    audit.observe("s1", obs("unknown", "registry_absent", "none", "claude", DAY1))
    audit.observe("s2", obs("busy", "tool", "registry", "claude", DAY2))
    clock.now += 61
    audit.end_pass({"s1", "s2"})
    by_day = {d["day"]: d["rows"] for d in read_days(path, 7, today=DAY2.date())}
    assert by_day["2026-12-10"][0] == {"state": "unknown", "reason": "registry_absent", "tier": "none",
                                       "family": "claude", "count": 2}
    assert {r["family"] for r in by_day["2026-12-10"]} == {"claude", "codex", "undetermined"}
    assert by_day["2026-12-11"] == [{"state": "busy", "reason": "tool", "tier": "registry", "family": "claude", "count": 1}]


def test_nothing_is_written_before_the_interval_and_the_report_still_counts_it(tmp_path):
    audit, clock, path = rig(tmp_path)
    audit.observe("s1", obs("busy", "tool", "registry", "claude", DAY2))
    audit.end_pass({"s1"})
    assert not path.exists()
    report = audit.report(7, path)
    assert report["days"][0]["rows"][0]["count"] == 1


def test_a_failed_write_keeps_its_counts_for_the_next_flush(tmp_path):
    clock = Clock()
    calls = []

    class Broken(StateAuditStore):
        def add_counts(self, day, counts):
            calls.append(day)
            if len(calls) == 1:
                import sqlite3
                raise sqlite3.OperationalError("locked")
            super().add_counts(day, counts)

    path = tmp_path / "state_audit.db"
    audit = StateAudit(Broken(path), submit=lambda fn, *a: fn(*a), monotonic=clock, flush_seconds=60.0)
    audit.observe("s1", obs("busy", "tool", "registry", "claude", DAY2))
    clock.now += 61
    audit.end_pass({"s1"})
    clock.now += 61
    audit.end_pass({"s1"})
    assert read_days(path, 7, today=DAY2.date())[0]["rows"][0]["count"] == 1


def test_entry_and_exit_of_unknown_are_logged_with_reason_tier_family_and_duration(tmp_path):
    audit, clock, _ = rig(tmp_path)
    with capture_logs() as logs:
        audit.observe("s1", obs("unknown", "registry_stale", "none", "claude", DAY2))
        audit.observe("s1", obs("unknown", "registry_stale", "none", "claude", DAY2))
        clock.now += 30
        audit.observe("s1", obs("busy", "tool", "registry", "claude", DAY2))
    entered = [e for e in logs if e["event"] == "session_unknown_entered"]
    exited = [e for e in logs if e["event"] == "session_unknown_exited"]
    assert len(entered) == 1 and len(exited) == 1
    assert entered[0]["log_level"] == "info" and entered[0]["reason"] == "registry_stale"
    assert exited[0]["duration_seconds"] == 30.0 and exited[0]["tier"] == "none" and exited[0]["family"] == "claude"
    assert audit.open_unknowns() == []


def test_a_session_that_leaves_the_registry_while_unknown_is_logged_as_gone(tmp_path):
    audit, clock, _ = rig(tmp_path)
    audit.observe("s1", obs("unknown", "no_evidence", "none", "shell", DAY2))
    assert [o["session_id"] for o in audit.open_unknowns()] == ["s1"]
    with capture_logs() as logs:
        audit.end_pass(set())
    assert [e["ended"] for e in logs if e["event"] == "session_unknown_exited"] == ["gone"]


def test_retention_prunes_days_past_thirty(tmp_path):
    path = tmp_path / "state_audit.db"
    store = StateAuditStore(path)
    store.add_counts("2026-10-01", {("busy", "tool", "registry", "claude"): 5})
    store.add_counts("2026-12-11", {("busy", "tool", "registry", "claude"): 1})
    assert [d["day"] for d in read_days(path, 30, today=DAY2.date())] == ["2026-12-11"]
    import sqlite3
    assert sqlite3.connect(path).execute("select count(*) from state_counts").fetchone()[0] == 1
