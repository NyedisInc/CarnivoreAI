
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import whoami_routes, ws_viewer_track
from src.api.auth import require_auth
from src.core.computers.this_label import this_label
from src.core.terminal_viewers import whoami
from src.core.terminal_viewers.device import DeviceInfo, generic_label, parse_user_agent
from src.core.terminal_viewers.tracker import MAX_SESSIONS, MAX_VIEWERS_PER_SESSION, TRACKER, Viewer, ViewerTracker
from src.core.ui_preferences_store import UiPreferencesStore
from tests.python.who_where.conftest import FAKE_ADDRESS, IPHONE_SAFARI, MAC_CHROME, fake_socket

LAPTOP, PHONE = "laptopdevice01", "phonedevice001"
IPV4 = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b")


def _answer(session: str = "ses_1", device_names=None) -> dict:
    return whoami.build(SimpleNamespace(name="Ada", aliases=("owner1",)), "mac-mini", TRACKER.snapshot(session), device_names or {})


def test_whoami_returns_owner_computer_and_watching(owner) -> None:
    laptop = fake_socket(LAPTOP, "tab-laptop-0001", MAC_CHROME)
    ws_viewer_track.attached(laptop, "ses_1", True)
    ws_viewer_track.typed(laptop, "ses_1")
    answer = _answer()
    assert answer["owner"] == {"name": "Ada", "aliases": ["owner1"]}
    assert answer["computer"] == {"name": "mac-mini"}
    last = answer["watching"]["last_input"]
    assert (last["device"], last["client"], last["form"], last["os"]) == ("browser on macOS", "browser", "desktop", "macOS")
    assert last["seconds_ago"] == 0 and last["still_open"] is True and last["named"] is False and last["device_id"] == LAPTOP
    assert answer["watching"]["other_viewers"] == [] and answer["watching"]["viewer_count"] == 1


def test_last_input_device_switches_when_a_second_client_types(owner) -> None:
    laptop = fake_socket(LAPTOP, "tab-laptop-0001", MAC_CHROME)
    phone = fake_socket(PHONE, "tab-phone-00001", IPHONE_SAFARI)
    for sock in (laptop, phone):
        ws_viewer_track.attached(sock, "ses_1", True)
    ws_viewer_track.typed(laptop, "ses_1")
    first = _answer()["watching"]
    assert first["last_input"]["device"] == "browser on macOS"
    assert [v["device"] for v in first["other_viewers"]] == ["phone browser on iOS"]
    ws_viewer_track.typed(phone, "ses_1")
    second = _answer()["watching"]
    assert second["last_input"]["device"] == "phone browser on iOS" and second["last_input"]["form"] == "phone"
    assert [v["device"] for v in second["other_viewers"]] == ["browser on macOS"]


def test_a_window_that_closed_stays_the_last_typist_but_is_no_longer_open(owner) -> None:
    laptop = fake_socket(LAPTOP, "tab-laptop-0001", MAC_CHROME)
    ws_viewer_track.attached(laptop, "ses_1", True)
    ws_viewer_track.typed(laptop, "ses_1")
    ws_viewer_track.left(laptop, "ses_1")
    watching = _answer()["watching"]
    assert watching["last_input"]["still_open"] is False and watching["viewer_count"] == 0


def test_label_ladder_paired_computer_then_phone_link_then_owner_name_then_generic() -> None:
    info = DeviceInfo("desktop", "app", "macOS", "")
    assert whoami.device_label(Viewer(None, LAPTOP, info, peer_label="mac-mini"), {LAPTOP: "mine"}) == "mac-mini"
    assert whoami.device_label(Viewer(None, LAPTOP, info, phone_link=True), {LAPTOP: "mine"}) == "linked phone"
    assert whoami.device_label(Viewer(None, LAPTOP, info), {LAPTOP: "mine"}) == "mine"
    assert whoami.device_label(Viewer(None, LAPTOP, info), {}) == "app on macOS"


def test_a_paired_computers_socket_is_labelled_with_its_name(owner) -> None:
    sock = fake_socket(None, "tab-peer-000001", MAC_CHROME, peer_grant=SimpleNamespace(label="studio-mac"))
    ws_viewer_track.attached(sock, "ses_1", True)
    ws_viewer_track.typed(sock, "ses_1")
    assert _answer()["watching"]["last_input"]["device"] == "studio-mac"


def test_no_address_appears_anywhere_in_the_answer(owner) -> None:
    for device, tab, ua in ((LAPTOP, "tab-laptop-0001", MAC_CHROME), (PHONE, "tab-phone-00001", IPHONE_SAFARI)):
        sock = fake_socket(device, tab, ua)
        ws_viewer_track.attached(sock, "ses_1", True)
        ws_viewer_track.typed(sock, "ses_1")
    text = json.dumps(_answer())
    assert FAKE_ADDRESS not in text and not IPV4.search(text)


def test_user_agent_kinds() -> None:
    assert generic_label(parse_user_agent(MAC_CHROME)) == "browser on macOS"
    assert generic_label(parse_user_agent(IPHONE_SAFARI)) == "phone browser on iOS"
    assert generic_label(parse_user_agent("Mozilla/5.0 (Macintosh) Electron/30.0 Carnivore/1.16")) == "app on macOS"
    assert generic_label(parse_user_agent(None)) == "browser on unknown system"


def test_the_tracker_is_bounded() -> None:
    tracker = ViewerTracker()
    info = DeviceInfo()
    for i in range(MAX_VIEWERS_PER_SESSION + 5):
        tracker.register("s", i, Viewer(None, None, info))
    assert len(tracker.snapshot("s").open) == MAX_VIEWERS_PER_SESSION
    for i in range(MAX_SESSIONS + 5):
        tracker.register(f"session-{i}", 0, Viewer(None, None, info))
    assert len(tracker.sessions()) == MAX_SESSIONS


@pytest.fixture()
def client(tmp_path: Path, owner):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"projects": [], "agents": {}}))
    store = UiPreferencesStore(lambda: config)
    app = FastAPI()
    app.include_router(whoami_routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: None
    app.state.ui_preferences_store = store
    app.state.services = SimpleNamespace(registry=SimpleNamespace(sessions={"ses_1": object()}))
    return TestClient(app)


def test_the_route_answers_for_a_live_session_and_404s_an_unknown_one(client, owner) -> None:
    owner["owner_display_name"] = "Ada"
    sock = fake_socket(LAPTOP, "tab-laptop-0001", MAC_CHROME)
    ws_viewer_track.attached(sock, "ses_1", True)
    ws_viewer_track.typed(sock, "ses_1")
    body = client.get("/api/v1/sessions/ses_1/whoami").json()
    assert body["computer"]["name"] == this_label()
    assert body["watching"]["last_input"]["device"] == "browser on macOS"
    assert client.get("/api/v1/sessions/nope/whoami").status_code == 404


def test_naming_a_device_changes_its_label_and_clearing_restores_the_generic_one(client, owner) -> None:
    sock = fake_socket(LAPTOP, "tab-laptop-0001", MAC_CHROME)
    ws_viewer_track.attached(sock, "ses_1", True)
    ws_viewer_track.typed(sock, "ses_1")
    assert client.put(f"/api/v1/devices/{LAPTOP}/name", json={"name": "my laptop"}).json() == {"device_id": LAPTOP, "name": "my laptop"}
    last = client.get("/api/v1/sessions/ses_1/whoami").json()["watching"]["last_input"]
    assert last["device"] == "my laptop" and last["named"] is True
    client.put(f"/api/v1/devices/{LAPTOP}/name", json={"name": None})
    assert client.get("/api/v1/sessions/ses_1/whoami").json()["watching"]["last_input"]["device"] == "browser on macOS"


def test_a_bad_device_id_or_name_is_refused(client) -> None:
    assert client.put("/api/v1/devices/x/name", json={"name": "a"}).status_code == 422
    assert client.put(f"/api/v1/devices/{LAPTOP}/name", json={"name": "x" * 41}).status_code == 422
