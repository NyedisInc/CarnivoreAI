
from __future__ import annotations

from typing import Any, Dict, List

from tests.python.timeline.fold_fixtures import assistant, result, user
from tests.python.timeline.shadow_t14c_support import CONV, build, shadows, tool_call

HUMAN: Dict[str, Any] = {"origin": {"kind": "human"}, "promptSource": "typed"}


def typed(second: int, text: str, **extra: Any) -> Dict[str, Any]:
    return user(second, text, **{**HUMAN, **extra})


def reply(second: int, text: str = "reply", msg: str = "m1", stop: str = "end_turn", **extra: Any) -> Dict[str, Any]:
    return assistant(second, [{"type": "text", "text": text}], msg=msg, stop=stop, **extra)


def conversation(*texts: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for at, text in enumerate(texts):
        records += [typed(at * 10, text), reply(at * 10 + 1, msg=f"m{at}")]
    return records


def send_call(second: int, call_id: str, to: str = "peer", body: str = "BODYWORDS", **extra: Any) -> Dict[str, Any]:
    record = tool_call(second, call_id, "SendMessage", to=to, message=body)
    record.update(extra)
    return record


def send_result(second: int, call_id: str, success: Any = True, msg_id: str = "native1", is_error: bool = False, **extra: Any) -> Dict[str, Any]:
    block: Dict[str, Any] = {"type": "tool_result", "tool_use_id": call_id, "content": "sent"}
    if is_error:
        block["is_error"] = True
    return user(second, [block], toolUseResult={"success": success, "msg_id": msg_id}, **extra)


def peer_message(second: int, name: str = "bob", msg_id: str = "peer1", body: str = "hello there", **extra: Any) -> Dict[str, Any]:
    text = f'<cross-session-message from-name="{name}">\n{body}\n</cross-session-message>'
    return user(second, text, origin={"kind": "peer", "msg_id": msg_id, "name": name, "body": body}, isMeta=True, promptSource="system", **extra)


__all__ = ["CONV", "HUMAN", "assistant", "build", "conversation", "peer_message", "reply", "result", "send_call", "send_result",
           "shadows", "tool_call", "typed", "user"]
