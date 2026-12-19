
from __future__ import annotations

import pytest

from src.core.agy import accounts as agy


class FakeKeychain:

    def __init__(self, live=None, copies=None):
        self.live = live
        self.copies = dict(copies or {})
        self.log = []

    def live_item(self):
        return agy.LiveItem(agy.OLD_ACCOUNT, self.live is not None, self.live)

    def read_copy(self, account_id):
        return self.copies.get(account_id)

    def write(self, service, account, blob):
        self.log.append((service, account, blob))
        if service == agy.LIVE_SERVICE:
            self.live = blob
        else:
            self.copies[account] = blob


@pytest.fixture
def kc(monkeypatch):
    fake = FakeKeychain(live="LIVE-A", copies={"a": "OLD-A", "b": "COPY-B"})
    monkeypatch.setattr(agy, "live_item", fake.live_item)
    monkeypatch.setattr(agy, "read_copy", fake.read_copy)
    monkeypatch.setattr(agy, "_write", fake.write)
    return fake


def test_snapshot_copies_the_live_blob_and_refuses_with_none(kc):
    agy.snapshot("c")
    assert kc.copies["c"] == "LIVE-A" and kc.log[-1][0] == agy.COPY_SERVICE
    kc.live = None
    with pytest.raises(agy.AgyAccountError) as err:
        agy.snapshot("d")
    assert err.value.code == "no_live_login"


def test_account_id_for_email_is_a_valid_slug():
    from src.config.provider_accounts import ProviderAccount

    account_id = agy.account_id_for_email("Alice.Doe+x@Example.com")
    assert account_id == "agy-alice-doe-x-example-com"
    ProviderAccount(id=account_id, name="x", provider="antigravity")
    with pytest.raises(agy.AgyAccountError):
        agy.account_id_for_email("  ")


def test_secret_is_written_on_stdin_never_argv(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs.get("input")))

        class Done:
            returncode = 0
            stdout = ""
            stderr = ""

        return Done()

    from src.core.pack.relay import keychain_write

    store = {}
    monkeypatch.setattr(keychain_write.subprocess, "run", fake_run)
    monkeypatch.setattr(agy.keychain, "read_item", lambda service, account=None: agy.keychain.ItemRead("absent"))
    monkeypatch.setattr(agy.keychain, "read_password", lambda service, account=None: store.get((service, account)) or ("SECRETBLOB" if calls else None))
    agy._write(agy.COPY_SERVICE, "a", "SECRETBLOB")
    argv, stdin = calls[0]
    assert "SECRETBLOB" not in " ".join(argv) and '-w "SECRETBLOB"' in (stdin or "")
