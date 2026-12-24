
from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Tuple

import pytest
from fastapi import HTTPException

from src.api import spectator_routes
from src.core import relay_publisher, spectator_redaction, stream_redactor_wrap, viewer_fanout
from src.core.bounded_stream import BoundedStream
from src.core.message_model_secrets import ALL_DETECTORS, scan_text
from src.core.scrollback_replay import with_cursor_restore
from src.core.secret_scanning import redaction_only
from src.core.spectator import paint
from src.core.spectator.instance import InstanceGate, needs_instance, tmux_instance
from src.core.spectator_links_store import SpectatorLinksStore
from src.core.stream_redactor import StreamRedactor, redact_whole
from tests.socket_guard import TEST_SOCKET_NAME

BODY = "Ab3dE9fGh2JkLm5nPq7RsT1uVw4Xy6Z0" * 4
_ADMIN = "admin" + ":"


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _jwt(length: int) -> Tuple[str, str]:
    signature = "".join(f"Sg{n:04d}Qz" for n in range(12))
    head = _b64('{"alg":"RS256"}')
    claims = _b64('{"sub":"' + "".join(f"c{n:05d}" for n in range(length // 8)) + '"}')
    return f"{head}.{claims}.{signature}", signature


def _relay_stream(text: str, size: int) -> str:
    redactor = spectator_redaction.relay_redactor_factory()
    out = [redactor.feed(text[at:at + size]) for at in range(0, len(text), size)]
    return "".join(out) + redactor.flush()


def _shows(out: str, secret: str) -> bool:
    joined = out.replace("\r\n", "")
    return any(secret[at:at + 12] in joined for at in range(0, len(secret) - 11, 12))


@pytest.mark.parametrize("length", [3500, 5000, 20000])
@pytest.mark.parametrize("shape", ["one_read", "small_reads", "wrapped_rows"])
def test_a_long_bare_token_is_starred_whole(length: int, shape: str) -> None:
    token, _ = _jwt(length)
    shown = token
    if shape == "wrapped_rows":
        shown = "\r\n".join(token[at:at + 200] for at in range(0, len(token), 200))
    text = "$ show\r\n" + shown + "\r\n$ done\r\n"
    out = _relay_stream(text, 1024 if shape != "one_read" else len(text))
    assert len(out) == len(text)
    assert not _shows(out, token)
    assert "$ done" in out


def test_a_long_token_that_pauses_is_not_let_out_by_the_quiet_flush() -> None:
    token, _ = _jwt(5000)
    redactor = spectator_redaction.relay_redactor_factory()
    out = redactor.feed("$ show\r\n" + token[:3000]) + redactor.flush()
    out += redactor.feed(token[3000:] + "\r\n") + redactor.flush()
    assert not _shows(out, token)


@pytest.mark.parametrize("prefix", ["Authorization: Bearer ", "x-api-key: ", "x-argent-upstream-key: ", "Cookie: a=b; sid="])
def test_a_long_header_value_has_no_readable_tail(prefix: str) -> None:
    value = "".join(f"v{n:04d}Kx" for n in range(300))
    assert not _shows(redact_whole(prefix + value + "\n"), value)
    assert not _shows(_relay_stream(prefix + value + "\r\n", 700), value)


SECRETS = [
    ("", "sk-or-" + "v1-" + BODY[:48]),
    ("", "x" + "ai-" + BODY[:48]),
    ("", "gs" + "k_" + BODY[:48]),
    ("", "pp" + "lx-" + BODY[:48]),
    ("", "nv" + "api-" + BODY[:60]),
    ("", "r" + "t_" + BODY[:44]),
    ("", "ya" + "29." + BODY[:60]),
    ("", "1" + "//0g" + BODY[:60]),
    ("123456789:", "AA" + BODY[:33]),
    ("https://api.telegram.org/bot123456789:", "AA" + BODY[:33]),
    ('"bot_token": "123456789:', "AA" + BODY[:33]),
    ("password: ", "hunter2" + "hunter2"),
    ('  "password": "', "correct horse " + 'battery staple"'),
    ("Authorization: " + "Basic ", "dXNlcjpwYXNz" + "d29yZDEy"),
    ("Cookie: session=", BODY[:32]),
    ("< Set-Cookie: theme=a; sid=", BODY[:32]),
    ("curl -sS -u admin:", "s3cretpw" + "0rdlong1"),
    ("mysql -u root -p", "s3cretpw" + "0rdlong1"),
    ("machine api.x.test\n  login bob\n  password ", "s3cretpw" + "0rdlong1"),
]


@pytest.mark.parametrize("before,secret", SECRETS)
def test_a_shape_that_passed_in_clear_is_starred_and_never_blocks_a_commit(before: str, secret: str) -> None:
    out = redact_whole(before + secret + "\n")
    assert secret[-8:] not in out and len(out) == len(before + secret + "\n")
    blocking = {hit.detector for hit in scan_text(before + secret)}
    assert not blocking & set(redaction_only.NAMES)


@pytest.mark.parametrize("text", [
    "password: str", "def f(password: Optional[str] = None):", "password: self.password,", "  password: string;",
    "password: req.body.password", "password: ${DB_PASSWORD}", "password:\r\n  enabled: true", "PWD: /Users/me/src/app",
    "cookie: req.headers.cookie", "const cookie: string = ''", "http://127.0.0.1//static/js/app_bundle_main_file_name.js",
    "rt_queue_handler_for_thread_scheduling_v2 = 1", "docker run -u 1000:1000 img", "git push -u origin main:main",
])
def test_code_and_paths_stay_readable(text: str) -> None:
    assert redact_whole(text + "\n") == text + "\n"


def test_ordinary_output_is_not_held_past_the_quiet_flush() -> None:
    text = "$ ls -la\r\ntotal 8\r\n" + "eyJ" + "a" * 600 + "\r\n$ "
    redactor = spectator_redaction.relay_redactor_factory()
    assert redactor.feed(text) + redactor.flush() == text
    for line in ("read MSG.", "cat shelf_size", "run task_test_runner", "port 8080:80"):
        redactor = spectator_redaction.relay_redactor_factory()
        assert redactor.feed(line + "\r\n") + redactor.flush() == line + "\r\n", line


@pytest.mark.parametrize("detector", [*redaction_only.NAMES, "bearer_token", "api_key_header", "jwt"])
def test_every_pattern_is_linear_on_its_worst_input(detector: str) -> None:
    assert detector in ALL_DETECTORS
    seeds = ("a", "rt_", "-rt_", "eyJ", "sk-or-v1-", "1//0", "123456789:", "password: ", '"password": "', "bearer ",
             "x-api-key: ", "Authorization: Basic ", "Cookie: a=b; ", "Cookie: ", "a=b; ", " -u a:", "curl -u ", "mysql -p",
             " -p", "machine a login b ", " ", "passwd", "password:", "password:&", "password:----", "curl \\\n -u a:")
    for seed in seeds:
        for head in ("", "Cookie: a=", "curl ", '"password": "', "password: "):
            text = head + (seed * (200_000 // len(seed))) + "1"
            began = time.process_time()
            scan_text(text, (detector,), trust_vendor_marker=True)
            assert time.process_time() - began < 2.0, (detector, seed, head)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")
def test_a_key_whose_first_line_scrolled_away_is_starred_in_the_repaint(tmp_path: Path) -> None:
    session = f"redact-{uuid.uuid4().hex[:10]}"
    rows = [f"Kq{n:03d}" + BODY[:59] for n in range(30)]
    dashes = "-" * 5
    shown = tmp_path / "out.txt"
    shown.write_text("\n".join([f"{dashes}BEGIN PRIVATE " + f"KEY{dashes}", *rows,
                                f"{dashes}END PRIVATE " + f"KEY{dashes}", "after the key", "$ "]))

    def tmux(*args: str, **_: Any) -> Tuple[int, bytes, bytes]:
        done = subprocess.run(["tmux", "-L", TEST_SOCKET_NAME, *args], capture_output=True, timeout=10)
        return done.returncode, done.stdout, done.stderr

    try:
        assert tmux("new-session", "-d", "-s", session, "-x", "100", "-y", "20", f"cat '{shown}'; sleep 30")[0] == 0
        backend = SimpleNamespace(tmux_session=session, _run_tmux_sync=tmux)
        for _attempt in range(100):
            history, screen = paint.capture_history_and_screen(backend)
            if b"after the key" in screen:
                break
            time.sleep(0.05)
        assert b"Kq029" in screen and b"BEGIN" not in screen and b"BEGIN" in history
        scrubber = spectator_redaction.build_scrubber(label="t", factory=spectator_redaction.relay_redactor_factory)
        sent = bytes(scrubber.scrub(screen, hidden=history)) + bytes(scrubber.flush())
        assert b"after the key" in sent and b"BEGIN" not in sent
        later = b"\r\nlive line\r\n"
        sent += bytes(scrubber.scrub(later)) + bytes(scrubber.flush())
        assert len(sent) == len(screen) + len(later) and sent.endswith(b"live line\r\n")
        assert not any(row[:20].encode() in sent for row in rows)
    finally:
        tmux("kill-session", "-t", "=" + session)


class _Backend:

    tmux_session = "work"

    def __init__(self, created: Any) -> None:
        self.created = created

    async def session_created_epoch(self) -> Any:
        return self.created


def test_a_new_session_under_the_same_name_is_not_painted(monkeypatch: pytest.MonkeyPatch) -> None:
    offered: List[Any] = []
    monkeypatch.setattr(relay_publisher, "_offer", lambda _outbox, frame: offered.append(frame))

    async def scene() -> None:
        first = _Backend(100)
        gate = InstanceGate("lnk", await tmux_instance(first))
        assert await gate.holds(first)
        framer = SimpleNamespace(grid=lambda *_: "grid", paint=lambda data: data, reopen=lambda: "reopen")
        scrubber = spectator_redaction.build_scrubber(label="t", factory=spectator_redaction.relay_redactor_factory)
        assert await relay_publisher._paint("lnk", _Backend(200), scrubber, None, framer, gate) is None
        assert not await gate.holds(_Backend(200))
        assert not await gate.holds(_Backend(None))
        assert not await gate.holds(None)

    asyncio.run(scene())
    assert offered == []
    assert needs_instance("adopted:work") and not needs_instance("ses_1")


def test_links_made_without_an_instance_end_and_new_ones_keep_theirs(tmp_path: Path) -> None:

    async def scene() -> None:
        db = str(tmp_path / "links.db")
        store = SpectatorLinksStore(db)
        await store.init()
        untied = await store.mint("adopted:old", 600)
        tied = await store.mint("adopted:new", 600, instance="100:new")
        own = await store.mint("ses_1", 600)
        await store.close()
        store = SpectatorLinksStore(db)
        await store.init()
        live = {row[0]: row[6] for row in await store.live_relay_declarations()}
        await store.close()
        assert untied.link.id not in live
        assert live == {tied.link.id: "100:new", own.link.id: None}

    asyncio.run(scene())


def test_an_outside_session_that_cannot_be_read_gets_no_link() -> None:

    def request(backend: Any) -> Any:
        registry = SimpleNamespace(get_backend=lambda _sid: backend)
        return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(services=SimpleNamespace(registry=registry))))

    assert asyncio.run(spectator_routes._shared_instance(request(_Backend(7)), "adopted:work")) == "7:work"
    assert asyncio.run(spectator_routes._shared_instance(request(None), "ses_1")) is None
    with pytest.raises(HTTPException) as refused:
        asyncio.run(spectator_routes._shared_instance(request(_Backend(None)), "adopted:work"))
    assert refused.value.status_code == 409 and "share again" in refused.value.detail["detail"]


def test_one_read_is_redacted_the_same_by_a_plain_redactor() -> None:
    token, _ = _jwt(9000)
    redactor = StreamRedactor()
    assert not _shows(redactor.feed(token) + redactor.flush(end=True), token)
    assert not _shows(redact_whole("x " + token + " y"), token)


@pytest.mark.parametrize("header,body", [
    ("untrusted comment: " + "minisign encrypted secret key", "RWRTY0Iy" + BODY[:120]),
    ("-" * 5 + "BEGIN RSA " + "PRIVATE KEY" + "-" * 5, BODY[:64]),
])
@pytest.mark.parametrize("prompt", ["Password:\r\n", "passphrase: ", "password=x\r\npassword: "])
def test_a_password_prompt_in_front_of_a_key_block_does_not_unstar_the_key(prompt: str, header: str, body: str) -> None:
    text = prompt + header + "\r\n" + body + "\r\n$ "
    assert body[8:40] not in redact_whole(text)
    cut = len(prompt) + 7
    redactor = spectator_redaction.relay_redactor_factory()
    out = redactor.feed(text[:cut]) + redactor.flush()
    out += redactor.feed(text[cut:]) + redactor.flush()
    assert body[8:40] not in out


@pytest.mark.parametrize("last_drawn", [
    "id_token\x1b[2;1H" + _jwt(1000)[0], "password: hunter2x\x1b[3;1H", "curl -u admin:hunter2x\x1b[3;1H",
])
def test_a_screen_drawn_by_cursor_moves_keeps_reaching_the_viewer(last_drawn: str) -> None:
    redactor = spectator_redaction.relay_redactor_factory()
    head = "\x1b[H\x1b[2J" + last_drawn
    shown, fed = redactor.feed(head) + redactor.flush(), len(head)
    for n in range(200):
        frame = f"\x1b[H\x1b[2Kcpu:{n % 100}%\x1b[2;1Hmem:{n * 7 % 100}%"
        fed += len(frame)
        shown += redactor.feed(frame) + redactor.flush()
    assert fed - len(shown) <= 256 and "cpu:99%" in shown
    assert "hunter2x" not in shown and _jwt(1000)[1] not in shown


@pytest.mark.parametrize("command", [
    "curl -X POST https://a.test/v1 \\\n  -u " + _ADMIN + "{} \\\n  -d a=b", "curl \\\r\n    --user " + _ADMIN + "{} \\\r\n    https://a.test",
    "curl \\\n-u " + _ADMIN + "{}", "$ curl -sS https://a.test \\\n>   -u " + _ADMIN + "{}", "mysql \\\n  -p{} db",
])
def test_a_password_on_a_continued_command_line_is_starred(command: str) -> None:
    secret = "Zq7" + "kdoWm2LpQ"
    text = command.format(secret) + "\r\n"
    assert secret not in redact_whole(text) and secret not in _relay_stream(text, 9)


@pytest.mark.parametrize("value", [
    'curl -u ' + _ADMIN + '{} "x"', 'curl -u ' + _ADMIN + '{}"', 'mysql -p{}"db"', 'Cookie: sid={}"', 'password: {}"',
    'machine a login b password {}"',
])
def test_starring_leaves_json_text_valid(value: str) -> None:
    secret = "Zq7" + "kdoWm2LpQ"
    out = redact_whole(json.dumps({"c": value.format(secret)}))
    assert secret not in out and json.loads(out)["c"]


def test_an_ssh_host_fallback_id_is_tied_to_its_instance_too() -> None:
    assert needs_instance("remote:box:work") and not needs_instance("ses_0123")


_KEY_ROWS = [f"Kr{row}x" + BODY[row:row + 56] for row in range(4)]
_KEY_FILES = {
    "pem": ["-----BEGIN " + "OPENSSH PRIVATE KEY-----", *_KEY_ROWS, "-----END " + "OPENSSH PRIVATE KEY-----"],
    "minisign": ["untrusted comment: " + "minisign encrypted secret key", "".join(_KEY_ROWS)],
}
_ABOVE_A_KEY = [
    "password: " + "hunter2x",
    "$ curl -u " + _ADMIN + "hunter2x",
    "$ mysql -p" + "S3cretpw99",
    "machine h login u password " + "abc123x",
    "machine h login u password",
    "Set-Cookie: sid=" + "abc123def456",
    "Authorization: Basic " + "QWxhZGRpbjpvcGVu",
    "key gsk_" + BODY[:40],
    "key sk-or-v1-" + BODY[:30],
]
_ROW_STARTS = ("", "{n:6d}\t", "{n:5d}\u2192", "\u2502 ", "+")


def _paused_stream(text: str, size: int) -> str:
    redactor = spectator_redaction.relay_redactor_factory()
    out = [redactor.feed(text[at:at + size]) + redactor.flush() for at in range(0, len(text), size)]
    return "".join(out) + redactor.flush(end=True)


@pytest.mark.parametrize("above", _ABOVE_A_KEY)
def test_a_key_block_under_a_secret_line_stays_starred(above: str) -> None:
    for row_start in _ROW_STARTS:
        for kind, key in _KEY_FILES.items():
            text = "\r\n".join(row_start.format(n=n) + line for n, line in enumerate([above, *key], 1)) + "\r\n$ "
            for size, out in ((0, redact_whole(text)), (7, _paused_stream(text, 7)), (16, _paused_stream(text, 16))):
                assert not _shows(out, "".join(_KEY_ROWS)), (row_start, kind, size)


@pytest.mark.parametrize("width", [30, 31])
def test_two_keys_wrapped_by_a_narrow_pane_are_both_starred(width: int) -> None:
    rows = [line[at:at + width] for line in _KEY_FILES["pem"] * 2 for at in range(0, len(line), width)]
    text = "\r\n".join("> " + row for row in rows) + "\r\n$ "
    assert not _shows(_paused_stream(text, 37).replace("> ", ""), "".join(_KEY_ROWS))


@pytest.mark.parametrize("length,printed,screen_rows", [(1300, 700, 24), (5000, 2500, 50), (5000, 3000, 20)])
def test_a_token_still_printing_when_the_screen_is_repainted_is_held(length: int, printed: int, screen_rows: int) -> None:
    token, _ = _jwt(length)
    rows = [token[at:min(at + 80, printed)] for at in range(0, printed, 80)]
    history = "".join(row + "\r\n" for row in rows[:-screen_rows]).encode()
    screen = "\r\n".join(rows[-screen_rows:]).encode()
    scrubber = spectator_redaction.SpectatorScrubber(spectator_redaction.relay_redactor_factory(), label="t")
    paint_bytes = with_cursor_restore(screen, (len(rows[-1]), len(rows[-screen_rows:]) - 1))
    out = scrubber.scrub(b"\x1b[H\x1b[2J" + paint_bytes, hidden=history) + scrubber.flush()
    for at in range(printed, len(token), 200):
        out += scrubber.scrub(token[at:at + 200].encode())
    out += scrubber.scrub(b"\r\n$ done\r\n") + scrubber.flush(final=True)
    assert not _shows(out.decode(), token[max(0, printed - len(screen)):])
    assert b"$ done" in out


@pytest.mark.parametrize("header,next_lines", [
    ("Set-Cookie: sid=" + BODY[:20], "Content-Type: text/html\r\nX-Trace: alpha\r\n"),
    ("> Cookie: a=" + BODY[:20], "> Accept: */*\r\n> Host: example.com\r\n"),
])
def test_a_cookie_header_does_not_star_the_lines_after_it(header: str, next_lines: str) -> None:
    out = redact_whole(header + "\r\n" + next_lines)
    assert BODY[:20] not in out
    assert next_lines.split("\r\n")[1] in out


@pytest.mark.asyncio
async def test_a_viewer_joining_while_a_long_token_prints_never_gets_its_head(monkeypatch: pytest.MonkeyPatch) -> None:
    token, _ = _jwt(1300)
    head = "token is " + token[:700]
    rows = ["$ print "]
    sent: List[str] = []

    async def geometry(_backend: Any) -> Tuple[int, int]:
        return 80, 30

    def capture(_backend: Any) -> Tuple[bytes, bytes]:
        return b"older line\r\n", with_cursor_restore("\r\n".join(rows).encode(), (len(rows[-1]), len(rows) - 1))

    monkeypatch.setattr(relay_publisher, "read_pane_geometry", geometry)
    monkeypatch.setattr(relay_publisher, "capture_history_and_screen", capture)
    monkeypatch.setattr(relay_publisher, "MIN_PAINT_INTERVAL_SECONDS", 0.0)
    stream = BoundedStream(max_items=512, max_bytes=1 << 20, label="in")
    outbox = BoundedStream(max_items=512, max_bytes=1 << 20, label="out")
    scrubber = spectator_redaction.build_scrubber(label="t", factory=spectator_redaction.relay_redactor_factory)
    repaint = asyncio.Event()
    repaint.set()
    pump = asyncio.ensure_future(
        relay_publisher._pump("lnk_1", stream, scrubber, outbox, lambda: object(), repaint))

    async def until(text: str, times: int = 1) -> None:
        while "".join(sent).count(text) < times:
            message = json.loads((await outbox.get()).payload)
            if message["type"] == "data":
                sent.append(message["payload"])

    try:
        await asyncio.wait_for(until("$ print "), 30)
        viewer_fanout.offer_pty(stream, ("\r\n" + head).encode())
        await asyncio.wait_for(until("token is "), 30)
        rows.extend(head[at:at + 80] for at in range(0, len(head), 80))
        repaint.set()
        await asyncio.wait_for(until("token is ", 2), 30)
        viewer_fanout.offer_pty(stream, (token[700:] + "\r\n$ done\r\n").encode())
        await asyncio.wait_for(until("$ done"), 30)
    finally:
        pump.cancel()
    assert not _shows("".join(sent), token)


@pytest.mark.parametrize("earlier", [
    "loc=New York City", "note=one two three four five six seven eight nine ten", "name=O'Brien",
    "loc=King's Road West", "loc=",
])
def test_a_cookie_pair_after_an_odd_value_is_still_starred(earlier: str) -> None:
    secret = BODY[:24]
    for tail in (f"Cookie: {earlier}; sessionid={secret}", f"Cookie: a=1; {earlier};; sessionid={secret}"):
        assert secret not in redact_whole(tail + "\r\n"), tail


def test_many_matching_lines_are_counted_in_linear_time() -> None:
    text = ("password: " + "hunter2x\n") * 20000
    began = time.process_time()
    out = redact_whole(text)
    assert time.process_time() - began < 6.0
    assert "hunter2x" not in out


_FIRST, _SECOND = BODY[36:72], BODY[:36]


def _pieces_show(out: str) -> bool:
    joined = out.replace("\r\n", "")
    return any(value[at:at + 8] in joined for value in (_FIRST, _SECOND) for at in range(len(value) - 7))


def _two_reads(text: str, cut: int, pause: bool) -> str:
    redactor = spectator_redaction.relay_redactor_factory()
    out = redactor.feed(text[:cut]) + (redactor.flush() if pause else "")
    return out + redactor.feed(text[cut:]) + redactor.flush(end=True)


@pytest.mark.parametrize("above,name", [
    ("password: ", "password: "), ("Cookie: sid=", "Cookie: sid="), ("Cookie: a=1; sid=", "Cookie: a=1; sid="),
    ("Set-Cookie: sid=", "Set-Cookie: sid="), ("Authorization: Basic ", "Authorization: Basic "),
    ("x-api-key: ", "x-api-key: "), ("API_KEY=", "x-api-key: "), ("API_KEY=", "> Authorization: Bearer "),
    ("", "Cookie: sid="), ("", "Cookie: a=1; sid="), ("key sk-" + "ant-api03-", "x-api-key: "),
])
def test_a_split_read_shows_no_piece_of_either_line(above: str, name: str) -> None:
    first = (above + _FIRST if above else "$ curl -v") + "\r\n"
    text = first + name + _SECOND + "\r\n"
    for cut in range(1, len(text)):
        for pause in (False, True):
            assert not _pieces_show(_two_reads(text, cut, pause)), (cut, pause)


@pytest.mark.parametrize("name", ["x-api-key: ", "Authorization: Basic ", "Set-Cookie: sid="])
def test_a_wrapped_value_below_the_same_header_is_starred(name: str) -> None:
    long_line = name + BODY * 2
    rows = "\r\n".join(long_line[at:at + 80] for at in range(0, len(long_line), 80))
    out = redact_whole(f"{name}{_FIRST}\r\n{rows}\r\n$ done\r\n")
    assert not _shows(out, BODY * 2)


@pytest.mark.parametrize("name", ["Cookie: sid=", "Cookie: a=1; sid=", "x-api-key: ", "Authorization: Basic "])
def test_a_repaint_is_not_read_as_the_rest_of_the_half_printed_line(name: str) -> None:
    line = name + _SECOND
    for cut in range(1, len(line)):
        scrubber = spectator_redaction.SpectatorScrubber(spectator_redaction.relay_redactor_factory(), label="t")
        out = scrubber.scrub(line[:cut].encode())
        out += scrubber.scrub(b"\x1b[H\x1b[2J" + line[:cut].encode(), repaint=True) + scrubber.flush()
        out += scrubber.scrub(line[cut:].encode() + b"\r\n") + scrubber.flush(final=True)
        assert not _pieces_show(out.decode()), cut


def test_a_pause_does_not_release_the_last_word_with_a_long_run_above_it() -> None:
    marker = "sk-" + "ant-"
    text = f"see {marker}{'a/' * 200}\r\nkey {marker}api03-{BODY[:80]}"
    cut = len(text) - 60
    assert not _shows(_two_reads(text + "\r\n", cut, True), BODY[:80])


def test_looking_for_a_name_at_each_row_break_is_linear() -> None:
    for row in ("token" * 13, "a" * 32 + "cookie" + "b" * 32, "x"):
        worst = f"x\n{row}\n" * (200_000 // (len(row) + 3))
        began = time.process_time()
        stream_redactor_wrap.bridge_gaps(worst)
        assert time.process_time() - began < 2.0, row[:12]


def test_odd_cookie_lines_do_not_raise_and_stay_starred() -> None:
    for text in ("Cookie: a=;\r\n", "Set-Cookie: a=;\r\n", "Cookie: a=; b=1\r\n"):
        assert len(redact_whole(text)) == len(text)
    assert not _pieces_show(redact_whole(f"Cookie: ci[s]=abc; sid={_SECOND}\r\n"))


_UPPER = "Q7WERTY2ASDFGH4ZXCVBNM6UIOP"
_MARKED = (
    ("huggingface_token", "hf" + "_", BODY[:34]),
    ("npm_token", "npm" + "_", BODY[:36]),
    ("gitlab_token", "glp" + "at-", BODY[:30]),
    ("stripe_key", "sk_" + "live_", BODY[:60]),
    ("stripe_key", "rk_" + "test_", BODY[:40]),
    ("sendgrid_key", "S" + "G.", BODY[:22] + "." + BODY[40:83]),
    ("slack_app_token", "xa" + "pp-", BODY[:60]),
    ("slack_token", "xo" + "xb-", BODY[:40]),
    ("catalog_bot_token", "cb" + "t_", BODY[:43]),
    ("carnivore_api_key", "ca" + "k_", BODY[:43]),
    ("cmcp_token", "cm" + "cp_", BODY[:43]),
    ("github_token", "gh" + "p_", BODY[:36]),
    ("github_token", "github" + "_pat_", BODY[:82]),
    ("aws_access_key_id", "AK" + "IA", _UPPER[:16]),
    ("google_api_key", "AI" + "za", BODY[:35]),
    ("op_service_account_token", "op" + "s_", "ey" + "J" + BODY[:60]),
    ("anthropic_api_key", "sk-" + "ant-api03-", BODY[:90]),
    ("openai_api_key", "sk-" + "proj-", BODY[:80]),
    ("provider_api_key", "sk-" + "or-v1-", BODY[:64]),
    ("provider_api_key", "xa" + "i-", BODY[:48]),
    ("provider_api_key", "gs" + "k_", BODY[:52]),
    ("provider_api_key", "ppl" + "x-", BODY[:48]),
    ("provider_api_key", "nva" + "pi-", BODY[:64]),
    ("provider_api_key", "r" + "t_", BODY[:40]),
    ("google_oauth_token", "ya" + "29.", BODY[:60]),
    ("google_oauth_token", "1/" + "/0", BODY[:60]),
    ("telegram_bot_token", "123456789" + ":", BODY[:35]),
    ("jwt", "", "ey" + "J" + BODY[:30] + "." + "ey" + "J" + BODY[:60] + "." + BODY[:43]),
)
_UNMARKED = {
    "pem_private_key", "minisign_secret_key", "aws_secret_access_key", "cloudflare_api_token",
    "url_userinfo_password", "assigned_credential", "webhook_url", "cookie_header", "basic_auth",
    "password_field", "command_password", "high_entropy_assignment", "bearer_token", "api_key_header",
}


def test_every_detector_is_listed_as_marked_or_not() -> None:
    assert {row[0] for row in _MARKED} | _UNMARKED == set(ALL_DETECTORS)


@pytest.mark.parametrize("detector,marker,body", _MARKED, ids=[f"{row[0]}-{row[1]}" for row in _MARKED])
def test_a_hard_wrapped_key_split_between_reads_shows_no_piece(detector: str, marker: str, body: str) -> None:
    for lead, width in (("the token the tool printed for this project is shown here now ", 80), ("key is ", 24)):
        line = lead + marker + body
        text = "\r\n".join(line[at:at + width] for at in range(0, len(line), width)) + "\r\n$ "
        outputs = [("one byte reads", _relay_stream(text, 1))]
        for cut in range(1, len(text)):
            for pause in (False, True):
                redactor = spectator_redaction.relay_redactor_factory()
                out = redactor.feed(text[:cut]) + (redactor.flush() if pause else "")
                outputs.append(((cut, pause), out + redactor.feed(text[cut:]) + redactor.flush()))
        for how, out in outputs:
            flat = out.replace("\r\n", "")
            assert not any(body[at:at + 10] in flat for at in range(len(body) - 9)), (detector, width, how)

