
from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import notification_types_routes as routes
from src.api.auth import require_auth
from src.core.sessions.toast_inbox import ToastInbox


def test_card_route_serves_a_toast_from_the_inbox() -> None:
    inbox = ToastInbox()
    toast, _ = inbox.store("ses_a", kind="info", title="build done", body="all green", color=None,
                           session_label="proj", session_name="proj", notify_type="session.died")
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: True
    app.state.session_manager = SimpleNamespace(_toast_inbox=inbox, _registry=SimpleNamespace(sessions={}))
    client = TestClient(app)
    ok = client.get(f"/api/v1/notifications/cards/{toast.id}")
    assert ok.status_code == 200, ok.text
    assert ok.json()["type"] == "session.died"
    assert client.get("/api/v1/notifications/cards/nope").status_code == 404


def test_agent_media_remembers_hint_for_card_route_and_carries_tap_query(tmp_path, monkeypatch) -> None:
    import asyncio
    from src.core.notifications import agent_message
    from src.core.notifications.cards.build import build_card
    from src.core.notifications.sources import toast as toast_source
    from src.core.notify_media import store as media_store

    media_root = tmp_path / "media"
    media_root.mkdir()
    monkeypatch.setattr(media_store, "media_dir", lambda: media_root)
    monkeypatch.setattr(agent_message, "enabled", lambda: True)
    proj = tmp_path / "proj"
    proj.mkdir()
    img = proj / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00\x00\x00\x02\x00\x00\x00\x02\x08\x02\x00\x00\x00" + b"\x00" * 16)

    inbox = ToastInbox()
    session = SimpleNamespace(working_dir=str(proj), tmux_session="carnivore_game")

    def record_toast(session_id, kind, title, body=None, *, notify_type=None):
        t, _ = inbox.store(session_id, kind=kind, title=title, body=body, color=None,
                           session_label="Game", session_name="carnivore_game", notify_type=notify_type)
        return t

    manager = SimpleNamespace(
        _toast_inbox=inbox,
        _registry=SimpleNamespace(sessions={"ses_g": session}),
        _identity_for_live_name=lambda name: {"project_name": "Game"},
        _label_for_tmux_name=lambda name: "Game",
        record_toast=record_toast,
    )

    res = asyncio.run(agent_message.send(
        manager, "ses_g", "Compare Soho shelves", attachment={"path": str(img)}, limiter=agent_message.Limiter(),
    ))
    toast_id = res["toast_id"]

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: True
    app.state.session_manager = manager
    client = TestClient(app)
    card_resp = client.get(f"/api/v1/notifications/cards/{toast_id}")
    assert card_resp.status_code == 200, card_resp.text
    body = card_resp.json()
    assert body["kind"] == "image"
    assert body["media"]["id"] and len(body["media"]["id"]) == 32
    assert body["card"]["caption"] == "Compare Soho shelves"

    ev = toast_source.event_for_toast_id(manager, toast_id)
    assert ev is not None
    built = asyncio.run(build_card(ev, detail=True))
    assert f"notify_toast={toast_id}" in built.path
    assert f"notify_media={body['media']['id']}" in built.path


def test_media_ticket_streams_range_and_head_and_rejects_bad_tickets(tmp_path, monkeypatch) -> None:
    from src.core.notify_caps.limiter import MissLimiter
    from src.core.notify_media import store as media_store
    from src.core.phone_link import gate

    media_root = tmp_path / "media"
    media_root.mkdir()
    monkeypatch.setattr(media_store, "media_dir", lambda: media_root)
    monkeypatch.setattr(
        "src.plugins.sdk.signed_links.settings",
        SimpleNamespace(load_auth_config=lambda: SimpleNamespace(jwt_secret="test-secret-for-media-ticket")),
    )
    monkeypatch.setattr(routes, "LIMITER", MissLimiter())

    mp4_bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"A" * 64
    poster_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    stored = media_store.write("video", mp4_bytes, "video/mp4", poster=poster_bytes)
    pdf_stored = media_store.write("file", b"%PDF-1.4\n", "application/pdf")

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.include_router(routes.stream_router, prefix="/api/v1")
    app.dependency_overrides[require_auth] = lambda: True
    client = TestClient(app)

    assert client.post(f"/api/v1/notifications/media/{pdf_stored.media_id}/ticket").status_code == 404
    assert client.post("/api/v1/notifications/media/" + "0" * 32 + "/ticket").status_code == 404

    t_resp = client.post(f"/api/v1/notifications/media/{stored.media_id}/ticket")
    assert t_resp.status_code == 200, t_resp.text
    payload = t_resp.json()
    assert payload["kind"] == "video"
    assert payload["mime"] == "video/mp4"
    assert payload["bytes"] == len(mp4_bytes)
    assert payload["url"].startswith("/api/v1/notifications/media/stream/")
    assert payload["poster_url"].startswith("/api/v1/notifications/media/stream/")

    assert gate.is_cap_route("GET", payload["url"])
    assert gate.is_cap_route("HEAD", payload["url"])
    assert gate.is_cap_route("GET", payload["poster_url"])
    assert not gate.is_cap_route("POST", payload["url"])

    head = client.head(payload["url"])
    assert head.status_code == 200
    assert head.headers["content-type"] == "video/mp4"
    assert "inline" in head.headers.get("content-disposition", "")
    assert head.headers.get("accept-ranges") == "bytes"

    partial = client.get(payload["url"], headers={"Range": "bytes=0-15"})
    assert partial.status_code == 206
    assert partial.content == mp4_bytes[:16]
    assert partial.headers["content-range"] == f"bytes 0-15/{len(mp4_bytes)}"

    poster = client.get(payload["poster_url"])
    assert poster.status_code == 200
    assert poster.headers["content-type"] == "image/png"
    assert poster.content == poster_bytes

    assert client.get(payload["url"] + "tamper").status_code == 404
    assert client.get("/api/v1/notifications/media/stream/not-a-ticket").status_code == 404

    app.state.phone_link = SimpleNamespace(
        available=True,
        pairing=SimpleNamespace(enabled=True),
        public_host=lambda: "agents.example.test",
    )
    with_remote = client.post(f"/api/v1/notifications/media/{stored.media_id}/ticket")
    assert with_remote.status_code == 200
    assert with_remote.json()["remote_origin"] == "https://agents.example.test"

    app.state.phone_link.pairing.enabled = False
    without_remote = client.post(f"/api/v1/notifications/media/{stored.media_id}/ticket")
    assert without_remote.status_code == 200
    assert "remote_origin" not in without_remote.json()

    dl_resp = client.post(
        f"/api/v1/notifications/media/{pdf_stored.media_id}/download-ticket",
        json={"filename": "Design Spec v2.pdf"},
    )
    assert dl_resp.status_code == 200, dl_resp.text
    dl = dl_resp.json()
    assert dl["url"].startswith("/api/v1/notifications/media/download/")
    assert dl["filename"] == "Design Spec v2.pdf"
    assert gate.is_cap_route("GET", dl["url"])
    assert gate.is_cap_route("HEAD", dl["url"])
    assert not gate.is_cap_route("POST", dl["url"])

    got = client.get(dl["url"])
    assert got.status_code == 200
    assert got.content == b"%PDF-1.4\n"
    assert got.headers["content-type"] == "application/pdf"
    assert "attachment" in got.headers.get("content-disposition", "")
    assert "Design%20Spec%20v2.pdf" in got.headers.get("content-disposition", "")
    assert client.get(dl["url"] + "tamper").status_code == 404
