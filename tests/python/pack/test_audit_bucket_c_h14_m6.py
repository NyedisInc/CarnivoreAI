
from __future__ import annotations

import asyncio
import hashlib
import inspect
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from src.core.computers import mesh
from src.core.crosstalk import native_mirror, store as ct_store
from src.core.crosstalk.delivery import dispatcher
from src.core.pack.jobs import engine as job_engine, host as job_host, host_admit
from src.core.pack.machines import exchange as pack_exchange, restrictions as pack_restrictions
from src.core.pack.move import receive as move_receive
from src.core.pack.placement import explain as placement_explain, maintain as placement_maintain
from src.core.pack.reserve import throttle as pack_throttle
from src.core.pack.span import body_host
from src.core.pack.transport import blobs as pack_blobs


def test_h14_crosstalk_dispatcher_pending_wake_re_drains():
    async def run():
        disp = dispatcher.Dispatcher(SimpleNamespace())
        calls = []
        entered = asyncio.Event()
        release = asyncio.Event()

        async def fake_drain_once(key):
            calls.append(key)
            if len(calls) == 1:
                entered.set()
                await release.wait()

        disp._drain_once = fake_drain_once
        disp.wake("recv-1")
        await entered.wait()
        disp.wake("recv-1")
        assert "recv-1" in disp._pending_wake
        release.set()
        await asyncio.sleep(0.02)
        assert calls == ["recv-1", "recv-1"]
        assert "recv-1" not in disp._pending_wake
        assert "recv-1" not in disp._tasks

    asyncio.run(run())


def test_h14_native_mirror_commit_cursor_no_rewind_and_locked():
    key = "/tmp/test-mirror-h14.jsonl"
    native_mirror._committed.pop(key, None)
    native_mirror._uncommitted.discard(key)
    native_mirror._refs.pop(key, None)
    try:
        snap_500 = native_mirror._Snapshot(size=500, mtime_ns=1000, head=b"h", offset=500, signature=(1, 500, 1000, 1000), pending=())
        snap_200 = native_mirror._Snapshot(size=200, mtime_ns=900, head=b"h", offset=200, signature=(1, 200, 900, 900), pending=())
        native_mirror._commit_cursor(key, snap_500, set())
        assert native_mirror._committed[key][0] == 500
        native_mirror._commit_cursor(key, snap_200, set())
        assert native_mirror._committed[key][0] == 500
        src = inspect.getsource(native_mirror.mirror)
        assert "async with _lock:" in src and "_commit_cursor" in src
    finally:
        native_mirror._committed.pop(key, None)
        native_mirror._uncommitted.discard(key)
        native_mirror._refs.pop(key, None)


def test_h14_crosstalk_store_changed_notify_no_lost_wakeup():
    async def run():
        before = ct_store.version()
        waiter = asyncio.create_task(ct_store.changed(before, 2.0))
        await asyncio.sleep(0.01)
        ct_store._notify()
        woke = await asyncio.wait_for(waiter, timeout=1.0)
        assert woke is True
        assert ct_store.version() > before

        immediate = await asyncio.wait_for(ct_store.changed(before, 5.0), timeout=0.2)
        assert immediate is True

    asyncio.run(run())


def test_h14_pack_jobs_host_drops_admit_hold_on_post_hold_failure(tmp_path):
    jid = "job_000000000001"
    host_admit.drop(jid)
    db_path = tmp_path / "host.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE companies (id INTEGER PRIMARY KEY, uid TEXT);
        CREATE TABLE projects (id INTEGER PRIMARY KEY, uid TEXT, name TEXT, root TEXT, company_id INTEGER, archived_at TEXT, pack_state TEXT, home_install_id TEXT);
        INSERT INTO companies VALUES (1, 'co-uid-0001');
        INSERT INTO projects VALUES (1, 'proj-uid-0001', 'p', '/tmp', 1, NULL, 'here', 'peer-1');
    """)
    conn.commit()
    conn.close()

    def open_db():
        c = sqlite3.connect(str(db_path))
        c.row_factory = sqlite3.Row
        return c

    try:
        h = job_host.Host(
            state_dir=tmp_path / "state",
            jobs_root=tmp_path / "jobs",
            install_id="iid-host",
            open_db=open_db,
            admit=lambda w: None,
        )
        body = job_host.StartBody(
            job_id=jid,
            project_uid="proj-uid-0001",
            snapshot_commit="b" * 40,
            snapshot_blob_id="0" * 32,
            kind="shell",
            command="echo hi",
            caller_roots=["/tmp"],
        )
        with pytest.raises(job_host.JobError):
            asyncio.run(h.start("peer-1", body))
        assert host_admit.HOLDS.owner(jid) is None
    finally:
        host_admit.drop(jid)


def test_h14_body_host_enforces_company_uid_and_wakes_existing_at_max_agents(tmp_path, monkeypatch):
    from src.core.pack.machines import config_state

    db_path = tmp_path / "app.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE companies (id INTEGER PRIMARY KEY, uid TEXT);
        CREATE TABLE projects (id INTEGER PRIMARY KEY, uid TEXT, name TEXT, root TEXT, company_id INTEGER, pack_state TEXT);
        CREATE TABLE swarm_remote_bodies (
            home_install_id TEXT, home_agent_id INTEGER, session_row_id TEXT, torn_down_at TEXT,
            PRIMARY KEY (home_install_id, home_agent_id)
        );
        INSERT INTO companies (id, uid) VALUES (1, 'co-uid-1');
        INSERT INTO projects (id, uid, name, root, company_id, pack_state) VALUES (10, 'proj-uid-1', 'demo', '/tmp', 1, 'here');
        INSERT INTO swarm_remote_bodies VALUES ('home-1', 7, 'ses_7', NULL);
    """)
    conn.commit()
    conn.close()

    calls = []

    def fake_enforce(restr, action, *, project_uid=None, company_uid=None, live_agents=None):
        calls.append((action, project_uid, company_uid, live_agents))
        if live_agents is not None and live_agents >= 1:
            raise pack_restrictions.PackRestricted("max_agents")

    monkeypatch.setattr(body_host.db, "db_path_for", lambda sd: db_path)
    monkeypatch.setattr(config_state, "default", lambda: SimpleNamespace(restrictions=lambda: {}))
    monkeypatch.setattr(pack_restrictions, "enforce", fake_enforce)
    monkeypatch.setattr(body_host, "hosted_count", lambda: 1)
    monkeypatch.setattr(body_host.body, "caps_refusal", lambda c, d: None)

    async def stop_after_enforce(*a, **k):
        raise body_host.BodyRefused("verified_past_enforce", 418)

    monkeypatch.setattr(body_host, "_write_files", lambda *a, **k: [])
    monkeypatch.setattr(body_host, "_recreate", stop_after_enforce)

    pkt = body_host.BodyPacket(
        home_agent_id=7,
        project_uid="proj-uid-1",
        slug="scout",
        display_name="scout",
        rank="task",
        job="test",
        effort="medium",
        harness="claude",
    )
    with pytest.raises(body_host.BodyRefused) as exc_info:
        asyncio.run(body_host.host(SimpleNamespace(), "home-1", pkt))
    assert exc_info.value.code == "verified_past_enforce"
    assert calls == [(pack_restrictions.ACTION_HOST_AGENTS, "proj-uid-1", "co-uid-1", 0)]


def test_h14_move_receive_passes_company_uid_to_restrictions(tmp_path, monkeypatch):
    db_path = tmp_path / "move.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE companies (id INTEGER PRIMARY KEY, uid TEXT);
        CREATE TABLE projects (id INTEGER PRIMARY KEY, uid TEXT, root TEXT, company_id INTEGER, archived_at TEXT, pack_state TEXT);
        CREATE TABLE sessions (session_uuid TEXT, archived_at TEXT, lifecycle TEXT, claude_session_uuid TEXT);
        INSERT INTO companies VALUES (1, 'co-blocked');
        INSERT INTO projects VALUES (1, 'proj-1', '/tmp', 1, NULL, 'here');
    """)
    conn.commit()
    conn.close()

    def open_db():
        c = sqlite3.connect(str(db_path))
        c.row_factory = sqlite3.Row
        return c

    seen = []
    monkeypatch.setattr(move_receive, "check_allowed", lambda env, puid, cuid: seen.append(("allowed", puid, cuid)))

    def fake_check(rules, action, *, project_uid=None, company_uid=None, live_agents=None):
        seen.append(("restrict", project_uid, company_uid))
        return "company_blocked"

    monkeypatch.setattr(move_receive.restrict, "check", fake_check)
    monkeypatch.setattr(move_receive.restrict, "live_agents", lambda: 0)

    target = move_receive.MoveTarget(
        env=SimpleNamespace(open_db=open_db, restrictions=lambda: {}),
        launch_for=lambda *a: None,
    )
    with pytest.raises(move_receive.MigrateRefused) as exc_info:
        move_receive.check(target, "peer-1", {"project_uid": "proj-1", "mode": "copy", "working_dir_rel": ".", "session_uuid": "s1", "row": {}})
    assert exc_info.value.code == "pack_restricted"
    assert seen == [("allowed", "proj-1", "co-blocked"), ("restrict", "proj-1", "co-blocked")]


def test_h14_placement_explain_passes_company_uid_and_peer_live_agents():
    assert placement_explain._peer_live_agents({"live_agents": 3}) == 3
    assert placement_explain._peer_live_agents({"agents": {"rows": [{"id": 1}, {"id": 2}]}}) == 2
    assert placement_explain._peer_live_agents({}, hosted=4) == 4
    assert placement_explain._peer_live_agents({}) is None

    src = inspect.getsource(placement_explain.place)
    assert "company_uid=presence.company_uid" in src


def test_h14_pack_blobs_shared_per_root_lock_serializes_concurrent_puts(tmp_path):
    inbox_a = pack_blobs.Inbox(tmp_path / "inbox", max_total_bytes=128)
    inbox_b = pack_blobs.Inbox(tmp_path / "inbox", max_total_bytes=128)
    assert inbox_a._lock is inbox_b._lock

    chunk = b"x" * 64
    digest = hashlib.sha256(chunk).hexdigest()

    def upload(i):
        inbox = pack_blobs.Inbox(tmp_path / "inbox", max_total_bytes=128)
        bid = f"{i:032x}"
        try:
            inbox.put(bid, 0, chunk, digest, peer=f"peer-{i}")
            return "ok"
        except pack_blobs.BlobError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(upload, range(6)))

    assert results.count("ok") == 2
    assert results.count("inbox_quota_total") == 4


def test_h14_pack_jobs_engine_init_lock_no_here_fallback_and_preserves_est_runtime(tmp_path, monkeypatch):
    eng = job_engine.Engine(state_dir=tmp_path / "state", jobs_root=tmp_path / "jobs", install_id="iid-a")
    assert hasattr(eng, "_git_info_lock")
    assert isinstance(eng._git_info_lock, type(threading.Lock()))

    src = inspect.getsource(job_engine.Engine._propose)
    assert "est_runtime_s=est_rt" in src
    assert "not own_meets" in src
    assert "requirement_busy" in src


def test_m6_throttle_lock_guards_concurrent_held_pids_and_mutations(tmp_path):
    th = pack_throttle.Throttle(measure=lambda: None, roots=lambda: [])
    assert hasattr(th, "_lock")
    errors = []

    def mutator():
        for i in range(200):
            with th._lock:
                th.throttled.add(1000 + i)
                th.throttled.discard(1000 + i)

    def reader():
        for _ in range(200):
            try:
                _ = th.held_pids()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

    t1 = threading.Thread(target=mutator)
    t2 = threading.Thread(target=reader)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert errors == []


def test_m6_exchange_kick_from_worker_thread_schedules_on_event_loop():
    async def run():
        loop = asyncio.get_running_loop()
        ex = pack_exchange.PackMachines.__new__(pack_exchange.PackMachines)
        ex._loop = loop
        ex._kick_task = None
        ran = asyncio.Event()

        async def fake_kick_run(delay):
            ran.set()

        ex._kick_run = fake_kick_run

        t = threading.Thread(target=lambda: ex.kick(0.0))
        t.start()
        t.join()
        await asyncio.wait_for(ran.wait(), timeout=1.0)
        assert ran.is_set()

    asyncio.run(run())


def test_m6_globalsync_wiring_syncs_newly_paired_peer():
    from src.core.pack.globalsync import wiring

    src = inspect.getsource(wiring.start)
    assert "i not in records" in src


def test_m6_computers_mesh_concurrent_register_closes_loser_cleanly():
    class FakeMux:
        def __init__(self, label):
            self.label = label
            self.closed = asyncio.Event()
            self.close_codes = []

        async def close(self, code):
            await asyncio.sleep(0.01)
            self.close_codes.append(code)
            self.closed.set()

    async def run():
        links = mesh.MeshLinks.__new__(mesh.MeshLinks)
        links._iid = "aaa"
        links._stopped = False
        links._sessions = {}
        links._reg_locks = {}
        links._tasks = set()
        links._lst = None
        links._clock = lambda: 100.0
        links._pinned = lambda s: True
        links._wake = lambda peer: None
        links._consider = lambda *a: None
        links._publish = lambda: None

        async def _on_closed(s):
            await s.mux.closed.wait()

        links._on_closed = _on_closed

        s1 = SimpleNamespace(peer="bbb", mux=FakeMux("s1"), dialed_by_me=True, started_at=100.0, cert_sha="c1", peer_summary={}, extra={})
        s2 = SimpleNamespace(peer="bbb", mux=FakeMux("s2"), dialed_by_me=True, started_at=100.0, cert_sha="c2", peer_summary={}, extra={})

        await asyncio.gather(links.register(s1), links.register(s2))
        winner = links._sessions["bbb"]
        loser = s1 if winner is s2 else s2
        assert not winner.mux.closed.is_set()
        assert loser.mux.closed.is_set()
        for t in list(links._tasks):
            t.cancel()

    asyncio.run(run())


def test_m6_placement_maintain_drain_catches_redirect_and_name_refused_per_row(monkeypatch):
    from src.core.swarm import body as swarm_body, naming_rules, spawn as swarm_spawn, store as swarm_store

    cancelled = []
    placed = []
    rows = [
        {"id": 1, "request": {"parent_id": 10, "args": {"job": "a"}}},
        {"id": 2, "request": {"parent_id": 10, "args": {"job": "b"}}},
        {"id": 3, "request": {"parent_id": 10, "args": {"job": "c"}}},
    ]

    monkeypatch.setattr(placement_maintain.spawn_queue, "expire_old", lambda c: [])
    monkeypatch.setattr(placement_maintain.spawn_queue, "list_queue", lambda c, states=None: rows)
    monkeypatch.setattr(placement_maintain.spawn_queue, "mark_placed", lambda c, qid, msg: placed.append(qid))
    monkeypatch.setattr(placement_maintain, "_cancel", lambda open_db, qid, reason: cancelled.append((qid, reason)))
    monkeypatch.setattr(swarm_body, "run_db", lambda fn: asyncio.sleep(0, result=fn(None)))
    monkeypatch.setattr(swarm_store, "get_agent", lambda c, pid: {"id": pid, "torn_down_at": None})

    async def fake_prepare(parent, args):
        if args["job"] == "a":
            raise swarm_spawn.SpawnRedirect({"id": 99, "display_name": "other"})
        if args["job"] == "b":
            raise naming_rules.NameRefused("bad name")
        return SimpleNamespace(queue_id=None)

    async def fake_run_for(app_state, plan):
        return None

    monkeypatch.setattr(swarm_spawn, "prepare_for", fake_prepare)
    monkeypatch.setattr(swarm_spawn, "run_for", fake_run_for)
    monkeypatch.setattr(placement_maintain.dataclasses, "replace", lambda obj, **kw: obj)

    started = asyncio.run(placement_maintain.drain(SimpleNamespace(), lambda: sqlite3.connect(":memory:")))
    assert started == 1
    assert placed == [3]
    assert [qid for qid, _ in cancelled] == [1, 2]
