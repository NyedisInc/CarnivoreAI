
from __future__ import annotations

import json
from typing import Any, Dict

import pytest

from src.core.timeline import bodies
from tests.python.timeline.exposure_helpers import CONV
from tests.python.timeline.test_t5_fix_reads import KEY, _url


def _write(main: Any, prompt: Any) -> None:
    first = {"type": "user", "uuid": "u-1", "timestamp": "2026-11-01T10:00:00.000Z", "message": {"role": "user", "content": "start"}}
    queued = {"type": "attachment", "uuid": "a-1", "timestamp": "2026-11-01T10:00:05.000Z",
              "attachment": {"type": "queued_command", "prompt": prompt, "commandMode": "prompt"}}
    main.parent.mkdir(parents=True, exist_ok=True)
    main.write_bytes(b"".join(json.dumps(r, separators=(",", ":")).encode() + b"\n" for r in (first, queued)))


def _queued_body(client: Any) -> Dict[str, Any]:
    events = client.get(_url("events"), params={"after": f"{CONV}:main:0:"}).json()["events"]
    queued = next(e for e in events if e["kind"] == "prompt" and e["data"].get("origin") == "queued")
    return client.get(_url(f"events/{queued['id']}")).json()


def test_a_queued_prompt_string_body_is_its_text(api) -> None:
    client, main = api
    _write(main, "please also fix the footer")
    assert _queued_body(client)["body"] == "please also fix the footer"


def test_a_queued_prompt_of_text_blocks_is_joined(api) -> None:
    client, main = api
    _write(main, [{"type": "text", "text": "one "}, {"type": "image", "source": {}}, {"type": "text", "text": "two"}])
    assert _queued_body(client)["body"] == "one two"


def test_a_queued_prompt_body_is_redacted_and_cut_like_any_prompt(api) -> None:
    client, main = api
    _write(main, "token " + KEY + " " + "x" * (bodies.MAX_BODY_CHARS + 50))
    shown = _queued_body(client)
    assert KEY[:8] not in shown["body"] and shown["truncated"] is True and len(shown["body"]) == bodies.MAX_BODY_CHARS
