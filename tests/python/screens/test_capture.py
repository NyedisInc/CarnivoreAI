
import inspect
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from structlog.testing import capture_logs

from src.core.attention.evidence import PaneVerdict
from src.core.screens import capture as capture_module
from src.core.screens.capture import ALERTS_PER_HOUR, PASSES_BEFORE_FILING, NewScreenCapture
from src.core.screens.skeleton import skeleton_hash, skeleton_of
from src.core.screens.store import MAX_ENTRIES, NewScreenStore, list_screens

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
SECRET = "ghp_" + "a1B2" * 9
SCREEN = "\n".join([
    "old scrollback that is not part of the last block", "", "", "",
    "Trust /Users/alice/dev/acme-billing? alice@example.com 3 files, v2.1.341",
    "Allow token %s and id 123e4567-e89b-12d3-a456-426614174000?" % SECRET,
    "Open https://example.com/a/b?c=1 and ~/notes/todo.md?", "  1. Yes   2. No   Enter to confirm",
])


def waiting_evidence(family="claude"):
    return SimpleNamespace(
        registry=SimpleNamespace(known=True, status="waiting"),
        pane=PaneVerdict(permission_dialog=False, question_dialog=False, detail="x"),
        dialog=None, startup_screen=None, codex=None, manifest=None, agent_family=family)


def quiet_evidence():
    return SimpleNamespace(registry=SimpleNamespace(known=True, status="busy"), pane=None, dialog=None,
                           startup_screen=None, codex=None, manifest=None, agent_family="claude")


def rig(tmp_path, alerts_on=lambda: True):
    alerts, clock = [], [1000.0]
    path = tmp_path / "new_screens.db"
    cap = NewScreenCapture(NewScreenStore(path), submit=lambda fn, *a: fn(*a), alert=lambda *a: alerts.append(a), alerts_on=alerts_on,
                           monotonic=lambda: clock[0], now=lambda: NOW)
    return cap, alerts, path, clock


def test_the_skeleton_keeps_no_path_email_token_url_id_or_number():
    skeleton = skeleton_of(SCREEN)
    for leaked in ("alice", "example.com", "acme", SECRET, "a1B2a1B2", "123e4567", "2.1.341", "/Users", "notes", "scrollback"):
        assert leaked not in skeleton, leaked
    assert "<path>" in skeleton and "<email>" in skeleton and "<url>" in skeleton and "<n>" in skeleton
    assert "[redacted]" in skeleton or "<id>" in skeleton
    assert "Enter to confirm" in skeleton


def test_the_same_screen_for_two_folders_and_accounts_is_one_skeleton():
    other = SCREEN.replace("alice@example.com", "bob@example.org").replace("/Users/alice/dev/acme-billing", "/home/bob/x/y")
    assert skeleton_hash(skeleton_of(SCREEN)) == skeleton_hash(skeleton_of(other.replace("v2.1.341", "v9.9.9")))


def test_it_files_only_after_three_passes_in_a_row_and_a_pass_without_a_screen_resets(tmp_path):
    cap, alerts, path, _ = rig(tmp_path)
    inst = ("s", "n", 1, 9)
    for _ in range(PASSES_BEFORE_FILING - 1):
        cap.observe("ses_1", inst, SCREEN, waiting_evidence())
    assert list_screens(path) == []
    cap.observe("ses_1", inst, None, waiting_evidence())
    cap.observe("ses_1", inst, SCREEN, waiting_evidence())
    assert list_screens(path) == []
    for _ in range(PASSES_BEFORE_FILING - 1):
        cap.observe("ses_1", inst, SCREEN, waiting_evidence())
    rows = list_screens(path)
    assert len(rows) == 1 and rows[0]["trigger"] == "waiting_no_dialog" and rows[0]["family"] == "claude"
    assert SECRET not in rows[0]["skeleton"] and len(alerts) == 1


def test_a_quiet_screen_files_nothing_and_a_dedup_bumps_the_count_without_a_second_alert(tmp_path):
    cap, alerts, path, _ = rig(tmp_path)
    for _ in range(5):
        cap.observe("ses_1", ("i",), SCREEN, quiet_evidence())
    assert list_screens(path) == []
    for session in ("ses_1", "ses_2"):
        for _ in range(PASSES_BEFORE_FILING):
            cap.observe(session, ("i",), SCREEN, waiting_evidence())
    rows = list_screens(path)
    assert len(rows) == 1 and rows[0]["seen"] == 2 and len(alerts) == 1


def test_alerts_are_limited_per_hour_but_every_skeleton_is_stored(tmp_path):
    cap, alerts, path, clock = rig(tmp_path)
    for n in range(ALERTS_PER_HOUR + 2):
        for _ in range(PASSES_BEFORE_FILING):
            cap.observe("ses_1", ("i", n), "Choose %s\nPress enter to continue" % " ".join(["all"] * (n + 1)), waiting_evidence())
    assert len(list_screens(path)) == ALERTS_PER_HOUR + 2 and len(alerts) == ALERTS_PER_HOUR
    clock[0] += 3601
    for _ in range(PASSES_BEFORE_FILING):
        cap.observe("ses_1", ("i", 99), "Choose a brand new shape of screen", waiting_evidence())
    assert len(alerts) == ALERTS_PER_HOUR + 1


def test_the_store_caps_at_200_entries_and_30_days(tmp_path):
    store = NewScreenStore(tmp_path / "new_screens.db")
    store.record("old", "Choose o", "t", "claude", NOW - timedelta(days=40))
    for n in range(MAX_ENTRIES + 15):
        store.record("h%d" % n, "Choose s%d" % n, "t", "claude", NOW - timedelta(minutes=MAX_ENTRIES + 15 - n))
    rows = list_screens(tmp_path / "new_screens.db", 1000)
    assert len(rows) == MAX_ENTRIES and "old" not in {r["hash"] for r in rows}
    assert rows[0]["hash"] == "h%d" % (MAX_ENTRIES + 14)
    assert sqlite3.connect(tmp_path / "new_screens.db").execute("select count(*) from new_screens").fetchone()[0] == MAX_ENTRIES


def test_the_waiting_trigger_warns_once_per_launch_and_the_light_is_unchanged(tmp_path):
    cap, _, _, _ = rig(tmp_path)
    with capture_logs() as logs:
        for _ in range(PASSES_BEFORE_FILING + 3):
            cap.observe("ses_1", ("launch", 1), SCREEN, waiting_evidence())
        for _ in range(PASSES_BEFORE_FILING):
            cap.observe("ses_1", ("launch", 2), SCREEN, waiting_evidence())
    warned = [e for e in logs if e["event"] == "waiting_record_without_known_dialog"]
    assert len(warned) == 2 and all(e["log_level"] == "warning" for e in warned)


def test_the_capture_module_has_no_way_to_read_a_screen():
    source = inspect.getsource(capture_module)
    assert "capture_screen" not in source and "capture-pane" not in source and "subprocess" not in source


def test_the_apps_own_secret_redaction_runs_before_anything_is_kept(monkeypatch):
    from src.core.screens import skeleton as skeleton_module

    monkeypatch.setattr(skeleton_module, "redact", lambda text: text.replace("correct horse battery", "[redacted]"))
    kept = skeleton_of("sign in\nAllow the phrase correct horse battery staple?\nEnter to continue")
    assert "correct horse" not in kept and "[<w>]" in kept


def test_observe_from_a_real_worker_thread_with_the_production_submit_files_the_screen(tmp_path, monkeypatch):
    import threading

    from src.core import attention_wiring
    from src.core.screens import wiring

    monkeypatch.setattr(wiring, "raise_new_screen_alert", lambda *a: None)
    cap, path_of = wiring.build_new_screen_capture(lambda: tmp_path, attention_wiring._run_off_loop, lambda: True)
    errors = []

    def work():
        try:
            for _ in range(PASSES_BEFORE_FILING):
                cap.observe("ses_1", ("s", "n", 1, 9), SCREEN, waiting_evidence())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(10)
    assert errors == []
    assert len(list_screens(path_of())) == 1


def test_parallel_observes_from_many_threads_keep_one_filing_per_launch(tmp_path):
    import threading

    cap, _alerts, path, _ = rig(tmp_path)
    inst = ("s", "n", 1, 9)
    barrier = threading.Barrier(8)

    def work(n):
        barrier.wait()
        for _ in range(PASSES_BEFORE_FILING):
            cap.observe("ses_%d" % n, inst, SCREEN, waiting_evidence())
            cap.retain(["ses_%d" % i for i in range(8)])

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(list_screens(path)) == 1
    assert hasattr(cap, "_lock")


DRAFT = "please rotate the staging database password for the billing service tonight"
PROSE = ("The migration failed because the billing service holds a long running transaction on the invoices table "
         "and the lock never released, so I rolled it back and left a note in the runbook for tomorrow.")


def test_the_skeleton_blanks_an_input_box_draft_and_drops_conversation_prose_but_keeps_the_dialog_shape():
    screen = "\n".join([
        PROSE, "Pick one of these", "  ❯ 1. Yes", "    2. No",
        "╭──────────╮", "│ > %s │" % DRAFT, "╰──────────╯", "› %s" % DRAFT, "❯ %s" % DRAFT,
        "  Enter to confirm · Esc to cancel",
    ])
    skeleton = skeleton_of(screen)
    for leaked in ("rotate", "billing", "password", "migration", "invoices", "runbook"):
        assert leaked not in skeleton, leaked
    assert "Pick <w> of <w>" in skeleton and "❯ <n>. Yes" in skeleton and "Enter to confirm" in skeleton
    assert skeleton.count("<input>") == 3


def test_optional_alerts_off_stores_every_new_screen_and_raises_no_alert(tmp_path):
    on = {"v": False}
    cap, alerts, path, _ = rig(tmp_path, alerts_on=lambda: on["v"])
    for _ in range(PASSES_BEFORE_FILING):
        cap.observe("ses_1", ("s", "n", 1, 9), SCREEN, waiting_evidence())
    assert len(list_screens(path)) == 1 and alerts == []
    on["v"] = True
    other = SCREEN.replace("Enter to confirm", "Esc to cancel now")
    for _ in range(PASSES_BEFORE_FILING):
        cap.observe("ses_2", ("s", "n", 1, 9), other, waiting_evidence())
    assert len(list_screens(path)) == 2 and len(alerts) == 1
