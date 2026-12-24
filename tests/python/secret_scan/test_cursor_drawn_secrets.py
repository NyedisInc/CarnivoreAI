
from __future__ import annotations

import random
import re
import time
from typing import Callable, Dict, List, Tuple

import pytest

from src.core import spectator_redaction
from src.core.message_model_secrets import ALL_DETECTORS, scan_text
from src.core.secret_scanning import redaction_only
from src.core.stream_redactor import StreamRedactor, redact_whole
from src.core.stream_redactor_ansi import plain_view
from src.core.stream_redactor_detect import SPACED_DETECTORS

BODY = "Ab3dE9fGh2JkLm5nPq7RsT1uVw4Xy6Z0" * 4
HEX = "0a1b2c3d4e5f6789" * 4
JWT_PART = "eyJ" + BODY[:24]

SAMPLES: List[Tuple[str, str, str]] = [
    ("op_service_account_token", "export it as ", "ops_" + "eyJ" + BODY[:60]),
    ("github_token", "the token is ", "gh" + "p_" + BODY[:36]),
    ("aws_access_key_id", "the id is ", "AK" + "IA" + "Q7W2E9R4T6Y1U8I3"),
    ("aws_secret_access_key", "please run export AWS_SECRET_ACCESS_KEY = ", BODY[:40]),
    ("google_api_key", "the key is ", "AI" + "za" + BODY[:35]),
    ("slack_token", "the bot is ", "xo" + "xb-" + BODY[:30]),
    ("cloudflare_api_token", "set CLOUDFLARE_API_TOKEN = ", BODY[:40]),
    ("anthropic_api_key", "the key is ", "sk-" + "ant-api03-" + BODY[:80]),
    ("openai_api_key", "the key is ", "sk-" + "proj-" + BODY[:60]),
    ("carnivore_api_key", "the key is ", "ca" + "k_" + BODY[:43]),
    ("stripe_key", "the key is ", "sk" + "_live_" + BODY[:30]),
    ("huggingface_token", "the key is ", "h" + "f_" + BODY[:34]),
    ("npm_token", "the key is ", "np" + "m_" + BODY[:36]),
    ("gitlab_token", "the key is ", "gl" + "pat-" + BODY[:20]),
    ("sendgrid_key", "the key is ", "S" + "G." + BODY[:22] + "." + BODY[:43]),
    ("slack_app_token", "the key is ", "xa" + "pp-" + BODY[:30]),
    ("catalog_bot_token", "the key is ", "cb" + "t_" + BODY[:43]),
    ("cmcp_token", "the key is ", "cm" + "cp_" + BODY[:43]),
    ("url_userinfo_password", "clone https://bob:", "s3cretpw" + "0rdlong1" + "@x.co"),
    ("assigned_credential", "then export DB_PASSWORD=", "s3cretpw" + "0rdlong1"),
    ("webhook_url", "post to https://hooks.slack.com/services/", BODY[:40]),
    ("high_entropy_assignment", "then set app_secret: ", BODY[:30]),
    ("bearer_token", "Authorization: Bearer ", BODY[:40]),
    ("api_key_header", "curl -H x-api-key: ", BODY[:40]),
    ("jwt", "the session is ", JWT_PART + "." + JWT_PART + "." + BODY[:30]),
    ("cookie_header", "Cookie: session=", BODY[:32]),
    ("basic_auth", "Authorization: Basic ", "dXNlcjpwYXNz" + "d29yZDEy"),
    ("password_field", "the password: ", "hunter2" + "hunter2"),
    ("password_field", 'has "password": "', "correct horse " + 'battery"'),
    ("provider_api_key", "the key is ", "gs" + "k_" + BODY[:48]),
    ("provider_api_key", "the refresh is ", "r" + "t_" + BODY[:44]),
    ("provider_api_key", "the token is ", "do" + "p_v1_" + HEX),
    ("provider_api_key", "the token is ", "do" + "r_v1_" + HEX),
    ("provider_api_key", "the key is ", "AGE-" + "SECRET-KEY-1" + "QZ7RY4X9" * 7),
    ("telegram_bot_token", "at 1700000000 123456789:", "AA" + BODY[:33]),
    ("google_oauth_token", "the token is ", "ya" + "29." + BODY[:60]),
    ("google_oauth_token", "the refresh is ", "1" + "//0g" + BODY[:60]),
    ("command_password", "curl -sS -u admin:", "s3cretpw" + "0rdlong1"),
    ("command_password", "mysql -u root -p", "s3cretpw" + "0rdlong1"),
    ("command_password", "machine api.x.test login bob password ", "s3cretpw" + "0rdlong1"),
    ("command_password", "mongodump --host db --password ", "s3cretpw" + "0rdlong1"),
    ("command_password", "tool --db-password ", "'correct horse " + "battery'"),
    ("command_password", "openssl rsa -in k -passin x -pass pass:", "s3cretpw" + "0rdlong1"),
    ("command_password", "sshpass -v -p ", "s3cretpw" + "0rdlong1"),
    ("command_password", "redis-cli -h db -a ", "s3cretpw" + "0rdlong1"),
    ("command_password", "docker login -u bob -p ", "s3cretpw" + "0rdlong1"),
    ("command_password", "aws configure set default.aws_secret_access_key ", BODY[:40]),
    ("command_password", "aws configure set --profile p aws_secret_access_key ", BODY[:40]),
    ("command_password", "aws configure set aws_session_token --profile p ", BODY[:100]),
    ("command_password", "SSHPASS=", "s3cretpw" + "0rdlong1"),
    ("command_password", "REDISCLI_AUTH=", "s3cretpw" + "0rdlong1"),
    ("command_password", "MYSQL_PWD=", "s3cretpw" + "0rdlong1"),
    ("command_password", "mongodump --host db --password $'", "s3cretpw" + "0rdlong1" + "'"),
]

BLOCKS: Dict[str, List[str]] = {
    "pem_private_key": ["-" * 5 + "BEGIN PRIVATE " + "KEY" + "-" * 5, BODY[:64], BODY[64:], "-" * 5 + "END PRIVATE " + "KEY" + "-" * 5],
    "minisign_secret_key": ["untrusted comment: minisign " + "encrypted secret key", BODY[:100] + "=="],
}


def _columns(row: str) -> str:
    return re.sub(r" +", lambda gap: f"\x1b[{gap.end() + 1}G", row)


def _forward(row: str) -> str:
    return re.sub(r" +", lambda gap: "\x1b[C" if len(gap.group()) == 1 else f"\x1b[{len(gap.group())}C", row)


def _addressed(row: str) -> str:
    return "\x1b[7;1H" + re.sub(r" +", lambda gap: f"\x1b[7;{gap.end() + 1}H", row)


def _colored(row: str) -> str:
    return re.sub(r" +", lambda gap: f"\x1b[39m\x1b[{gap.end() + 1}G\x1b[38;5;246m", row)


DRAWN: Dict[str, Callable[[str], str]] = {
    "printed": lambda row: row, "columns": _columns, "forward": _forward, "addressed": _addressed, "colored": _colored,
}


def _shared(text: str, sizes: Callable[[], int], pause: bool = False) -> str:
    redactor = spectator_redaction.relay_redactor_factory()
    out, at = [], 0
    while at < len(text):
        size = max(1, sizes())
        out.append(redactor.feed(text[at:at + size]))
        if pause:
            out.append(redactor.flush())
        at += size
    return "".join(out) + redactor.flush(end=True)


def _only_stars(sent: str, shown: str) -> bool:
    if len(sent) != len(shown):
        return False
    escapes = {at for start, end in plain_view(sent).escapes for at in range(start, end)}
    return all(a == b or (b == "*" and at not in escapes) for at, (a, b) in enumerate(zip(sent, shown)))


def _hidden(shown: str, value: str, run: int = 8) -> bool:
    text = plain_view(shown).text
    secret = re.sub(r"^(?:[a-z]{2,4}_v1_|AGE-SECRET-KEY-|sk-(?:ant-api03|proj)-)", "", value)
    return not any(secret[at:at + run] in text for at in range(max(1, len(secret) - run + 1)))


def test_the_samples_cover_every_detector() -> None:
    assert {name for name, _, _ in SAMPLES} | set(BLOCKS) == set(ALL_DETECTORS)
    for name, before, value in SAMPLES:
        assert name in {hit.detector for hit in scan_text(before + value, trust_vendor_marker=True)}, (name, before)
    assert all(re.fullmatch(r"[a-z0-9/=_:\-]+", hint) for hints in SPACED_DETECTORS.values() for hint in hints)


@pytest.mark.parametrize("drawn", sorted(DRAWN))
@pytest.mark.parametrize("name,before,value", SAMPLES)
def test_every_shape_is_starred_however_its_spaces_are_drawn(name: str, before: str, value: str, drawn: str) -> None:
    row = DRAWN[drawn]("  run " + before + value + " and see the example")
    text = "$ start\r\n" + row + "\r\n$ done\r\n"
    dice = random.Random(name + before)
    ways = [(lambda: len(text), False), (lambda: 1, False), (lambda: dice.randint(1, 40), False), (lambda: 1, True)]
    if value.endswith('"'):
        ways.pop()
    for sizes, pause in ways:
        shown = _shared(text, sizes, pause)
        assert _hidden(shown, value), (drawn, pause)
        assert _only_stars(text, shown)
        assert "start" in shown and "done" in shown and "run" in shown


@pytest.mark.parametrize("drawn", sorted(DRAWN))
@pytest.mark.parametrize("name", sorted(BLOCKS))
def test_a_key_block_is_starred_however_its_spaces_are_drawn(name: str, drawn: str) -> None:
    text = "\r\n".join(DRAWN[drawn](row) for row in ["see below", *BLOCKS[name], "after the key"]) + "\r\n$ "
    for size in (len(text), 7):
        shown = _shared(text, lambda: size)
        assert _hidden(shown, BODY) and _only_stars(text, shown)
        assert "after" in shown and "see" in shown


@pytest.mark.parametrize("jump", ["\x1b[{same}G", "\x1b[{next}G", "\x1b[1C", "\x1b[C"])
def test_a_vendor_key_drawn_in_pieces_is_still_found(jump: str) -> None:
    head, tail = "gh" + "p_" + BODY[:10], BODY[10:36]
    row = "the token is "
    column = len(row + head) + 1
    text = _columns(row) + head + jump.format(same=column, next=column + 1) + tail + "\r\n"
    assert _hidden(_shared(text, lambda: 5), head[4:] + " " + tail)


def test_a_password_drawn_in_pieces_with_no_column_between_them_is_starred_whole() -> None:
    row = "curl -u admin:s3cre"
    text = "\r\n" + _columns(row) + f"\x1b[{len(row) + 1}G" + "tpw0rd99\x1b[3Gagain\r\n"
    shown = plain_view(redact_whole(text)).text
    assert "tpw0" not in shown and "s3cre" not in shown


def test_a_wrapped_command_line_drawn_with_jumps_is_starred() -> None:
    first, second = "s3cretpw0rd", "longer1tail9"
    text = _columns("  curl -u admin:" + first) + "\r\n\x1b[3G" + second + "\r\n\x1b[3Gdone\r\n"
    assert _hidden(_shared(text, lambda: 9), first + " " + second)


def _word_wrapped(command: str, columns: int) -> List[str]:
    rows, room = [""], columns - 8
    for at, word in enumerate(command.split(" ")):
        if at and len(rows[-1]) < room:
            rows[-1] += " "
        if len(rows[-1]) + len(word) > room and rows[-1]:
            rows.append("")
        while len(word) > room:
            rows[-1] += word[:room]
            word = word[room:]
            rows.append("")
        rows[-1] += word
    return ["\u23fa Bash(" + rows[0], *["      " + row for row in rows[1:]]]


def _placed(rows: List[str]) -> str:
    return "\x1b[2J" + "".join(f"\x1b[{at + 3};{1 if not at else 7}H" + row.strip() for at, row in enumerate(rows)) + "\x1b[40;1H"


def _stepped(down: str) -> Callable[[List[str]], str]:
    return lambda rows: "\x1b[3;1H" + "".join(
        (down.format(at + 3) + "\x1b[7G" if at else "") + row.strip() for at, row in enumerate(rows)) + "\x1b[40;1H"


def _boxed(rows: List[str]) -> str:
    wide = max(map(len, rows))
    return "\r\n" + "\r\n".join(f"\u2502 {row.strip():<{wide}} \u2502" for row in rows) + "\r\n> "


WRAPPED: List[Tuple[str, str]] = [
    ('curl -sS https://api.x.test/v1/items -H "Authorization: Bearer {}" -H "Accept: text/html"', BODY[:40]),
    ('curl -sS https://api.x.test/v1/items -H "Authorization: Bearer {}" -H "Accept: text/html"', (BODY + BODY[::-1])[:170]),
    ('curl -sS https://api.x.test/v1/items -H "Authorization: Basic {}" -H "Accept: text/html"', "dXNlcjpwYXNz" + "d29yZDEyMzQ1"),
    ('curl -sS https://api.x.test/v1/items -H "x-api-key: {}" -H "Accept: text/html"', BODY[:40]),
    ("curl -sS -X POST -d '{{\"a\": 1, \"b\": \"two words (x)\"}}' -u " + "admin:{} https://api.example.test/v1", "s3cretpw" + "0rdlong1"),
    ('curl -sS https://api.x.test/v1/items -H "Cookie: theme=dark; session={}" -v', BODY[:32]),
    ("mongodump --host db.x.test --username admin --password {} --out /tmp/dump", "s3cretpw" + "0rdlong1"),
    ("mongodump --host db.x.test --username admin --password {} --out /tmp/dump", "40718" + "2936"),
    ("mongodump --host db.x.test --username admin --password {} --out /tmp/dump", "!Zq9#kL2" + "%vR7x"),
    ("tool --host db.x.test --user admin --db-password '{}' --out /tmp/dump", "correct horse " + "battery staple"),
    ("redis-cli -h cache.x.test -p 6379 -n 4 --no-auth-warning -a {} ping", "s3cretpw" + "0rdlong1"),
    ("redis-cli -h cache.x.test -p 6379 -n 4 --no-auth-warning -a {} ping", BODY[:120]),
    ("docker login -u bob -p {} registry.x.test && docker push registry.x.test/a/b", "s3cretpw" + "0rdlong1"),
    ('mysql -h db.x.test -P 3306 -u root -p{} appdb -e "select 1"', "s3cretpw" + "0rdlong1"),
    ("aws configure set aws_secret_access_key {} && aws sts get-caller-identity", BODY[:40]),
    ("aws configure set aws_session_token {} && aws sts get-caller-identity", (BODY + BODY[::-1])[:250]),
    ("sshpass -v -p {} ssh -p 2222 root@host.x.test uptime", "s3cretpw" + "0rdlong1"),
    ("echo the refresh token of that login is now {} and is used once", "r" + "t_" + BODY[:100]),
]


@pytest.mark.parametrize("command,value", WRAPPED)
def test_a_command_line_wrapped_between_its_words_is_starred(command: str, value: str) -> None:
    for columns in (*range(41, 131, 4), 80, 100):
        rows = _word_wrapped(command.format(value) + ")", columns)
        for draw in (DRAWN["printed"], _columns):
            text = "\r\n\r\n" + "\r\n".join(map(draw, rows)) + "\r\n  \u23bf  ok\r\n\r\n> "
            shown = redact_whole(text)
            assert _hidden(shown, value), (columns, draw)
            assert _only_stars(text, shown) and "Bash" in shown and "ok" in shown
        if len(value) < columns - 8:
            for draw in (_placed, _stepped("\x1b[B"), _stepped("\x1b[{}d")):
                assert _hidden(redact_whole(draw(rows)), value), (columns, "placed")
    for columns in (58, 100):
        for draw in (DRAWN["printed"], _columns):
            text = "\r\n" + "\r\n".join(map(draw, _word_wrapped(command.format(value) + ")", columns))) + "\r\n> "
            for size, pause in ((40, False), (9, True), (1, False)):
                assert _hidden(_shared(text, lambda: size, pause), value), (columns, draw, size)


def test_an_api_key_header_that_wraps_inside_a_box_is_starred() -> None:
    command = 'curl -sS https://api.x.test/v1/items -H "x-api-key: ' + BODY[:40] + '" -H "Accept: text/html"'
    for columns in range(50, 131):
        assert _hidden(redact_whole(_boxed(_word_wrapped(command, columns))), BODY[:40]), columns


def test_a_netrc_entry_placed_under_a_row_of_text_is_starred() -> None:
    value = "s3cretpw" + "0rdlong1"
    assert _hidden(redact_whole(_placed(["on branch main", "      machine api.x.test login bob password " + value, "done"])), value)


def test_rows_of_ordinary_text_stay_readable_under_a_command() -> None:
    rows = ["  -u, --user      the user", "  --password", "      the password to use", "  --password <value>", "      Password for the server",
            "", "$ redis-cli ping", "$ ls -a /var/log", "$ docker login registry.x.test", "Login Succeeded", "$ docker run -p 8080:80 img",
            "- the bearer", "  of this letter", "- mysql is a database", "$ mkdir -p src/core"]
    for draw in (DRAWN["printed"], _columns):
        text = "\r\n".join(map(draw, rows)) + "\r\n"
        assert redact_whole(text) == text


def test_where_a_gap_is_seen() -> None:
    assert plain_view("\rab\x1b[9Gcd").gaps == (3,)
    assert plain_view("\rab\x1b[3Gcd").gaps == ()
    assert plain_view("\rab\x1b[1Gcd").gaps == ()
    assert plain_view("\x1b[4;1Hab\x1b[4;9Hcd").gaps == (0, 2)
    assert plain_view("\x1b[4;1Hab\x1b[5;1Hcd").gaps == (0, 2)
    for down in ("\x1b[E", "\x1b[B", "\x1b[2A", "\x1b[e", "\x1b[9d"):
        assert plain_view("\rab" + down + "cd").gaps == (3,), down
    assert plain_view("\x1b[4;1Hab\x1b[4dcd").gaps == (0,)
    assert plain_view("ab\x1b[31m\x1b[2C\x1b[1Ccd").gaps == (2,)
    assert plain_view("\rok \u2705\x1b[7Gcd").gaps == (5,)


@pytest.mark.parametrize("text", [
    "docker run -p 8080:80 -a stdout img", "docker login registry.x.test && docker run -p 8080:80 img", "ssh -p 2222 host",
    "sshpass -e ssh -p 2222 host", "ls -a /var/log; cp -p one two", "redis-cli ping; ls -a /var/log", "tar -p -x file.tar",
    "use the --password option", "pass --password instead of a file.", "  -p, --password string   Password", "--password-stdin < file",
    "--password $DB_PASSWORD", '--password "$DB_PASSWORD"', "--password <password>", "--password PASSWORD", "12 tests passed, one-pass build",
    "a one-password vault", "aws configure set region us-east-1", "git log --pretty=oneline", "dop_v1_ and AGE-SECRET-KEY-1 are prefixes",
    "npm run test -- --passWithNoTests src/app", "mkdir -p src/core/secret_scanning",
])
def test_ordinary_command_lines_stay_readable(text: str) -> None:
    for draw in (DRAWN["printed"], _columns):
        assert redact_whole(draw(text) + "\r\n") == draw(text) + "\r\n"


def test_a_colored_boxed_full_screen_stream_passes_unchanged() -> None:
    rows = ["\x1b[?1049h\x1b[2J\x1b[H\x1b[38;2;215;119;87m\u256d\u2500\u2500 Claude Code \u2500\u2500\u256e\x1b[39m",
            "\u2502\x1b[3GWelcome\x1b[11Gback!\x1b[40G\u2502", "\x1b[5;10H\x1b[7m menu \x1b[27m\x1b[6;1H\x1b[K\u23fa Read\x1b[8G3\x1b[10Gfiles",
            "\x1b7\x1b[1;1Hclock 12:30:01\x1b8\u4f60\u597d\t\x1b[4D\x1b[2Aup\x1b[E\x1b[3Fdown\x1b[5dx", "\x1b]0;title\x07\x1b[?25l\x1b[1;24r\x1b[u\bend"]
    text = "\r\n".join(rows * 40)
    dice = random.Random(7)
    for pause in (False, True):
        assert _shared(text, lambda: dice.randint(1, 300), pause) == text


def test_what_an_agent_or_a_plugin_reads_is_starred_before_the_escapes_go() -> None:
    import asyncio

    from src.core.mcp import wait_tools
    from src.plugins.host import feed_fanout

    text = _columns("$ curl -u admin:" + "s3cretpw" + "0rdlong1" + " https://x.test") + "\r\n"
    assert "s3cret" not in wait_tools._decode(text.encode())

    sent: List[dict] = []

    async def deliver(_plugin: str, _family: str, _seq: int, payload: dict) -> None:
        sent.append(payload)

    fan = feed_fanout.FeedFanout.__new__(feed_fanout.FeedFanout)
    fan._subscribers = lambda family: ["p"] if family == feed_fanout.FEED_SCRUBBED else []
    fan._next_seq = lambda _plugin: 1
    fan._deliver = deliver
    asyncio.run(fan._handle_chunk("ses_1", text.encode()))
    assert sent and "s3cret" not in sent[0]["text"] and "https://x.test" in sent[0]["text"]


def test_the_new_shapes_are_linear_and_never_block_a_commit() -> None:
    for seed in ("--password ", '--password "', "--password \\'a", "-pass", "--a-b-pass ", "sshpass -v ", "sshpass -p", "redis-cli -a ",
                 " -a ab", "docker login -p ab ", " -p=ab", "configure set aws_secret_access_key ", "aws_session_token --a b ", "SSHPASS=", "--password $'", "dop_v1_", "AGE-SECRET-KEY-1"):
        text = seed * (200_000 // len(seed)) + "1"
        began = time.process_time()
        scan_text(text, redaction_only.NAMES, trust_vendor_marker=True)
        assert time.process_time() - began < 2.0, seed
    assert not {hit.detector for hit in scan_text("sshpass -p " + "s3cretpw0rd ssh host")} & set(redaction_only.NAMES)


def test_drawn_output_is_read_in_linear_time() -> None:
    for lead, unit, count in (("\r\n", "curl\x1b[9Gpassword:\x1b[20G-u\x1b[30Gbearer\x1b[1G", 6000), ("", "curl login -u\r\n   a:bearer\r\n   -pass\r\n", 7000)):
        took = []
        for repeats in (count // 4, count):
            text = lead + unit * repeats
            redactor = StreamRedactor()
            began = time.process_time()
            out = redactor.feed(text) + redactor.flush(end=True)
            took.append(time.process_time() - began)
            assert len(out) == len(text)
        assert took[1] < 9 * max(took[0], 0.2), took


@pytest.mark.parametrize("after", ["", "\u2705", "\u2502", "\x07", "x"])
def test_a_long_run_of_returns_does_not_freeze_the_app(after: str) -> None:
    text = "login " + "\r" * 20_000 + after
    began = time.process_time()
    assert redact_whole(text) == text
    assert _shared(text, lambda: 4096) == text
    assert time.process_time() - began < 2.0
