
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, install_kind, npm_recovery, npm_safety, npm_update, npm_version, runtime, update
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.check import HelperCheck, identity_of, run_check
from src.core.codex_helpers.handshake import HandshakeResult
from src.core.codex_helpers.install_kind import describe
from src.core.codex_helpers.npm_verify import verify
from src.core.codex_helpers.repair_state import RepairState
from src.core.db import db_path_for
from src.core.db_migration import ensure_db_migrated
from tests.python.codex_helpers.fake_npm import FakeProcesses, kill_install, make_npm
from tests.python.codex_helpers.test_npm_3498 import NO_FLAG, READY, npm, _upgrade, _version  # noqa: F401


@pytest.fixture()
def db(tmp_path: Path):
    state = tmp_path / "alert-state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    path = db_path_for(state)
    service.configure(path, None)
    yield path
    service.configure(None, None)



@pytest.mark.parametrize("bad", ["file:/tmp/x", "latest", "git+https://example.com/x.git", "../../x", "0.175", "0.175.0 ; rm", "1.2.3/../x", ""])
def test_a_version_from_npm_view_that_is_not_a_plain_version_is_unknown(npm, bad):
    npm.run.view = bad
    found = update.status(str(npm.link), runner=npm.run, force=True)
    assert found.update_available is None and found.error and found.latest is None
    assert npm.run.installs() == []


@pytest.mark.parametrize("good", ["0.175.0", "0.175.0-alpha.2", "10.20.30"])
def test_a_plain_version_is_accepted(npm, good):
    assert npm_version.is_exact_version(good)


def test_install_exact_refuses_a_spec_that_is_not_a_plain_version_and_never_raises(npm):
    info = describe(str(npm.link))
    for bad in ("file:/tmp/x", "latest"):
        out = npm_update.install_exact(info, bad, "0.174.0", runner=npm.run)
        assert not out.ok and npm.run.calls == []
    def boom(*_a):
        raise OSError("no fork")
    assert npm_update.install_exact(info, "0.175.0", "0.174.0", runner=boom, stage_root=str(npm.tmp)).ok is False



def test_every_process_starts_in_a_neutral_working_folder(tmp_path):
    script = tmp_path / "pwd.sh"
    script.write_text("#!/bin/sh\npwd\n")
    script.chmod(0o755)
    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        run = update._default_runner([str(script)], 5.0, {"PATH": "/usr/bin:/bin"})  # noqa: SLF001
    finally:
        os.chdir(here)
    assert run.stdout.strip() == K.NEUTRAL_CWD



def test_a_missing_host_is_refused_and_a_missing_exec_server_is_fine(npm):
    info = describe(str(npm.link))
    node = npm.prefix / "bin" / "node"
    env = npm_update.env_for(info)
    assert verify(info, "0.174.0", node, runner=npm.run, env=env, prober=READY, reader=NO_FLAG) is None
    (info.native_dir / K.HOST_NAME).unlink()
    why = verify(info, "0.174.0", node, runner=npm.run, env=env, prober=READY, reader=NO_FLAG)
    assert why and K.HOST_NAME in why and "missing" in why


def test_any_other_mach_o_in_the_vendor_folder_is_signature_checked(npm):
    info = describe(str(npm.link))
    node = npm.prefix / "bin" / "node"
    npm.run.codesign_fails = lambda argv: "bad signature" if argv[-1].endswith("codex-voice-host") else None
    why = verify(info, "0.174.0", node, runner=npm.run, env=npm_update.env_for(info), prober=READY, reader=NO_FLAG)
    assert why and "codex-voice-host" in why



def test_the_same_files_at_another_version_are_a_new_check(npm):
    calls, versions = [], ["0.174.0", "0.175.0"]
    runtime.install(lambda: str(npm.link), lambda _b: versions[min(len(calls), 1)], clock=lambda: 0.0,
                    checker=lambda i, v: calls.append(v) or HelperCheck(identity=i, binary=i[0], version=v, verdict=K.OK,
                                                                         helpers=[], handshake=HandshakeResult(K.HS_READY, 5)))
    runtime.check_now()
    runtime.check_now()
    runtime.check_now()
    assert calls == ["0.174.0", "0.175.0"], "identical file identity, new version: measured again, then cached"



def test_only_our_own_old_staging_folders_in_the_temp_dir_are_swept(tmp_path):
    old, fresh, other = (tmp_path / n for n in ("carnivore-codex-npm-aaa", "carnivore-codex-npm-new", "someone-elses-old"))
    for d in (old, fresh, other):
        d.mkdir()
    for d in (old, other):
        os.utime(d, (time.time() - 2 * 86400,) * 2)
    link = tmp_path / "carnivore-codex-npm-link"
    link.symlink_to(other)
    os.utime(link, (time.time() - 2 * 86400,) * 2, follow_symlinks=False)
    assert npm_safety.sweep_staging(temp_dir=str(tmp_path)) == 1
    assert not old.exists() and fresh.exists() and other.exists() and link.is_symlink()



def test_the_listing_text_does_no_realpath_or_glob(npm, monkeypatch):
    found = run_check(identity_of(str(npm.link)), "0.174.0", reader=lambda p: "0381;x", prober=lambda h: HandshakeResult(K.HS_TIMEOUT, 5000))
    assert found.verdict == K.BLOCKED and found.kind == K.KIND_NPM and found.folder and found.install_key
    walked = []
    monkeypatch.setattr(install_kind, "describe", lambda *a, **k: walked.append(a) or pytest.fail("describe on the listing path"))
    monkeypatch.setattr(os.path, "realpath", lambda *a, **k: walked.append(a) or pytest.fail("realpath on the listing path"))
    for _ in range(3):
        assert alerts.params_for(found)["folder"] == found.folder
        assert alerts.row_text(found)
    assert walked == []



def _crash(npm, target="0.175.0", previous="0.174.0"):
    info = describe(str(npm.link))
    npm_safety.take(info, previous, target, runtime.journal())
    return info


def _recover(npm):
    return update.recover_npm_install(runtime.journal(), runner=npm.run)


@pytest.mark.parametrize("mode", ["package_gone", "scope_gone", "node_modules_gone"])
def test_boot_restores_the_safety_copy_when_the_install_was_killed_halfway(npm, mode):
    _crash(npm)
    kill_install(npm.prefix, mode)
    assert _recover(npm) == "restored"
    assert _version(npm) == "0.174.0" and (npm.prefix / "bin" / "codex").resolve().is_file()
    assert runtime.journal().pending_npm() is None and not list((npm.prefix / "lib").glob(".carnivore-codex-backup-*"))


@pytest.mark.parametrize("mode", ["scope_gone", "node_modules_gone"])
def test_a_failed_restore_keeps_the_journal_and_the_next_boot_tries_again(npm, mode, monkeypatch):
    _crash(npm)
    kill_install(npm.prefix, mode)
    real, failed = os.rename, []

    def flaky(src, dst, **kw):
        if not failed:
            failed.append(src)
            raise OSError("disk went away")
        return real(src, dst, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", flaky)
        assert _recover(npm) == "failed"
    assert runtime.journal().pending_npm() is not None and list((npm.prefix / "lib").glob(".carnivore-codex-backup-*"))
    assert _recover(npm) == "restored", "the second boot tries again while the backup still exists"
    assert _version(npm) == "0.174.0" and runtime.journal().pending_npm() is None


def test_recovery_needs_only_the_journal_never_the_link(npm):
    _crash(npm)
    kill_install(npm.prefix, "node_modules_gone")
    assert describe(str(npm.link)).kind != K.KIND_NPM, "the link is gone: describe() can no longer see an npm install"
    assert _recover(npm) == "restored" and (npm.prefix / "bin" / "codex").is_symlink()


def test_boot_finishes_cleanly_when_the_live_install_proves_good(npm):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    (npm.prefix / "bin" / "codex").unlink()
    assert _recover(npm) == "finished"
    assert _version(npm) == "0.175.0" and (npm.prefix / "bin" / "codex").is_symlink()
    assert runtime.journal().pending_npm() is None
    assert len(list((npm.prefix / "lib").glob(".carnivore-codex-backup-*"))) == 1, "the newest safety copy is kept, as after an update"


def test_boot_with_no_working_codex_and_a_bad_copy_raises_one_alert_with_the_command(npm, db):
    _crash(npm)
    import shutil
    shutil.rmtree(npm.prefix / "lib/node_modules/@openai/codex")
    npm.run.codesign_fails = lambda argv: "broken"
    assert _recover(npm) == "lost"
    [alert] = [a for a in service.list_view(db, include_closed=False, limit=20)["alerts"] if a["key"].startswith(K.NPM_RESTORE_KEY_PREFIX)]
    assert alert["params"]["command"] == f"npm install -g --prefix {npm.prefix} @openai/codex@0.174.0"


def test_nothing_pending_is_nothing_to_do_and_a_wrong_shaped_journal_is_dropped(npm, tmp_path):
    assert _recover(npm) is None
    path = tmp_path / "s.json"
    path.write_text('{"npm": {"package_root": 5}}')
    assert RepairState(path).pending_npm() is None



import subprocess

from src.core.codex_helpers import repair


def test_boot_recovery_takes_the_repair_lock_and_leaves_the_journal_when_it_is_held(npm):
    info = _crash(npm)
    with repair.repair_lock(info.lock_anchor) as held:
        assert held and _recover(npm) == "busy"
    assert runtime.journal().pending_npm() is not None
    assert _recover(npm) == "finished"


def test_a_running_npm_child_keeps_the_journal_alone_and_a_dead_or_reused_pid_does_not(npm):
    _crash(npm)
    npm_recovery.note_child(runtime.journal(), os.getpid())
    entry = runtime.journal().pending_npm()
    assert entry["child_pid"] == str(os.getpid()) and entry["child_started"]
    assert _recover(npm) == "busy" and runtime.journal().pending_npm() is not None
    done = subprocess.Popen(["/usr/bin/true"])
    done.wait()
    runtime.journal().begin_npm({**entry, "child_pid": str(done.pid)})
    assert _recover(npm) == "finished"
    npm_recovery.note_child(runtime.journal(), os.getpid())


def test_the_live_install_journals_the_npm_childs_pid_and_start_time(npm):
    seen = []
    npm.run.on_live_install = lambda: seen.append(runtime.journal().pending_npm())
    assert _upgrade(npm).outcome == update.UPDATED
    [entry] = seen
    assert entry["child_pid"] == str(os.getpid()) and entry["child_started"]


def test_a_live_install_that_is_not_damaged_is_kept_whatever_version_it_is(npm):
    _crash(npm)
    make_npm(npm.prefix, "0.176.0")
    assert _recover(npm) == "finished" and _version(npm) == "0.176.0"
    assert runtime.journal().pending_npm() is None


@pytest.mark.parametrize("damage", ["host_missing", "bad_signature"])
def test_only_a_damaged_live_install_is_replaced_by_the_safety_copy(npm, damage):
    info = _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    live = describe(str(npm.link))
    if damage == "host_missing":
        (live.native_dir / K.HOST_NAME).unlink()
    else:
        npm.run.codesign_fails = lambda argv: "bad" if b"0.175.0" in Path(argv[-1]).read_bytes() else None
    assert _recover(npm) == "restored" and _version(npm) == "0.174.0"


def test_a_repair_that_did_not_help_says_so_and_never_claims_the_original_could_not_be_put_back(npm, db):
    calls = []

    def prober(host):
        calls.append(host)
        return HandshakeResult(K.HS_READY if len(calls) == 1 else K.HS_TIMEOUT, 5)

    npm.stage.mkdir()
    result = npm_update.repair_install(str(npm.link), runner=npm.run, prober=prober, reader=NO_FLAG, start_prober=lambda p: False,
                                       stage_root=str(npm.stage), journal=runtime.journal())
    assert result.outcome == K.REPAIR_FAILED and "did not help" in result.detail and "could NOT" not in result.detail
    assert len(calls) == 2, "the restored original is not re-proved with the handshake"
    assert not [a for a in service.list_view(db, include_closed=False, limit=20)["alerts"] if a["key"].startswith(K.NPM_RESTORE_KEY_PREFIX)]
    assert _version(npm) == "0.174.0"


def test_a_stale_discarded_folder_does_not_stop_a_second_restore(npm):
    info = _crash(npm)
    import shutil
    backup = next((npm.prefix / "lib").glob(".carnivore-codex-backup-*"))
    (backup / "discarded-package").mkdir()
    (backup / "discarded-package" / "old").write_text("from an earlier try")
    shutil.rmtree(npm.prefix / "lib/node_modules/@openai/codex/bin")
    (npm.prefix / "lib/node_modules/@openai/codex/package.json").unlink()
    assert _recover(npm) == "restored" and _version(npm) == "0.174.0"


def test_recovery_runs_in_the_first_check_pass_not_at_boot_and_a_busy_answer_is_retried(npm, monkeypatch):
    answers, order = ["busy", "restored"], []

    def recover(journal, **_kw):
        order.append("recover")
        if answers.pop(0) == "restored":
            journal.end_npm()

    monkeypatch.setattr(update, "recover_npm_install", recover)
    info = describe(str(npm.link))
    (npm.prefix / "bin" / "codex").unlink()
    runtime.install(lambda: None, lambda _b: None, clock=lambda: 0.0, checker=lambda i, v: order.append("check"))
    runtime.journal().begin_npm(npm_safety.Snapshot(npm.prefix / "lib" / "copy", info.package_root, None, npm.link, "x", "0.174.0",
                                                    "0.175.0").to_entry())
    assert order == [], "arming the check (the boot path) runs no recovery"
    for _ in range(4):
        runtime.check_now()
    assert order == ["recover", "recover"], "tried again after busy, then done"



from src.core.codex_helpers.update import BrewRun  # noqa: E402


@pytest.mark.parametrize("unknown", [BrewRun(-1, "", "", timed_out=True), BrewRun(127, "", "no such file"), BrewRun(-9, "", "")],
                         ids=["timeout", "cannot_run", "killed"])
def test_a_codesign_that_cannot_answer_is_unknown_never_damage(npm, db, unknown):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    npm.run.codesign_fails = lambda argv: None
    inner, notarized = npm.run, []

    def runner(argv, timeout, env):
        notarized.append("--check-notarization" in argv)
        return unknown if argv[0] == K.CODESIGN_PATH else inner(argv, timeout, env)

    at = time.time()
    for passes in (1, 2):
        at += K.RECOVERY_UNKNOWN_GAP_SECONDS
        assert update.recover_npm_install(runtime.journal(), runner=runner, now=lambda: at) == "unknown"
        assert runtime.journal().pending_npm() is not None and _version(npm) == "0.175.0"
    at += K.RECOVERY_UNKNOWN_GAP_SECONDS
    assert update.recover_npm_install(runtime.journal(), runner=runner, now=lambda: at) == "finished", "after 3 unknown passes: keep live, end the journal"
    assert runtime.journal().pending_npm() is None and _version(npm) == "0.175.0"
    assert not any(notarized), "recovery asks only the strict signature question; notarization can need the network"
    assert not [a for a in service.list_view(db, include_closed=False, limit=20)["alerts"] if a["key"].startswith(K.NPM_RESTORE_KEY_PREFIX)]


def test_a_codesign_that_finished_and_refused_is_damage(npm):
    _crash(npm)
    make_npm(npm.prefix, "0.175.0")
    npm.run.codesign_fails = lambda argv: "bad" if b"0.175.0" in Path(argv[-1]).read_bytes() else None
    assert _recover(npm) == "restored" and _version(npm) == "0.174.0"


def _two_servers(npm, tmp_path):
    runtime.install(lambda: str(npm.link), lambda _b: None, clock=lambda: 0.0, state_path=tmp_path / "shared.json",
                    checker=lambda i, v: None)
    return RepairState(tmp_path / "shared.json")


def test_a_journal_settled_by_another_server_before_the_lock_is_not_acted_on(npm, tmp_path, monkeypatch):
    other = _two_servers(npm, tmp_path)
    _crash(npm)
    real = repair.repair_lock

    def lock_after_other_settled(anchor):
        other.refresh_npm()
        other.end_npm()
        return real(anchor)

    monkeypatch.setattr(repair, "repair_lock", lock_after_other_settled)
    import shutil
    shutil.rmtree(npm.prefix / "lib/node_modules/@openai/codex")
    assert _recover(npm) is None
    assert not (npm.prefix / "lib/node_modules/@openai/codex").exists()


def test_a_journal_replaced_by_another_server_before_the_lock_is_left_for_a_later_pass(npm, tmp_path, monkeypatch):
    other = _two_servers(npm, tmp_path)
    _crash(npm)
    real = repair.repair_lock

    def lock_after_other_replaced(anchor):
        other.refresh_npm()
        other.begin_npm({**other.pending_npm(), "target": "0.176.0"})
        return real(anchor)

    monkeypatch.setattr(repair, "repair_lock", lock_after_other_replaced)
    assert _recover(npm) == "busy" and runtime.journal().pending_npm()["target"] == "0.176.0"


def test_finishing_a_recovery_keeps_its_own_backup_the_newest_and_prunes_the_older_ones(npm):
    lib = npm.prefix / "lib"
    for stamp in ("20260101-000000Z", "20260102-000000Z"):
        (lib / f".carnivore-codex-backup-{stamp}").mkdir()
    _crash(npm)
    own = runtime.journal().pending_npm()["backup"]
    make_npm(npm.prefix, "0.175.0")
    assert _recover(npm) == "finished"
    assert [str(p) for p in lib.glob(".carnivore-codex-backup-*")] == [own]



def test_an_unwritable_lib_folder_makes_the_install_not_applicable(npm):
    lib = npm.prefix / "lib"
    os.chmod(lib, 0o555)
    try:
        reason = install_kind.unavailable_reason(describe(str(npm.link)))
    finally:
        os.chmod(lib, 0o755)
    assert reason and "not writable" in reason


def test_a_launch_never_runs_the_pending_recovery_but_the_background_pass_does(npm, monkeypatch):
    calls = []
    monkeypatch.setattr(update, "recover_npm_install", lambda journal, **kw: calls.append(1) or "restored")
    runtime.install(lambda: str(npm.link), lambda _b: "0.174.0", clock=lambda: 0.0,
                    checker=lambda i, v: HelperCheck(identity=i, binary=i[0], version=v, verdict=K.OK, helpers=[],
                                                     handshake=HandshakeResult(K.HS_READY, 5)))
    _crash(npm)
    runtime.before_launch()
    assert calls == []
    runtime.check_now()
    assert calls == [1]


def test_when_ps_cannot_tell_the_child_counts_as_alive_for_fifteen_minutes_then_as_gone():
    def broken_ps(_pid):
        raise npm_recovery.PsFailed("ps timed out")

    entry = {"child_pid": "4242", "child_started": "", "at": "1000.0"}
    assert npm_recovery.child_alive(entry, broken_ps, now=lambda: 1000.0 + 14 * 60) is True
    assert npm_recovery.child_alive(entry, broken_ps, now=lambda: 1000.0 + 16 * 60) is False
    known = {"child_pid": "4242", "child_started": "Mon Dec 10 13:00:00 2026", "at": "1000.0"}
    assert npm_recovery.child_alive(known, broken_ps, now=lambda: 1000.0 + 60) is True
    assert npm_recovery.child_alive(known, lambda p: "Mon Dec 10 13:00:00 2026", now=lambda: 9e9) is True
    assert npm_recovery.child_alive(known, lambda p: "another start", now=lambda: 1000.0) is False
    assert npm_recovery.child_alive(known, lambda p: None, now=lambda: 1000.0) is False


def test_a_ps_failure_when_recording_the_child_is_noted_as_unknown(npm, monkeypatch):
    _crash(npm)
    monkeypatch.setattr(npm_recovery, "process_start", lambda pid: (_ for _ in ()).throw(npm_recovery.PsFailed("no ps")))
    npm_recovery.note_child(runtime.journal(), 4242)
    entry = runtime.journal().pending_npm()
    assert entry["child_pid"] == "4242" and entry["child_started"] == "" and float(entry["at"]) > 0
