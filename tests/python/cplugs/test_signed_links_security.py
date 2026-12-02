
from __future__ import annotations

from types import SimpleNamespace

from src.plugins.sdk import signed_links


def test_signed_links_rejects_unicode_digits_and_non_ascii_sig(monkeypatch) -> None:
    monkeypatch.setattr(
        type(signed_links.settings),
        "load_auth_config",
        lambda self: SimpleNamespace(jwt_secret="s" * 32),
    )
    now = 1_700_000_000.0
    valid = signed_links.mint("lbl", ["item1", "file1"], 3600, now=now)
    assert signed_links.verify("lbl", valid, 2, now=now) == ("item1", "file1")

    assert signed_links.verify("lbl", "item1.file1.\u00b2.sig", 2, now=now) is None
    assert signed_links.verify("lbl", "item1.file1.\u0661\u0662\u0663.sig", 2, now=now) is None

    assert signed_links.verify("lbl", valid + "\u00e9", 2, now=now) is None
    assert signed_links.verify("lbl", valid[: -1] + "\u00e9" + valid[-1:], 2, now=now) is None
