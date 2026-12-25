
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import messaging_switch
from src.api.auth import require_auth
from src.core.db import connect, db_path_for, set_meta
from src.core.db_migration import ensure_db_migrated
from src.core.db_models import CURRENT_SCHEMA_VERSION
from src.core.messaging import message_store, store
from src.plugins.host import registry_store, runtime, state as owner_state
from src.plugins.host.default_off_migration import migrate

ROOT = Path(__file__).resolve().parents[3]

PRELUDE = """
import json, socket, sys
real = socket.socket.connect
def connect(self, address):
    if self.family != socket.AF_UNIX:
        raise OSError("network blocked by the test")
    return real(self, address)
socket.socket.connect = connect
def loaded(feature):
    return any(m == f"src.plugins.{feature}" or m.startswith(f"src.plugins.{feature}.") for m in sys.modules)
"""

IMPORT_THE_APP = PRELUDE + """
import src.main
from src.plugins.host import runtime
off = [d.id for d in runtime.definitions() if d.manifest.default_enabled is False]
print(json.dumps({"off": off, "loaded": [i for i in off if loaded(i)], "on": [i for i in ("unread",) if loaded(i)],
                  "messaging": "src.core.messaging.runtime" in sys.modules}))
"""

SWITCHING = PRELUDE + """
import os
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.api import messaging_switch
from src.api.auth import require_auth
from src.core.db_migration import ensure_db_migrated
from src.core.mcp import tools
from src.plugins.host import routes, runtime

state = Path(os.environ["CARNIVORE_STATE_DIR"])
ensure_db_migrated(state)
app = FastAPI()
host = runtime.install(app, state)
host.publish = lambda topic: None
app.include_router(routes.router, prefix="/api/v1")
app.include_router(messaging_switch.slot.router, prefix="/api/v1")
out = {}

def answers(client, path):
    got = client.get("/api/v1" + path)
    detail = got.json().get("detail") if isinstance(got.json(), dict) else None
    return [got.status_code, detail.get("code") if isinstance(detail, dict) else None]

def look(client, name):
    out[name] = {
        "code": loaded("taskmanager"), "lists": answers(client, "/cplugs/taskmanager/lists"), "old_name": answers(client, "/cplugs/huddle/lists"),
        "listed": "task_manager_tasks_list" in {t["name"] for t in tools.tool_definitions()}, "known": tools.has_tool("task_manager_tasks_list"),
        "messaging": answers(client, "/messaging/providers"), "messaging_code": "src.core.messaging.runtime" in sys.modules}

def switch(client, feature, on):
    row = client.get(f"/api/v1/cplugs/{feature}").json()
    body = {"revision": row["revision"], "enabled": on}
    if on:
        body["grants"] = {"app": row["permissions"]["app"]}
    done = client.put(f"/api/v1/cplugs/{feature}", json=body)
    assert done.status_code == 200, done.text

with TestClient(app) as client:
    out["signed_out"] = [client.get("/api/v1/cplugs/taskmanager/lists").status_code, client.get("/api/v1/messaging/providers").status_code]
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    look(client, "new")
    for name, on in (("on", True), ("off", False), ("on_again", True)):
        for feature in ("taskmanager", "messaging"):
            switch(client, feature, on)
        look(client, name)
    out["save_before"] = loaded("save")
    refused = client.put("/api/v1/cplugs/save", json={"revision": 0, "settings": {"no_such_setting": 1}})
    out["bad_setting"] = refused.status_code
    folder = state / "cplugs" / "crate"
    folder.mkdir(parents=True)
    (folder / "left.txt").write_text("x")
    price = client.post("/api/v1/cplugs/crate/purge", json={"dry_run": True}).json()
    purged = client.post("/api/v1/cplugs/crate/purge", json={"dry_run": False, "confirm_token": price["confirm_token"]})
    out["purge"] = [purged.status_code, (folder / "left.txt").exists(), loaded("crate")]
print(json.dumps(out))
"""

RESOLVING = PRELUDE + """
import os
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.api.auth import require_auth
from src.core.db_migration import ensure_db_migrated
from src.plugins.host import registry_boot, registry_store, routes, runtime

state = Path(os.environ["CARNIVORE_STATE_DIR"])
ensure_db_migrated(state)
app = FastAPI()
app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
host = runtime.install(app, state)
host.publish = lambda topic: None
app.include_router(routes.router, prefix="/api/v1")

def store(*on):
    def edit(document):
        for feature in ("taskmanager", "unread", "share", "flow"):
            asked = list(runtime.find(feature).manifest.permissions)
            document["items"][feature] = {"kind": "feature", "enabled": feature in on, "grants": asked, "settings": {}, "revision": 1}
    registry_store.commit(state, edit)

store("taskmanager", "share", "flow")  # this one becomes the .bak
store("unread")
registry_store.record_marker(state, registry_store.read_generation(state) + 1)
out = {"boot": registry_boot.run(state, retired=lambda: None, alert=lambda *a, **k: None).action}
real = host.switched

async def switched(feature, on):
    if feature == "share":
        raise RuntimeError("share cannot be switched")
    await real(feature, on)

host.switched = switched

def look(client, name):
    got = client.get("/api/v1/cplugs/taskmanager/lists")
    out[name] = {"lists": got.status_code, "flow": loaded("flow"), "running": sorted(host._started)}

with TestClient(app) as client:
    client.portal.call(host.start)
    look(client, "before")
    out["answer"] = client.put("/api/v1/cplug-owner/registry/resolve", json={"choice": "backup"}).status_code
    look(client, "after")
print(json.dumps(out))
"""


def launch(script: str, home: Path) -> "subprocess.CompletedProcess[str]":
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("CARNIVORE_", "CLOUDE_", "CLOUDECODE_"))}
    env = {**kept, "HOME": str(home), "CARNIVORE_STATE_DIR": str(home / "state"), "PYTHONPATH": str(ROOT), "JWT_SECRET": "x" * 40, "TOTP_SECRET": "JBSWY3DPEHPK3PXP"}
    return subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)


def run(script: str, home: Path) -> Dict[str, Any]:
    (home / "state").mkdir(exist_ok=True)
    done = launch(script, home)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_new_install_loads_no_feature_that_is_off(tmp_path: Path) -> None:
    got = run(IMPORT_THE_APP, tmp_path)
    assert got["loaded"] == [] and got["messaging"] is False
    assert {"taskmanager", "share", "messaging", "crate"} <= set(got["off"])
    assert got["on"] == ["unread"]


def test_a_state_folder_that_cannot_be_made_still_stops_the_start_with_its_banner(tmp_path: Path) -> None:
    (tmp_path / "state").write_text("a file where the folder should be")
    done = launch("import src.main", tmp_path)
    assert done.returncode == 1 and "STATE DIRECTORY ERROR" in done.stderr and "Error details written to" in done.stderr
    assert "Traceback" not in done.stderr


def test_a_switch_works_both_ways_without_a_restart(tmp_path: Path) -> None:
    got = run(SWITCHING, tmp_path)
    off = {"lists": [409, "cplug_disabled"], "old_name": [409, "cplug_disabled"], "listed": False, "known": True, "messaging": [409, "cplug_disabled"]}
    on = {"code": True, "lists": [200, None], "old_name": [200, None], "listed": True, "known": True, "messaging": [200, None], "messaging_code": True}
    assert got["signed_out"] == [401, 401]
    assert got["new"] == {**off, "code": False, "messaging_code": False}
    assert got["on"] == on
    assert got["off"] == {**off, "code": True, "messaging_code": True}
    assert got["on_again"] == on
    assert got["save_before"] is False and got["bad_setting"] == 422
    assert got["purge"] == [200, False, True]


def test_the_backup_the_owner_chose_starts_and_stops_features_without_a_restart(tmp_path: Path) -> None:
    got = run(RESOLVING, tmp_path)
    assert got["boot"] == "older_copy" and got["answer"] == 200
    assert got["before"] == {"lists": 409, "flow": False, "running": ["unread"]}
    assert got["after"] == {"lists": 200, "flow": True, "running": ["flow", "taskmanager"]}


def test_a_feature_switched_off_while_its_code_loads_is_not_started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host = runtime.Host(tmp_path, FastAPI())
    monkeypatch.setattr(host, "publish", lambda topic: None)
    flow = runtime.find("flow")
    hooks = []

    async def hook(d: Any, which: str, **_: Any) -> None:
        hooks.append((d.id, which))

    async def loads_slowly(d: Any) -> Any:
        owner_state.update(tmp_path, flow.manifest, None, lambda st: replace(st, enabled=False))
        return d

    monkeypatch.setattr(host, "_hook", hook)
    owner_state.update(tmp_path, flow.manifest, None, lambda st: replace(st, enabled=True))
    asyncio.run(host.switched("flow", True))
    assert hooks == [("flow", "start")] and "flow" in host._started
    asyncio.run(host.switched("flow", False))
    hooks.clear()
    monkeypatch.setattr(host, "_with_code", loads_slowly)
    owner_state.update(tmp_path, flow.manifest, None, lambda st: replace(st, enabled=True))
    asyncio.run(host.switched("flow", True))
    assert hooks == [] and "flow" not in host._started


def test_a_stored_switch_or_an_unreadable_state_loads_the_feature(tmp_path: Path) -> None:
    manifest = runtime.find("crate").manifest
    assert owner_state.must_load(tmp_path, manifest) is False
    path = registry_store.registry_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    assert owner_state.must_load(tmp_path, manifest) is True


@pytest.mark.parametrize("fresh, provider, share, messaging", [(True, True, False, False), (False, True, True, True), (False, False, True, False)])
def test_the_one_time_defaults(tmp_path: Path, fresh: bool, provider: bool, share: bool, messaging: bool) -> None:
    assert migrate(tmp_path, fresh, {"share": lambda: True, "messaging": lambda: provider}) == {"share": share, "messaging": messaging}
    stored = registry_store.registry_path(tmp_path).read_bytes()
    assert migrate(tmp_path, False, {"share": lambda: True, "messaging": lambda: True}) == {}
    assert registry_store.registry_path(tmp_path).read_bytes() == stored
    got = owner_state.get(tmp_path, runtime.find("share").manifest)
    assert got.enabled is share and set(got.grants) == (set(runtime.find("share").manifest.permissions) if share else set(got.grants))
    assert owner_state.stored_enabled(tmp_path, "taskmanager") is None


def test_a_question_that_cannot_be_answered_waits_for_the_next_boot(tmp_path: Path) -> None:
    def unreadable() -> bool:
        raise OSError("disk")

    assert migrate(tmp_path, False, {"share": lambda: True, "messaging": unreadable}) == {"share": True}
    assert owner_state.stored_enabled(tmp_path, "messaging") is None
    assert migrate(tmp_path, False, {"share": lambda: True, "messaging": lambda: True}) == {"messaging": True}


@pytest.mark.parametrize("fresh", [True, False])
def test_a_feature_whose_data_was_deleted_is_not_answered_again(tmp_path: Path, fresh: bool) -> None:
    asked = {"share": lambda: True, "messaging": lambda: True}
    owner_state.update(tmp_path, runtime.find("messaging").manifest, None, lambda st: replace(st, enabled=False))
    assert migrate(tmp_path, fresh, asked) == {"share": not fresh}
    assert [owner_state.forget(tmp_path, i) for i in asked] == [True, True]
    path = registry_store.registry_path(tmp_path)
    registry_store.write_registry(path, registry_store.normalize_document(registry_store.load_document(tmp_path), generation=9))
    stored = path.read_bytes()
    assert migrate(tmp_path, False, asked) == {}
    assert path.read_bytes() == stored and owner_state.stored_ids(tmp_path) == ()


def test_the_datastore_verdict_says_fresh_only_for_a_new_database(tmp_path: Path) -> None:
    first = ensure_db_migrated(tmp_path)
    assert first.status == "ok" and first.fresh_install is True
    assert ensure_db_migrated(tmp_path).fresh_install is False


@pytest.mark.parametrize("ahead, verdict, row, answer", [(0, "ok", "failed", 200), (1, "degraded_schema_ahead", "delivering", 503)])
def test_messaging_starts_only_on_a_healthy_database(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ahead: int, verdict: str, row: str, answer: int) -> None:
    ensure_db_migrated(tmp_path)
    monkeypatch.setattr(store, "_conn", lambda: connect(db_path_for(tmp_path), create=False))
    monkeypatch.setattr(messaging_switch, "_installing", None)
    message_store.insert_outbound({"provider_id": "p_1", "kind": "message", "text": "x", "status": "delivering"})
    with closing(connect(db_path_for(tmp_path), create=False)) as conn, conn:
        set_meta(conn, "schema_version", str(CURRENT_SCHEMA_VERSION + ahead))
    app = FastAPI()
    app.state.datastore_state = ensure_db_migrated(tmp_path)
    assert app.state.datastore_state.status == verdict
    asyncio.run(messaging_switch.start(app))
    with closing(connect(db_path_for(tmp_path), create=False)) as conn:
        assert [tuple(r) for r in conn.execute("SELECT status FROM messaging_messages")] == [(row,)]
    app.include_router(messaging_switch.slot.router)
    app.dependency_overrides[require_auth] = lambda: {"sub": "test"}
    assert TestClient(app).get("/messaging/providers").status_code == answer
