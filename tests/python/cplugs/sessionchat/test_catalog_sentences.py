
from __future__ import annotations

import re
from pathlib import Path
from typing import Set

from src.plugins.sessionchat import routes

CORE = Path(routes.__file__).parents[2] / "core"
CHAT = CORE / "session_chat"


def _literal_codes() -> Set[str]:
    return {code for path in CHAT.glob("*.py") for code in re.findall(r'ChatRefused\("([a-z_]+)"', path.read_text())}


def _passthrough_codes() -> Set[str]:
    from src.core.bookmarks import errors
    from src.core.session_chat import live

    gate = re.findall(r'^BODY_[A-Z_]+: str = "([a-z_]+)"', (CORE / "session_one_shot_gate.py").read_text(), re.M)
    host = re.findall(r'DeliveryRefused\(ADAPTER_NAME, "([a-z_]+)"', (CHAT / "live.py").read_text())
    bookmark = [errors.SessionNotFound.code, errors.NotClaudeSession.code, errors.NoConversation.code]
    return {*gate, *host, *bookmark, live.NOT_FOUND}


def test_every_code_the_chat_refuses_with_has_a_catalog_sentence() -> None:
    from src.api.error_response import error_sentences

    raised = _literal_codes() | _passthrough_codes()
    assert {"chat_off", "box_unknown", "command_not_supported", "row_not_found", "session_not_found", "not_claude", "no_conversation",
            "body_too_large", "send_it_unavailable"} <= raised
    assert sorted(code for code in raised if code not in error_sentences()) == []


def test_the_body_too_large_sentence_is_the_plain_one() -> None:
    from src.api.error_response import error_sentences

    assert error_sentences()["body_too_large"] == "message too long. send less."


def _written_reasons() -> Set[str]:
    import src.core.session_delivery.one_shot  # noqa: F401
    from src.core.session_chat import matcher, ports, receipts, sender, service
    from src.core.session_delivery import port

    named = {value for module in (matcher, ports, receipts, sender, service) for name, value in vars(module).items()
             if re.match(r"(REASON|HOLD|FAIL)_[A-Z_]+$", name) and isinstance(value, str)}
    table = {code for (adapter, code), rule in port.REFUSAL_RULES.items()
             if adapter == "tmux" and rule.disposition in (port.DISPOSITION_HELD, port.DISPOSITION_UNCERTAIN)}
    return named | table | {sender.CODE_RETURNED_TO_BOX, sender.CODE_NOT_SUBMITTED, sender.CODE_RECEIVER_CHANGED, *sender.CODES_HELD_HERE,
                            *sender.CODES_TEXT_MAY_HAVE_LANDED}


def test_every_reason_a_row_can_carry_has_a_catalog_sentence() -> None:
    from src.core.notifications.catalog_lines import read_prefixed

    reasons = _written_reasons()
    assert {"left_alone", "turn_ended_without_record", "queue_pulled_back", "transcript_rewritten", "restart_during_send", "sent_again",
            "asleep_waking", "delivery_failed", "returned_to_box", "input_box_busy"} <= reasons
    have = {key[len("session_chat.reason."):] for key in read_prefixed(("session_chat.reason.",))}
    assert sorted(reasons - have) == []
