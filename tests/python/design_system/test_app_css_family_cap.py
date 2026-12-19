from tests.helpers.app_css import CSS_DIR, app_css_files

FAMILY_MAX_LINES = 3353


def test_app_css_family_does_not_grow() -> None:
    total = sum((CSS_DIR / name).read_text(encoding="utf-8").count("\n") for name in app_css_files())
    assert total <= FAMILY_MAX_LINES, f"app-*.css family is {total} lines, cap {FAMILY_MAX_LINES}; put new CSS in a new focused file"
