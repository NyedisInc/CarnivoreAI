
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.core.account_switch import agy_rotate
from src.core.agy import accounts as agy, login_swap
from src.core.claude_resume_argv import ProcessRow
from src.core.pack.jobs import agent_account
from src.core.pack.jobs.types import JobError
from src.core.provider_ledger import keychain
from tests.python.provider_setup.conftest import fake_security

NEW, OLD = ("gemini", "antigravity-unified"), ("gemini", "antigravity")


def copy_of(account_id: str) -> tuple:
    return ("Carnivore agy login", account_id)


@pytest.fixture
def chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    items, denied, writes = {copy_of("a"): "OLD-A", copy_of("b"): "COPY-B"}, {}, []

    def write(service: str, blob: str, *, account: str, update: bool, plain: bool) -> None:
        assert plain
        assert update == ((service, account) in items), "an item that is there is updated, never made a second time"
        writes.append((service, account))
        items[(service, account)] = blob

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(keychain, "subprocess", fake_security(items, denied))
    monkeypatch.setattr(agy.keychain_write, "write_item", write)
    moved: list = []
    monkeypatch.setattr(login_swap, "list_process_table", lambda: [ProcessRow(1, 0, "/sbin/launchd")])

    def swap() -> None:
        login_swap.activate("b", account_ids=lambda: ["a", "b"], read_pointer=lambda: "a", state_dir=tmp_path, move_pointer=moved.append)

    return SimpleNamespace(items=items, denied=denied, writes=writes, moved=moved, swap=swap, home=tmp_path, patch=monkeypatch)


@pytest.mark.parametrize("there, used", [((NEW,), NEW), ((OLD,), OLD)], ids=["only unified", "only old"])
def test_a_swap_reads_saves_back_and_writes_the_item_agy_uses(chain, there: tuple, used: tuple) -> None:
    chain.items.update({item: "LIVE-" + item[1] for item in there})
    assert agy.read_live() == "LIVE-" + used[1]
    agy.snapshot("c")
    assert chain.items[copy_of("c")] == "LIVE-" + used[1]
    chain.writes.clear()
    chain.patch.setattr(login_swap.agy_state, "closed_since_proven", lambda _sd: {"a"})
    chain.swap()
    assert chain.writes == [copy_of("a"), used] and chain.moved == ["b"], "saved back first, then written, then the pointer"
    assert chain.items[copy_of("a")] == "LIVE-" + used[1] and chain.items[used] == "COPY-B"
    assert [item for item in (NEW, OLD) if item in chain.items] == [item for item in (NEW, OLD) if item in there], "no second live item"


@pytest.mark.parametrize("there, code", [((), "no_live_login"), ((NEW, OLD), "two_live_logins")], ids=["neither", "both"])
def test_a_swap_never_guesses_which_item_agy_uses(chain, there: tuple, code: str) -> None:
    chain.items.update({item: "LIVE-" + item[1] for item in there})
    (chain.home / ".gemini").mkdir()
    (chain.home / ".gemini" / "antigravity-unified-session").touch()
    before = dict(chain.items)
    with pytest.raises(agy.AgyAccountError) as err:
        chain.swap()
    assert err.value.code == code and chain.items == before and chain.moved == []


@pytest.mark.parametrize("status", [36, 51, 128, "timeout"])
@pytest.mark.parametrize("there", [(NEW,), (NEW, OLD)], ids=["only unified", "both"])
def test_a_refused_read_is_not_an_absent_login_and_nothing_is_written(chain, status: Any, there: tuple) -> None:
    chain.items.update({item: "LIVE-A" for item in there})
    chain.denied[NEW] = status
    for read in (agy.read_live, lambda: agy.snapshot("c"), chain.swap, lambda: agy_rotate._refuse_another_login(
            "c", False, "c", [SimpleNamespace(id="a", provider="antigravity")])):
        with pytest.raises(agy.AgyAccountError) as err:
            read()
        assert err.value.code == "live_unreadable"
    assert chain.writes == [] and chain.moved == []
    with pytest.raises(JobError) as job:
        agent_account.resolve_target_account("agy", None, None, chain.home / "missing.json")
    assert job.value.code == "account_not_usable" and "keychain" in str(job.value)


def test_adding_is_allowed_with_both_items_and_takes_the_unified_one(chain) -> None:
    chain.items.update({NEW: "LIVE-new", OLD: "LIVE-old"})
    agy.snapshot("c")
    assert chain.items[copy_of("c")] == "LIVE-new"


def test_an_item_that_holds_nothing_is_not_a_login_to_switch(chain) -> None:
    chain.items[NEW] = ""
    assert agy.read_live() is None
    with pytest.raises(agy.AgyAccountError) as err:
        chain.swap()
    assert err.value.code == "no_live_login" and chain.writes == []


def test_a_login_is_never_in_what_is_printed(chain) -> None:
    chain.items[NEW] = "LIVE-A"
    assert "LIVE-A" not in repr(agy.live_item()) + repr(keychain.read_item(*NEW[:1], account=NEW[1]))
