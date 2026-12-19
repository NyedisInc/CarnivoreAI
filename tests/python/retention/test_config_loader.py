
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict

import pytest

from src.config import auth_loader
from src.config.auth import AuthConfig
from src.core.retention.service import RetentionService

NOT_PASSED = {"catalog": "honoring it would redirect the catalog's network addresses; ruled separately (#3567)"}


def _load(tmp_path: Path, body: Dict[str, Any]):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(body))
    return auth_loader.load(path, totp_secret="t", jwt_secret="j")


def test_retention_enabled_false_loads_as_off_and_the_schedule_runs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _load(tmp_path, {"retention": {"enabled": False}}).retention
    assert cfg.enabled is False
    runs = []
    service = RetentionService(lambda: None, lambda: cfg)
    monkeypatch.setattr(service, "run", lambda *a, **k: runs.append(a))
    from src.core.retention.scheduler import run_forever

    async def go() -> None:
        task = asyncio.ensure_future(run_forever(service, startup_delay=0))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert runs == []


def test_the_values_in_the_block_are_honored(tmp_path: Path) -> None:
    cfg = _load(tmp_path, {"retention": {"scratch_idle_hours": 72, "keep_db_backups": 5}}).retention
    assert cfg.scratch_idle_hours == 72 and cfg.keep_db_backups == 5 and cfg.enabled is True


def test_an_absent_block_keeps_the_defaults_on(tmp_path: Path) -> None:
    assert _load(tmp_path, {}).retention.enabled is True


@pytest.mark.parametrize("bad", [{"enabled": "banana"}, {"scratch_idle_hours": 0}, {"keep_db_backups": -1}, "nope", ["x"]])
def test_a_present_but_invalid_block_turns_housekeeping_off_and_is_logged(tmp_path: Path, monkeypatch, bad) -> None:
    logged = []
    monkeypatch.setattr(auth_loader.logger, "warning", lambda event, **k: logged.append(event))
    assert _load(tmp_path, {"retention": bad}).retention.enabled is False
    assert "invalid_retention_config_block" in logged


def test_every_auth_config_field_reaches_the_loaded_object(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: Dict[str, Any] = {}
    real = auth_loader.AuthConfig

    def spy(**kwargs: Any) -> AuthConfig:
        seen.update(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(auth_loader, "AuthConfig", spy)
    _load(tmp_path, {})
    missing = set(AuthConfig.model_fields) - set(seen) - set(NOT_PASSED)
    assert not missing, f"AuthConfig fields the loader never passes: {sorted(missing)}"
    assert set(NOT_PASSED) <= set(AuthConfig.model_fields)


def test_an_unknown_key_in_the_block_is_logged_by_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    logged = []
    monkeypatch.setattr(auth_loader.logger, "warning", lambda event, **k: logged.append((event, k)))
    cfg = _load(tmp_path, {"retention": {"enable": False, "scratch_idle_hours": 72}}).retention
    assert cfg.enabled is True and cfg.scratch_idle_hours == 72
    assert ("unknown_retention_config_keys", {"keys": ["enable"]}) in logged
