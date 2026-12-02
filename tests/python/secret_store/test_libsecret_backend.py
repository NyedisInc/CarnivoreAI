
from __future__ import annotations

import json
import stat
import time

import pytest

from src.core import relay_keychain as rk
from src.core.secret_store import libsecret

SERVICE = "ai.carnivore.test.libsecret"
SECRET = "placeholder-value-one"

SECRET_TOOL = r'''#!/bin/sh
D="$FAKE_DIR"
echo "$@" >> "$D/argv.log"
MODE=$(cat "$D/mode")
cmd="$1"; shift
if [ "$MODE" = nokeyring ]; then
  [ "$cmd" = store ] && sleep 30
  exit 1
fi
while [ $# -gt 0 ]; do
  case "$1" in service) svc="$2"; shift 2;; account) acct="$2"; shift 2;; *) shift;; esac
done
key="$svc|$acct"
case "$cmd" in
  store) v=$(cat); printf '%s' "$v" > "$D/item-$(echo "$key" | tr '|/' '__')";;
  lookup) f="$D/item-$(echo "$key" | tr '|/' '__')"; [ -f "$f" ] || exit 1; cat "$f";;
  clear) f="$D/item-$(echo "$key" | tr '|/' '__')"; [ -f "$f" ] || exit 1; rm "$f";;
esac
'''

BUSCTL = r'''#!/bin/sh
MODE=$(cat "$FAKE_DIR/mode")
case "$*" in
  *ReadAlias*) [ "$MODE" = nokeyring ] && echo 'o "/"' || echo 'o "/org/freedesktop/secrets/collection/login"';;
  *Locked*) echo 'b false';;
esac
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    for name, body in (("secret-tool", SECRET_TOOL), ("busctl", BUSCTL)):
        path = tmp_path / name
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "mode").write_text("ok")
    monkeypatch.setenv("FAKE_DIR", str(tmp_path))
    monkeypatch.setattr(libsecret, "SECRET_TOOL_BIN", str(tmp_path / "secret-tool"))
    monkeypatch.setattr(libsecret, "BUSCTL_BIN", str(tmp_path / "busctl"))
    monkeypatch.setattr(libsecret, "TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(libsecret, "_cache", {"until": 0.0})
    monkeypatch.setattr(rk.sys, "platform", "linux")
    return tmp_path


def test_round_trip_keeps_the_value_off_argv(fake):
    rk.write_password(SERVICE, "acct", SECRET)
    assert rk.read_password_state(SERVICE, "acct") == (rk.READ_OK, SECRET)
    with pytest.raises(rk.KeychainWriteError):
        rk.write_password(SERVICE, "acct", SECRET, replace=False)
    assert rk.delete_password(SERVICE, "acct") is True
    assert rk.read_password_state(SERVICE, "acct") == (rk.READ_ABSENT, None)
    assert SECRET not in (fake / "argv.log").read_text()


def test_no_keyring_is_unavailable_never_absent_and_write_fails_fast(fake):
    (fake / "mode").write_text("nokeyring")
    assert rk.read_password_state(SERVICE, "acct") == (rk.READ_UNAVAILABLE, None)
    log = fake / "argv.log"
    assert not log.exists()
    started = time.monotonic()
    with pytest.raises(rk.KeychainWriteError, match="no default keyring"):
        rk.write_password(SERVICE, "acct", SECRET)
    assert time.monotonic() - started < 1.0
    assert not log.exists()


def test_store_that_hangs_is_cut_off_with_a_plain_message(fake, monkeypatch):
    (fake / "mode").write_text("nokeyring")
    monkeypatch.setattr(libsecret, "status", lambda: libsecret.StoreStatus("ok"))
    started = time.monotonic()
    with pytest.raises(rk.KeychainWriteError, match="keyring"):
        rk.write_password(SERVICE, "acct", SECRET)
    assert time.monotonic() - started < 5.0


def test_security_binary_stays_inside_the_allow_list():
    from pathlib import Path
    root = Path(__file__).resolve().parents[3] / "src"
    allowed = {"core/secret_store/macos.py", "core/relay_keychain.py", "core/pack/relay/keychain_write.py",
               "core/provider_ledger/keychain.py", "core/argent/overlay_agy.py"}
    found = {str(p.relative_to(root)) for p in root.rglob("*.py")
             if "/usr/bin/security" in (text := p.read_text(errors="ignore")) or '["security"' in text}
    assert found <= allowed, sorted(found - allowed)
    assert "core/secret_store/macos.py" in found
