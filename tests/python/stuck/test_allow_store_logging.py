
from __future__ import annotations

import json

from structlog.testing import capture_logs

from src.core.stuck import allow_store
from src.core.stuck.constants import ALLOW_CONFIG_KEY


def _unreadable(logs):
    return [e for e in logs if e["event"] == "stuck_allow_unreadable"]


def test_a_broken_config_is_logged_once_across_many_reads(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text("{ not json")
    with capture_logs() as logs:
        reads = [allow_store.read_patterns(cfg) for _ in range(5)]
    assert reads == [()] * 5
    assert len(_unreadable(logs)) == 1


def test_a_new_failure_after_a_repair_is_logged_again(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text("{ not json")
    with capture_logs() as logs:
        allow_store.read_patterns(cfg)
        cfg.write_text(json.dumps({ALLOW_CONFIG_KEY: ["rsync"]}))
        assert allow_store.read_patterns(cfg) == ("rsync",)
        cfg.write_text("{ broken again, different length")
        allow_store.read_patterns(cfg)
        allow_store.read_patterns(cfg)
    assert len(_unreadable(logs)) == 2
