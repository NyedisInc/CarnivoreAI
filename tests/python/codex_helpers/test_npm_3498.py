
from __future__ import annotations

import os
import platform
import stat
from pathlib import Path

import pytest

from src.core.app_alerts import service
from src.core.codex_helpers import alerts, install_kind, npm_safety, npm_update, repair, runtime, update
from src.core.codex_helpers import constants as K
from src.core.codex_helpers.check import HelperCheck, identity_of, run_check
from src.core.codex_helpers.handshake import HandshakeResult
from src.core.codex_helpers.install_kind import describe
from src.core.codex_helpers.quarantine import HelperFlag
from tests.python.codex_helpers.fake_npm import FakeProcesses, make_npm
from tests.python.codex_helpers.test_repair import _cask
from tests.python.codex_helpers.test_repair_runtime import _alerts
from tests.python.codex_helpers.test_repeat_repair_3498 import clocked, MIN, _advance  # noqa: F401

READY = lambda _host: HandshakeResult(K.HS_READY, 5)  # noqa: E731
NO_FLAG = lambda _path: None  # noqa: E731


@pytest.fixture()
def npm(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(K, "NPM_QUIET_SECONDS", 0.0)
    prefix = tmp_path / "prefix"
    link = make_npm(prefix, "0.174.0")
    run = FakeProcesses(prefix)
    monkeypatch.setattr(update, "_default_runner", run)
    update.reset()
    runtime.install(lambda: str(link), lambda _b: None, clock=lambda: 0.0,
                    checker=lambda i, v: HelperCheck(identity=i, binary=i[0], version=v, verdict=K.OK, helpers=[],
                                                     handshake=HandshakeResult(K.HS_READY, 5)))
    yield type("N", (), {"prefix": prefix, "link": link, "run": run, "stage": tmp_path / "stage",
                         "tmp": tmp_path})
    update.reset()
    runtime.uninstall()


def _upgrade(npm, **kw):
    npm.stage.mkdir(exist_ok=True)
    return update.upgrade(str(npm.link), runner=npm.run, prober=READY, reader=NO_FLAG, stage_root=str(npm.stage), **kw)


def _version(npm) -> str:
    import json
    return json.loads((npm.prefix / "lib/node_modules/@openai/codex/package.json").read_text())["version"]



def test_the_npm_link_resolves_to_the_package_and_its_native_folder(npm):
    info = describe(str(npm.link))
    assert info.kind == K.KIND_NPM and info.binary.endswith("@openai/codex/bin/codex.js")
    assert info.native_dir == npm.prefix / "lib/node_modules/@openai/codex/node_modules/@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin"
    assert info.bin_dir == npm.prefix / "bin" and install_kind.package_version(info) == "0.174.0"


def test_a_nested_native_package_and_a_different_architecture_are_read_from_disk(tmp_path, monkeypatch):
    link = make_npm(tmp_path / "n", "0.175.0", nested=True, platform_dir="codex-linux-x64", triple="x86_64-unknown-linux-musl")
    assert describe(str(link)).native_dir == (tmp_path / "n/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64"
                                              "/vendor/x86_64-unknown-linux-musl/bin")
    beside = make_npm(tmp_path / "s", "0.175.0", nested=False)
    assert describe(str(beside)).native_dir == tmp_path / "s/lib/node_modules/@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin"
    both = make_npm(tmp_path / "b", "0.175.0", nested=False)
    make_npm(tmp_path / "b", "0.175.0", nested=False, platform_dir="codex-darwin-x64", triple="x86_64-apple-darwin")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    assert "x64" in str(describe(str(both)).native_dir)
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    assert "arm64" in str(describe(str(both)).native_dir)


def test_a_cask_and_any_other_install_keep_their_kind(tmp_path):
    cask = _cask(tmp_path)
    assert describe(str(cask)).kind == K.KIND_CASK and describe(str(cask)).native_dir == cask.parent
    plain = tmp_path / "plain" / "codex"
    plain.parent.mkdir()
    plain.write_text("x")
    assert describe(str(plain)).kind == K.KIND_OTHER and describe(None).kind == K.KIND_OTHER


def test_the_check_reads_the_flags_and_the_host_in_the_native_folder_not_the_link_folder(npm):
    found = run_check(identity_of(str(npm.link)), "0.174.0", reader=lambda p: "0381;6afe2b09;;x", prober=READY)
    assert [h.name for h in found.helpers] == ["codex", K.HOST_NAME]
    assert found.verdict == K.OK and found.approval_pending == ["codex", K.HOST_NAME]
    assert found.handshake.outcome == K.HS_READY



def test_status_asks_npm_view_once_an_hour_and_compares_with_the_installed_version(npm):
    first = update.status(str(npm.link), runner=npm.run)
    again = update.status(str(npm.link), runner=npm.run)
    assert (first.applicable, first.update_available, first.installed, first.latest) == (True, True, "0.174.0", "0.175.0")
    assert again == first and len(npm.run.calls) == 1
    assert npm.run.calls[0][1:] == ["view", "@openai/codex", "version"]
    npm.run.view = "0.174.0"
    update.reset()
    assert update.status(str(npm.link), runner=npm.run).update_available is False


def test_an_npm_prefix_the_account_cannot_write_is_not_applicable_with_the_reason(npm):
    os.chmod(npm.prefix / "lib/node_modules", stat.S_IRUSR | stat.S_IXUSR)
    try:
        found = update.status(str(npm.link), runner=npm.run)
    finally:
        os.chmod(npm.prefix / "lib/node_modules", 0o755)
    assert found.applicable is False and "not writable" in found.error and "sudo" in found.error and npm.run.calls == []


def test_the_update_stages_proves_then_installs_and_proves_the_live_files(npm):
    result = _upgrade(npm)
    assert (result.outcome, result.old_version, result.new_version) == (update.UPDATED, "0.174.0", "0.175.0")
    installs = npm.run.installs()
    flags = ("--ignore-scripts", "--no-audit", "--no-fund")
    assert all(all(f in i for f in flags) for i in installs)
    assert installs[0][installs[0].index("--prefix") + 1].startswith(str(npm.stage))
    assert installs[1][installs[1].index("--prefix") + 1] == str(npm.prefix), "the resolved live prefix, so ~/.npmrc cannot redirect"
    assert all(i[-1] == "@openai/codex@0.175.0" for i in installs)
    assert _version(npm) == "0.175.0" and list(npm.stage.iterdir()) == [], "the staging folder is removed"
    strict = [c for c in npm.run.calls if c[0] == K.CODESIGN_PATH and "--strict" in " ".join(c)]
    notarized = [c for c in npm.run.calls if c[0] == K.CODESIGN_PATH and "--check-notarization" in c]
    assert len(strict) == len(notarized) == 8
    assert all(any(a == f"-R={K.CODESIGN_TEAM_REQUIREMENT}" for a in c) and K.OPENAI_TEAM_ID in " ".join(c) for c in strict)
    assert any(a == "-R=notarized" for a in notarized[0])


@pytest.mark.parametrize("what", ["signature", "notarization", "quarantine", "version", "handshake"])
def test_a_staged_copy_that_fails_any_proof_leaves_the_live_install_untouched(npm, what):
    run, flag, prober = npm.run, NO_FLAG, READY
    if what == "signature":
        run.codesign_fails = lambda argv: "not signed" if "--strict" in " ".join(argv) and K.HOST_NAME in argv[-1] else None
    if what == "notarization":
        run.codesign_fails = lambda argv: "no ticket" if "--check-notarization" in argv else None
    if what == "version":
        run.version_says = "0.999.0"
    npm.stage.mkdir()
    reader = (lambda p: "0381;x") if what == "quarantine" else NO_FLAG
    handshake = (lambda h: HandshakeResult(K.HS_TIMEOUT, 5000)) if what == "handshake" else READY
    result = update.upgrade(str(npm.link), runner=run, prober=handshake, reader=reader, stage_root=str(npm.stage))
    assert result.outcome == update.FAILED and "nothing was changed" in result.detail
    assert _version(npm) == "0.174.0" and len(run.installs()) == 1
    assert list(npm.stage.iterdir()) == []
    assert {"signature": "not signed", "notarization": "no ticket", "quarantine": "quarantine",
            "version": "0.175.0", "handshake": "did not answer"}[what] in result.detail


def test_a_live_install_that_arrives_broken_is_restored_from_the_safety_copy_offline(npm):
    live = str(npm.prefix / "lib")
    npm.run.codesign_fails = lambda argv: "broken" if argv[-1].startswith(live) and b"0.175.0" in Path(argv[-1]).read_bytes() else None
    before = (npm.prefix / "lib/node_modules/@openai/codex/package.json").stat().st_ino
    result = _upgrade(npm)
    assert result.outcome == update.FAILED and "put back from the safety copy" in result.detail
    assert len(npm.run.installs()) == 2, "no third install: the previous version came back by rename, not from the network"
    assert _version(npm) == "0.174.0"
    assert (npm.prefix / "lib/node_modules/@openai/codex/package.json").stat().st_ino != before
    assert not list((npm.prefix / "lib").glob(".carnivore-codex-backup-*")), "the used safety copy is gone"
    assert runtime.journal().pending_npm() is None


@pytest.mark.parametrize("mode", ["package_gone", "native_gone", "scope_gone", "node_modules_gone", "link_gone", "raises"])
def test_an_install_killed_halfway_is_restored_from_the_safety_copy(npm, mode):
    npm.run.die_mid_install = mode
    result = _upgrade(npm)
    assert result.outcome == update.FAILED and result.old_version == "0.174.0"
    assert _version(npm) == "0.174.0"
    assert (npm.prefix / "bin" / "codex").is_symlink() and (npm.prefix / "bin" / "codex").resolve().is_file()
    assert describe(str(npm.link)).native_dir is not None
    assert runtime.journal().pending_npm() is None and not list((npm.prefix / "lib").glob(".carnivore-codex-backup-*"))


def test_when_even_the_restore_fails_one_alert_names_the_exact_command(npm, monkeypatch):
    npm.run.die_mid_install = "package_gone"
    monkeypatch.setattr(npm_safety, "restore", lambda snap, journal, damaged: False)
    result = _upgrade(npm)
    assert "could NOT be put back" in result.detail and f"npm install -g --prefix {npm.prefix} @openai/codex@0.174.0" in result.detail


def test_a_good_install_keeps_only_the_newest_safety_copy(npm):
    (npm.prefix / "lib" / ".carnivore-codex-backup-20260101-000000Z").mkdir()
    (npm.prefix / "lib" / ".carnivore-codex-backup-notastamp").mkdir()
    result = _upgrade(npm)
    assert result.outcome == update.UPDATED
    kept = sorted(p.name for p in (npm.prefix / "lib").glob(".carnivore-codex-backup-*"))
    assert len(kept) == 2 and ".carnivore-codex-backup-notastamp" in kept and ".carnivore-codex-backup-20260101-000000Z" not in kept
    assert runtime.journal().pending_npm() is None


def test_npm_runs_with_a_small_environment_and_never_sudo(npm):
    _upgrade(npm)
    assert not any("sudo" in " ".join(c) for c in npm.run.calls)
    for env in npm.run.envs:
        assert set(env) == {"PATH", "HOME", *dict(K.NPM_ENV)} and env["PATH"].startswith(str(npm.prefix / "bin") + ":")


def test_nothing_to_install_when_already_newest(npm):
    npm.run.view = "0.174.0"
    result = _upgrade(npm)
    assert result.outcome == update.CURRENT and npm.run.installs() == []



def test_an_npm_host_that_froze_is_repaired_by_a_proven_reinstall_of_the_same_version(clocked, npm):
    npm.stage.mkdir()
    verdicts = [K.HOST_FAILED, K.OK, K.HOST_FAILED]
    state = {"i": 0}

    def checker(identity, version):
        verdict = verdicts[min(state["i"], len(verdicts) - 1)]
        state["i"] += 1
        return HelperCheck(identity=identity, binary=identity[0], version=version, verdict=verdict, helpers=[],
                           handshake=HandshakeResult(K.HS_READY if verdict == K.OK else K.HS_TIMEOUT, 5))

    attempts = []

    def repairer(binary):
        attempts.append(binary)
        return npm_update.repair_install(binary, runner=npm.run, prober=READY, reader=NO_FLAG,
                                         start_prober=lambda p: False, stage_root=str(npm.stage))

    runtime.install(lambda: str(npm.link), lambda _b: None, checker=checker, repairer=repairer, clock=lambda: clocked.now[0],
                    state_path=clocked.state)
    first = runtime.check_now()
    assert first.verdict == K.OK and first.repair.outcome == K.REPAIR_REPAIRED
    assert npm.run.installs()[-1][-1] == "@openai/codex@0.174.0" and _version(npm) == "0.174.0"
    _advance(clocked, 10 * MIN)
    again = runtime.check_now()
    assert len(attempts) == 1 and again.repair.did_not_hold is True, "the same bounded policy applies"


def test_the_npm_repair_skips_when_every_program_still_answers_and_a_failed_proof_changes_nothing(npm):
    skipped = npm_update.repair_install(str(npm.link), runner=npm.run, start_prober=lambda p: True)
    assert skipped.outcome == K.REPAIR_SKIPPED and npm.run.installs() == []
    npm.run.version_says = "0.0.1"
    npm.stage.mkdir()
    failed = npm_update.repair_install(str(npm.link), runner=npm.run, prober=READY, reader=NO_FLAG,
                                       start_prober=lambda p: False, stage_root=str(npm.stage))
    assert (failed.outcome, failed.step) == (K.REPAIR_FAILED, K.STEP_PROBE) and len(npm.run.installs()) == 1


def test_a_cask_still_goes_down_the_cask_repair_and_other_installs_get_nothing(tmp_path, monkeypatch):
    cask = _cask(tmp_path)
    seen = []
    monkeypatch.setattr(repair, "repair_install", lambda binary, **kw: seen.append(binary) or repair.RepairResult(K.REPAIR_SKIPPED))
    runtime._repair_by_kind(str(cask), journal=None)  # noqa: SLF001
    assert seen == [str(os.path.realpath(cask))]
    plain = tmp_path / "plain" / "codex"
    plain.parent.mkdir()
    plain.write_text("x")
    assert npm_update.repair_install(str(plain), runner=lambda *a: None).outcome == K.REPAIR_NOT_CASK


def test_an_npm_repair_failure_has_its_own_alert_text_with_the_npm_command(npm):
    check = HelperCheck(identity=(str(npm.link), 1, 1), binary=install_kind.describe(str(npm.link)).binary, version="0.174.0",
                        verdict=K.HOST_FAILED, helpers=[], handshake=HandshakeResult(K.HS_TIMEOUT, 5),
                        repair=repair.RepairResult(K.REPAIR_FAILED, step=K.STEP_PROBE), kind=K.KIND_NPM)
    assert alerts.detail_key_for(check) == K.NPM_FAILED_DETAIL_KEY
    assert alerts.params_for(check)["update_command"] == "npm install -g @openai/codex@latest"



def test_the_cask_approval_text_gains_the_npm_line_and_the_new_text_is_plain():
    from src.core.notifications.catalog_lines import read_prefixed

    lines = read_prefixed(("app_alert.self_check.codex_helpers.", "app_alert.self_check.codex_approval."))
    for key in (K.DETAIL_KEYS[K.BLOCKED], K.APPROVAL_DETAIL_KEY):
        assert lines[key].endswith("installing codex with npm avoids this question.")
    text = lines[K.NPM_FAILED_DETAIL_KEY]
    assert text == text.lower() and "npm install -g @openai/codex@{version}" in text and "{step}" in text
