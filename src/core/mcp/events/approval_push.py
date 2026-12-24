
from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import structlog

from src.core.mcp.caller import TOKEN_ID_PREFIX
from src.core.mcp.events.catalog import EVENT_AGENT_MESSAGE, scrub_summary
from src.core.mcp.events.owner_link import LinkStore, choices_for, get_store, requester_of

logger = structlog.get_logger()

SOURCE_APPROVAL = "approval"
LINK_FRAGMENT = "#approval-link/"


def link_url(base: Optional[str], token: str) -> str:
    origin = (base or "").strip().rstrip("/")
    if not origin.startswith(("http://", "https://")) or any(ch in origin for ch in " \t\r\n?#") or "@" in origin.split("//", 1)[1]:
        from src.config import settings  # noqa: PLC0415

        origin = f"http://localhost:{settings.port}"
    return f"{origin}/{LINK_FRAGMENT}{token}"


_ID_SHAPED = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def _correlation(item: Dict[str, Any]) -> Dict[str, Optional[str]]:
    args = item.get("args") if isinstance(item.get("args"), dict) else {}
    pick = lambda *keys: next((str(v) for k in keys for v in (item.get(k), args.get(k)) if isinstance(v, (str, int)) and _ID_SHAPED.fullmatch(str(v))), None)  # noqa: E731
    return {"thread_id": pick("thread_id", "thread"), "task": pick("task", "task_id", "card_id", "card")}


def build_envelope(item: Dict[str, Any], choices: List[Dict[str, Any]], link: str, expires_at: float, ttl_minutes: int) -> Dict[str, Any]:
    s = lambda v, n=300: scrub_summary(v, max_chars=n)  # noqa: E731
    fingerprint = str(item.get("fingerprint") or item["id"])
    agent = s(requester_of(item), 80)
    project = s(item.get("project"), 80) or None
    question = s(item.get("question") or item.get("summary") or item.get("action") or "an owner decision is needed", 400)
    shown = [{"id": c["id"], "label": s(c["label"], 120), "consequence": s(c["consequence"], 300),
              "recommended": c["recommended"], "needs_text": c["needs_text"]} for c in choices]
    recommended = next((c["label"] for c in shown if c["recommended"]), None)
    corr = _correlation(item)
    listing = "; ".join(f"{i}) {c['label']}: {c['consequence']}" for i, c in enumerate(shown, 1))
    where = f" in project {project}" if project else ""
    cut = bool(item.get("body"))
    short = "This is a short form; the link shows the full request. " if cut else ""
    text = (f"{agent}{where} is waiting on the owner. {question} {short}Choices: {listing}. "
            + (f"The agent recommends: {recommended}. " if recommended else "No option is recommended. ")
            + f"To decide, open this one-time link in the signed-in Carnivore app, it expires in {ttl_minutes} minutes: {link} "
            "Confirming here, a spoken yes or a push does not approve anything; only that link does.")
    return {
        "message_id": "apr_" + hashlib.sha256(f"{item['id']}|{fingerprint}".encode()).hexdigest()[:20],
        "source": SOURCE_APPROVAL, "thread_id": corr["thread_id"], "in_reply_to": None,
        "sender_id": str(item.get("session_id") or "carnivore"), "sender_name": agent,
        "session_id": str(item["session_id"]) if item.get("session_id") else None, "project": project,
        "summary": question, "text": text,
        "approval": {
            "approval_id": str(item["id"]), "approval_kind": str(item.get("kind") or item.get("source")),
            "fingerprint": fingerprint, "agent": agent, "session_name": s(item.get("session_name"), 80) or None,
            "requester": agent, "cut": cut, "question": question, "action": s(item.get("action"), 64) or None, "choices": shown,
            "recommended": recommended, "task": corr["task"], "thread_id": corr["thread_id"],
            "link": link, "link_expires_at": expires_at, "owner_approval_required": True,
        },
    }


def without_link(data: Dict[str, Any], link: str) -> Dict[str, Any]:
    return {**data, "text": data["text"].replace(link, "[one-time link sent live only]"), "approval": {**data["approval"], "link": ""}}


class ApprovalPush:

    def __init__(self, *, get_inbox: Callable[[], Any], get_dispatcher: Callable[[], Any], base_url: Callable[[], Optional[str]],
                 links: Optional[LinkStore] = None) -> None:
        self._inbox, self._dispatcher, self._base = get_inbox, get_dispatcher, base_url
        self._links = links if links is not None else get_store()
        self._tasks: Set[asyncio.Task] = set()

    def on_gain(self, gained: List[Tuple[str, str]]) -> None:
        ids = {item_id for _source, item_id in gained}
        try:
            task = asyncio.get_running_loop().create_task(self.push(ids))
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def on_lost(self, lost: List[Tuple[str, str]]) -> None:
        self._links.revoke_items(item_id for _source, item_id in lost)

    async def push(self, item_ids: Set[str]) -> int:
        inbox, dispatcher = self._inbox(), self._dispatcher()
        if inbox is None or dispatcher is None:
            return 0
        try:
            items = [i for i in await inbox.list_items() if i.get("id") in item_ids]
            principals = sorted({s.principal_id for s in dispatcher.store.list_active(event_name=EVENT_AGENT_MESSAGE)
                                 if s.principal_id.startswith(TOKEN_ID_PREFIX) and not s.arguments})
        except Exception as exc:  # noqa: BLE001
            logger.warning("approval_push_read_failed", error_type=type(exc).__name__)
            return 0
        sent = 0
        for item in items:
            choices = choices_for(item)
            if not choices:
                continue
            fingerprint = str(item.get("fingerprint") or item["id"])
            for principal in principals:
                token, expires_at = self._links.mint(source=item["source"], item_id=item["id"], fingerprint=fingerprint, principal=principal)
                link = link_url(self._base(), token)
                data = build_envelope(item, choices, link, expires_at, self._links.ttl_minutes)
                key = hashlib.sha256(f"{principal}|{item['id']}|{fingerprint}".encode()).hexdigest()[:24]
                dispatcher.offer_event(event_name=EVENT_AGENT_MESSAGE, data=data, target_principal=principal,
                                       event_id=f"evt_ap_{key}", correlation_id=data["message_id"], log_data=without_link(data, link))
                sent += 1
        return sent
