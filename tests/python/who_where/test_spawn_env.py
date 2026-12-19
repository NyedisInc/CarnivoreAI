
from __future__ import annotations

import shutil

import pytest

from src.core.computers.this_label import this_label
from src.core.owner_identity import identity, names
from src.core.owner_identity.spawn_env import identity_env
from tests.test_workspace_env_reaches_terminal import _spawn_and_capture, _value_for, tmux_socket, workspace_config  # noqa: F401

requires_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not on PATH")
SPELLINGS = ("CARNIVORE_", "CLOUDE_", "CLOUDECODE_")


@requires_tmux
def test_a_new_pane_sees_the_owner_name_and_the_computer_name_under_every_spelling(tmux_socket, workspace_config, tmp_path, owner):  # noqa: F811
    owner["owner_display_name"] = "Test Owner"
    workspace_config({})
    captured = _spawn_and_capture(tmux_socket, 'printenv > "$OUT"', tmp_path)
    for prefix in SPELLINGS:
        assert _value_for(captured, f"{prefix}OWNER_NAME") == "Test Owner"
        assert _value_for(captured, f"{prefix}COMPUTER_NAME") == this_label()


def test_no_owner_name_writes_no_owner_variable_at_all(monkeypatch) -> None:
    monkeypatch.setattr(identity, "os_account_full_name", lambda uid=None: None)
    names.install(lambda: {"values": {}})
    try:
        env = identity_env()
    finally:
        names.uninstall()
    assert not [k for k in env if k.endswith("OWNER_NAME")]
    assert env["CARNIVORE_COMPUTER_NAME"] == this_label()


def test_a_name_with_control_characters_cannot_inject_a_second_variable(owner) -> None:
    owner["owner_display_name"] = "Ada\nEVIL=1"
    env = identity_env()
    assert "\n" not in env["CARNIVORE_OWNER_NAME"]
