
from __future__ import annotations

import asyncio
import re
from typing import Any, Callable, Set, Tuple

import pytest

from src.core.session_delivery import port
from src.core.session_delivery.one_shot import TmuxPasteAdapter
from src.core.session_one_shot_gate import PANE_DIALOG_OPEN
from src.core.session_status import STATUS_QUESTION
from src.core import session_one_shot_gate
from src.core.sessions import guarded_paste
from tests.helpers.one_shot_fakes import CREATED_ID


def test_route_and_port_refuse_a_dialog_open_pane_with_one_code(one_shot_client: Callable[..., Tuple[Any, Any]]) -> None:
    client, backend = one_shot_client(activity_status=STATUS_QUESTION)
    response = client.post(f"/sessions/{CREATED_ID}/skills/one-shot", json={"text": "hello"})
    assert response.status_code == 409
    route_code = response.json()["detail"]["code"]

    app_state = client.app.state
    with pytest.raises(port.DeliveryRefused) as caught:
        asyncio.run(port.deliver(TmuxPasteAdapter(app_state), CREATED_ID, port.TextInput("hello")))
    refused = caught.value
    assert route_code == refused.code == PANE_DIALOG_OPEN
    assert refused.qualified_code == "tmux.pane_dialog_open"
    assert port.http_status(refused) == response.status_code
    assert backend.pastes == []


def test_a_declared_but_unbuilt_input_kind_is_refused_before_the_adapter(one_shot_client: Callable[..., Tuple[Any, Any]]) -> None:
    client, backend = one_shot_client()
    with pytest.raises(port.DeliveryRefused) as caught:
        asyncio.run(port.deliver(TmuxPasteAdapter(client.app.state), CREATED_ID, port.CommandInput("/clear")))
    assert caught.value.qualified_code == "tmux.input_kind_unsupported"
    assert backend.pastes == []


def test_adapter_refuses_a_non_text_input_called_directly(one_shot_client: Callable[..., Tuple[Any, Any]]) -> None:
    client, backend = one_shot_client()
    with pytest.raises(port.DeliveryRefused) as caught:
        asyncio.run(TmuxPasteAdapter(client.app.state).deliver(CREATED_ID, port.CommandInput("/clear")))
    assert caught.value.qualified_code == "tmux.input_kind_unsupported"
    assert backend.pastes == []


def test_receipt_records_the_sanitised_text_and_how_it_went(one_shot_client: Callable[..., Tuple[Any, Any]]) -> None:
    client, backend = one_shot_client()
    receipt = asyncio.run(port.deliver(TmuxPasteAdapter(client.app.state), CREATED_ID, port.TextInput("a\x07b  \n")))
    assert isinstance(receipt, port.PositionalReceipt)
    assert receipt.body_norm == "ab"
    assert receipt.delivered_via == port.VIA_PASTE


_CODE_SHAPE = re.compile(r"^[a-z]+(_[a-z0-9]+)+$")


def _raisable_codes() -> Set[str]:
    found: Set[str] = set()
    for module in (session_one_shot_gate, guarded_paste):
        found.update(v for k, v in vars(module).items() if k.isupper() and isinstance(v, str) and _CODE_SHAPE.match(v))
    return found


def test_every_code_the_gate_and_paste_can_raise_is_mapped() -> None:
    from src.core.session_delivery import one_shot

    census = _raisable_codes()
    assert {"pane_dialog_open", "body_empty", "paste_not_settled", "session_gone"} <= census
    unmapped = {code for code in census if port.DeliveryRefused("tmux", code).qualified_code != f"tmux.{code}"}
    assert unmapped == set(), f"codes with no tmux row: {sorted(unmapped)}"
    assert set(one_shot.TMUX_RULES) == census


def test_a_neutral_code_needs_no_adapter_row() -> None:
    assert port.DeliveryRefused("headless", port.INPUT_KIND_UNSUPPORTED).qualified_code == "headless.input_kind_unsupported"
    assert port.DeliveryRefused("headless", "weird").qualified_code == "headless.unmapped"
