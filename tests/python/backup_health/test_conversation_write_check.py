
from __future__ import annotations

import errno
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional

import pytest

import src.config  # noqa: F401
from src.core.attention.evidence import (
    REASON_SUBAGENTS, REASON_TOOL, STATE_BUSY, STATE_DONE_IDLE, REASON_TURN_ENDED, TIER_REGISTRY, AttentionVerdict,
)
from src.core.attention.registry_record import REG_ABSENT, REG_BUSY, REG_OK
from src.core.backup_health import checks, write_check, write_probe
from src.core.backup_health import constants as K

NOW = 2_000_000_000.0
MIN = 60.0


def _verdict(state: str, reason: str) -> AttentionVerdict:
    return AttentionVerdict(state, reason, TIER_REGISTRY)


def _obs(*, state: str = STATE_BUSY, reason: str = REASON_TOOL, since_minutes: Optional[float] = 30.0,
         uuid: str = "11111111-1111-1111-1111-111111111111", reg_verdict: str = REG_OK, stale: bool = False):
    stamp = None if since_minutes is None else datetime.fromtimestamp(NOW - since_minutes * MIN, tz=timezone.utc)
    registry = SimpleNamespace(verdict=reg_verdict, status=REG_BUSY, session_uuid=uuid, status_updated_at=stamp)
    evidence = SimpleNamespace(registry=registry, agent_family="claude", identity=SimpleNamespace(tmux_name="t", conversation_uuid=uuid))
    return SimpleNamespace(verdict=_verdict(state, reason), evidence=evidence, stale=stale)


def _app(observations: Dict[str, SimpleNamespace], names: Optional[Dict[str, str]] = None):
    names = names or {sid: f"name-{sid}" for sid in observations}
    watcher = SimpleNamespace(observed_session_ids=lambda: list(observations), observation_for=lambda sid: observations.get(sid))
    registry = SimpleNamespace(get_session=lambda sid: SimpleNamespace(tmux_session=names[sid]))
    return SimpleNamespace(attention_watcher=watcher, services=SimpleNamespace(registry=registry),
                           session_manager=SimpleNamespace(tmux_socket_name=lambda: "testsock"))


def _file(tmp_path: Path, uuid: str, age_minutes: float) -> Path:
    path = tmp_path / "projects" / "slug" / f"{uuid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")
    os.utime(path, (NOW - age_minutes * MIN,) * 2)
    return path


def _ok_probe(*_a, **_k):
    return write_probe.ProbeResult(write_probe.PROBE_OK)


def _run(app, tmp_path: Path, files: Optional[Dict[str, List[Path]]] = None, probe=_ok_probe):
    found = files or {}
    return write_check.check_conversation_write(app, NOW, projects_root=tmp_path / "projects",
                                                find_files=lambda uuid: found.get(uuid, []), probe=probe)


def test_working_session_with_old_file_goes_red(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    verdict = _run(_app({"s1": _obs(uuid=uuid)}, {"s1": "Alpha"}), tmp_path, {uuid: [_file(tmp_path, uuid, 20)]})
    assert verdict.state == checks.FIRING and verdict.key == K.KEY_CONVERSATION_NOT_SAVED
    assert verdict.title_key == K.TITLE_CONVERSATION_STALLED and verdict.detail_key == K.DETAIL_CONVERSATION_STALLED
    assert verdict.params["sessions"] == "Alpha" and verdict.params["count"] == 1


def test_working_subagent_session_counts_as_working(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    verdict = _run(_app({"s1": _obs(reason=REASON_SUBAGENTS, uuid=uuid)}), tmp_path, {uuid: [_file(tmp_path, uuid, 20)]})
    assert verdict.state == checks.FIRING


def test_idle_session_with_old_file_stays_green(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    obs = _obs(state=STATE_DONE_IDLE, reason=REASON_TURN_ENDED, uuid=uuid)
    assert _run(_app({"s1": obs}), tmp_path, {uuid: [_file(tmp_path, uuid, 600)]}).state == checks.OK


def test_working_session_with_fresh_file_stays_green(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    assert _run(_app({"s1": _obs(uuid=uuid)}), tmp_path, {uuid: [_file(tmp_path, uuid, 2)]}).state == checks.OK


def test_working_for_under_fifteen_minutes_stays_green(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    obs = _obs(since_minutes=10, uuid=uuid)
    assert _run(_app({"s1": obs}), tmp_path, {uuid: [_file(tmp_path, uuid, 90)]}).state == checks.OK


def test_unknown_working_since_stays_green(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    assert _run(_app({"s1": _obs(since_minutes=None, uuid=uuid)}), tmp_path, {uuid: [_file(tmp_path, uuid, 90)]}).state == checks.OK


def test_stale_or_unreadable_registry_is_never_stalled(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    files = {uuid: [_file(tmp_path, uuid, 90)]}
    assert _run(_app({"s1": _obs(stale=True, uuid=uuid)}), tmp_path, files).state == checks.OK
    assert _run(_app({"s1": _obs(reg_verdict=REG_ABSENT, uuid=uuid)}), tmp_path, files).state == checks.OK


def test_subagent_file_written_recently_keeps_session_green(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    main = _file(tmp_path, uuid, 90)
    sub = main.with_suffix("") / "subagents" / "agent-1.jsonl"
    sub.parent.mkdir(parents=True)
    sub.write_text("{}\n")
    os.utime(sub, (NOW - 1 * MIN,) * 2)
    assert _run(_app({"s1": _obs(reason=REASON_SUBAGENTS, uuid=uuid)}), tmp_path, {uuid: [main]}).state == checks.OK


def test_no_conversation_file_is_reported_only_after_fifteen_minutes_working(tmp_path):
    long_run = _run(_app({"s1": _obs(since_minutes=30)}, {"s1": "Alpha"}), tmp_path)
    assert long_run.state == checks.FIRING and long_run.detail_key == K.DETAIL_CONVERSATION_MISSING
    assert long_run.params["missing"] == "Alpha"
    assert _run(_app({"s1": _obs(since_minutes=5)}), tmp_path).state == checks.OK


def test_names_are_capped_with_and_n_more(tmp_path):
    obs = {f"s{i}": _obs(uuid=f"0000000{i}-1111-1111-1111-111111111111") for i in range(5)}
    names = {f"s{i}": f"n{i}" for i in range(5)}
    files = {o.evidence.registry.session_uuid: [_file(tmp_path, o.evidence.registry.session_uuid, 40)] for o in obs.values()}
    verdict = _run(_app(obs, names), tmp_path, files)
    assert verdict.params["count"] == 5
    assert verdict.params["sessions"].startswith("n0, n1, n2") and verdict.params["sessions"].endswith("and 2 more")


def test_failed_probe_goes_red_even_with_no_stalled_session(tmp_path):
    verdict = _run(_app({}), tmp_path, probe=lambda *a, **k: write_probe.ProbeResult(write_probe.PROBE_FAILED, "operation not permitted"))
    assert verdict.state == checks.FIRING and verdict.title_key == K.TITLE_CONVERSATION_PROBE
    assert verdict.detail_key == K.DETAIL_CONVERSATION_PROBE and verdict.severity == "error"


def test_failed_probe_names_the_stalled_sessions_too(tmp_path):
    uuid = "11111111-1111-1111-1111-111111111111"
    verdict = _run(_app({"s1": _obs(uuid=uuid)}, {"s1": "Alpha"}), tmp_path, {uuid: [_file(tmp_path, uuid, 40)]},
                   probe=lambda *a, **k: write_probe.ProbeResult(write_probe.PROBE_FAILED, "x"))
    assert verdict.detail_key == K.DETAIL_CONVERSATION_PROBE_STALLED and verdict.params["sessions"] == "Alpha"


def test_unknown_probe_and_nothing_stalled_changes_nothing(tmp_path):
    verdict = _run(_app({}), tmp_path, probe=lambda *a, **k: write_probe.ProbeResult(write_probe.PROBE_UNKNOWN, "no tmux server"))
    assert verdict.state == checks.UNKNOWN


def test_no_app_state_means_the_check_is_off(tmp_path):
    assert write_check.check_conversation_write(None, NOW, projects_root=tmp_path) is None



def _tmux_stand_in(seen: list, shell: str = "/bin/sh", before: str = ""):
    def run(argv, **kwargs):
        seen.append(argv)
        line, on_success, on_failure = argv[-3:]
        done = subprocess.run([shell, "-c", before + line.replace("##", "#")], **kwargs)
        branch = on_success if done.returncode == 0 else on_failure
        return subprocess.CompletedProcess(argv, 0, stdout=branch.removeprefix("display-message -p ") + "\n", stderr="")
    return run


SHELLS = [s for s in ("/bin/sh", "/bin/dash") if os.path.exists(s)]


@pytest.mark.parametrize("shell", SHELLS)
def test_probe_runs_inside_the_tmux_tree_and_reads_its_answer(tmp_path, shell):
    seen: list = []
    result = write_probe.run_probe(tmp_path, "sock", tmux_path="/bin/tmux", runner=_tmux_stand_in(seen, shell))
    assert result.state == write_probe.PROBE_OK
    assert seen[0][:4] == ["/bin/tmux", "-L", "sock", "if-shell"]
    assert not list((tmp_path / K.PROBE_DIRNAME).glob("*"))


@pytest.mark.parametrize("shell", SHELLS)
def test_a_refused_write_under_tmux_is_a_failure(tmp_path, shell):
    folder = tmp_path / K.PROBE_DIRNAME
    folder.mkdir()
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("running as a user that ignores permissions")
        assert write_probe.run_probe(tmp_path, "sock", tmux_path="/bin/tmux", runner=_tmux_stand_in([], shell)).state == write_probe.PROBE_FAILED
    finally:
        folder.chmod(0o700)


@pytest.mark.parametrize("shell", SHELLS)
def test_a_disk_that_takes_no_more_bytes_is_a_failure(tmp_path, shell):
    full = _tmux_stand_in([], shell, before="trap '' XFSZ; ulimit -f 0; ")
    assert write_probe.run_probe(tmp_path, "sock", tmux_path="/bin/tmux", runner=full).state == write_probe.PROBE_FAILED
    assert not list((tmp_path / K.PROBE_DIRNAME).glob("*"))


def test_the_answer_needs_no_temp_folder(tmp_path, monkeypatch):
    def no_space(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(tempfile, "mkdtemp", no_space)
    monkeypatch.setattr(tempfile, "mkstemp", no_space)
    assert write_probe.run_probe(tmp_path, "sock", tmux_path="/bin/tmux", runner=_tmux_stand_in([])).state == write_probe.PROBE_OK
    full = _tmux_stand_in([], before="trap '' XFSZ; ulimit -f 0; ")
    assert write_probe.run_probe(tmp_path, "sock", tmux_path="/bin/tmux", runner=full).state == write_probe.PROBE_FAILED


def test_a_dead_tmux_is_unknown(tmp_path):
    def no_server(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="no server running")

    assert write_probe.run_probe(tmp_path, "sock", tmux_path="/bin/tmux", runner=no_server).state == write_probe.PROBE_UNKNOWN


def test_probe_from_the_server_process_when_there_is_no_tmux(tmp_path):
    assert write_probe.run_probe(tmp_path, "sock", tmux_path=None).state == write_probe.PROBE_OK


def test_probe_refused_folder_is_a_failure(tmp_path):
    root = tmp_path / "ro"
    root.mkdir()
    root.chmod(0o500)
    try:
        if os.access(root, os.W_OK):
            pytest.skip("running as a user that ignores permissions")
        assert write_probe.run_probe(root, None, tmux_path=None).state == write_probe.PROBE_FAILED
    finally:
        root.chmod(0o700)


def test_probe_missing_projects_folder_is_unknown(tmp_path):
    assert write_probe.run_probe(tmp_path / "nope", None, tmux_path=None).state == write_probe.PROBE_UNKNOWN


def test_probe_through_a_real_tmux_on_a_throwaway_socket(tmp_path):
    from src.core.tmux_discovery import resolve_tmux_path

    tmux = resolve_tmux_path()
    if tmux is None:
        pytest.skip("no tmux")
    from tests.socket_guard import TEST_SOCKET_NAME as sock
    base = [tmux, "-L", sock, "-f", "/dev/null"]
    subprocess.run([*base, "new-session", "-d", "-s", "p", "sleep 60"], check=True, timeout=20, env={**os.environ, "TMUX": ""})
    try:
        assert write_probe.run_probe(tmp_path, sock, tmux_path=tmux).state == write_probe.PROBE_OK
        folder = tmp_path / K.PROBE_DIRNAME
        folder.chmod(0o500)
        if not os.access(folder, os.W_OK):
            assert write_probe.run_probe(tmp_path, sock, tmux_path=tmux).state == write_probe.PROBE_FAILED
        in_mode = subprocess.run([*base, "display-message", "-p", "-t", "p", "#{pane_in_mode}"], capture_output=True, text=True, timeout=20, check=True)
        assert in_mode.stdout.strip() == "0", "the probe drew over a live pane"
    finally:
        (tmp_path / K.PROBE_DIRNAME).chmod(0o700)
        subprocess.run([*base, "kill-server"], timeout=20, check=False)



def test_runner_raises_then_resolves_the_alert(tmp_path, monkeypatch):
    from src.core.app_alerts import constants as AK
    from src.core.app_alerts import service
    from src.core.backup_health import runner
    from src.core.db import db_path_for
    from src.core.db_migration import ensure_db_migrated

    state = tmp_path / "state"
    state.mkdir()
    assert ensure_db_migrated(state).status == "ok"
    db = db_path_for(state)
    service.configure(db, None)
    uuid = "11111111-1111-1111-1111-111111111111"
    path = _file(tmp_path, uuid, 40)
    monkeypatch.setattr(write_check, "_projects_root", lambda: tmp_path / "projects")
    monkeypatch.setattr(write_check, "_default_probe", _ok_probe)
    monkeypatch.setattr(write_check, "_default_find_files", lambda u: [path])

    def active():
        rows = service.list_view(db, include_closed=False, limit=100)["alerts"]
        return {r["key"] for r in rows if r["state"] == AK.STATE_ACTIVE}

    try:
        app = _app({"s1": _obs(uuid=uuid)}, {"s1": "Alpha"})
        out = runner.run_checks(state, db, now=NOW, volume=tmp_path / "none", app_state=app)
        assert out[K.KEY_CONVERSATION_NOT_SAVED] == "raised" and K.KEY_CONVERSATION_NOT_SAVED in active()
        os.utime(path, (NOW - MIN,) * 2)
        out = runner.run_checks(state, db, now=NOW, volume=tmp_path / "none", app_state=app)
        assert out[K.KEY_CONVERSATION_NOT_SAVED] == "resolved" and K.KEY_CONVERSATION_NOT_SAVED not in active()
    finally:
        service.configure(None, None)
