
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, List

import pytest
import structlog

from src.core.agy import accounts as agy
from src.core.pack.relay import keychain_write
from src.core.provider_ledger import keychain


def _words(line: str) -> List[str]:
    words, word, quoted, at = [], None, False, 0
    while at < len(line):
        char = line[at]
        if char == "\\":
            at += 1
            word = (word or "") + line[at]
        elif char == '"':
            quoted, word = not quoted, word or ""
        elif char.isspace() and not quoted:
            if word is not None:
                words.append(word)
            word = None
        else:
            word = (word or "") + char
        at += 1
    assert not quoted, "a quote was left open"
    return words + ([word] if word is not None else [])


@pytest.fixture
def chain(monkeypatch: pytest.MonkeyPatch) -> Any:
    items, sent = {}, []

    def run(argv: list, *, input: str, **_k: Any) -> Any:  # noqa: A002
        assert argv == ["/usr/bin/security", "-i"] and len(input.encode()) <= 4096 and input.count("\n") == 1 and input.endswith("\n")
        sent.append(input)
        words = _words(input)
        value = bytes.fromhex(words[-1]).decode() if words[-2] == "-X" else words[-1]
        items[(words[words.index("-s") + 1], words[words.index("-a") + 1])] = value
        return SimpleNamespace(returncode=0)

    def read(service: str, account: Any = None, **_k: Any) -> keychain.ItemRead:
        value = items.get((service, account))
        return keychain.ItemRead("absent" if value is None else "found", value)

    monkeypatch.setattr(keychain_write.subprocess, "run", run)
    monkeypatch.setattr(keychain, "read_item", read)
    return SimpleNamespace(items=items, sent=sent)


@pytest.mark.parametrize("value, plain", [
    ("go-keyring-base64:eyJhIjoiYisvPSJ9", True), ('say "hi"', True), ("a\\b\\\\c\\", True), ('\\"', True), ("two  words ' $x `y` ; # | & * ~ !", True),
    ("".join(map(chr, range(0x20, 0x7F))).strip(), True), ("line one\nline two", False), ("tab\tcr\rnul\x00", False), ("café", False),
])
def test_what_is_sent_is_what_is_stored(chain, value: str, plain: bool) -> None:
    agy._write(agy.COPY_SERVICE, "agy-a", value)
    assert chain.items == {(agy.COPY_SERVICE, "agy-a"): value} and (" -w " in chain.sent[0]) is plain


def test_a_login_as_long_as_one_line_can_hold_is_stored_and_a_longer_one_only_logs_its_length(chain) -> None:
    room = 4096 - len('add-generic-password -s "Carnivore agy login" -a "agy-a" -w ""\n')
    agy._write(agy.COPY_SERVICE, "agy-a", "x" * room)
    assert len(chain.sent[0]) == 4096 and room > 4000
    for value in ("y" * (room + 1), '"' * 2100, "é" * 1100):
        with structlog.testing.capture_logs() as logs, pytest.raises(agy.AgyAccountError) as err:
            agy._write(agy.COPY_SERVICE, "agy-b", value)
        assert err.value.code == "write_failed" and len(chain.sent) == 1
        assert logs[-1]["length"] == len(value) and value[:40] not in repr(logs)


def test_a_claude_write_is_byte_for_byte_what_it_was(chain) -> None:
    document = '{"claudeAiOauth": {"accessToken": "abc"}}'
    keychain_write.write_item("Claude Code-credentials-1a2b", document, account="jo")
    keychain_write.write_item("Claude Code-credentials-1a2b", document, account="jo", update=True)
    tail = '-s "Claude Code-credentials-1a2b" -a "jo" -X 7b22636c6175646541694f61757468223a207b22616363657373546f6b656e223a2022616263227d7d\n'
    assert chain.sent == ["add-generic-password " + tail, "add-generic-password -U " + tail]
    with pytest.raises(keychain_write.KeychainWriteError) as err:
        keychain_write.write_item("Claude Code-credentials-1a2b", "x" * 1900, account="jo")
    assert err.value.code == "too_large" and len(chain.sent) == 2, "its cap has not moved either"
