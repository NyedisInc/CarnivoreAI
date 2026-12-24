
from __future__ import annotations

import json
import os
import tempfile

os.environ.setdefault("DEFAULT_WORKING_DIR", tempfile.mkdtemp(prefix="cc_asl_wd_"))
os.environ.setdefault("LOG_DIRECTORY", tempfile.mkdtemp(prefix="cc_asl_logs_"))
os.environ.setdefault("TOTP_SECRET", "testsecretnotreal")
os.environ.setdefault("JWT_SECRET", "testjwtnotreal")

# ruff: noqa: E402
from src.core.auto_sleep import store


def _block(path):
    return json.loads(path.read_text())["auto_sleep"]


def test_leads_sleep_is_written_only_while_turned_off_and_removed_when_set_back(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"auto_sleep": {"enabled": True}}))
    store.set_settings(path, idle_minutes=90)
    assert "leads_sleep" not in _block(path)
    store.set_keep_awake(path, "abc12345", True)
    assert "leads_sleep" not in _block(path) and _block(path)["keep_awake"] == ["abc12345"]
    store.set_settings(path, leads_sleep=False)
    assert _block(path)["leads_sleep"] is False and store.read(path).leads_sleep is False
    store.set_settings(path, idle_minutes=120)
    assert _block(path)["leads_sleep"] is False
    store.set_settings(path, leads_sleep=True)
    assert "leads_sleep" not in _block(path) and store.read(path).leads_sleep is True


def test_a_block_without_the_key_reads_leads_sleep_true():
    assert store.read_block({"auto_sleep": {"enabled": True}}).leads_sleep is True
