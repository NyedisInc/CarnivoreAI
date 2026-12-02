from __future__ import annotations

import pytest


@pytest.fixture
def default_structlog():
    import structlog

    saved = structlog.get_config()
    structlog.reset_defaults()
    try:
        yield
    finally:
        structlog.configure(**saved)
