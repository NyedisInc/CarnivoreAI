import re

import pytest

from tests.helpers.app_css import CSS_DIR, REPO, app_css_files

MAX_LINES = 500
SEARCH_ROOTS = ("client", "web/src", "scripts", "tests/manual")
SEARCH_SUFFIXES = (".html", ".ts")
_LINK_RE = re.compile(r'["\'][^"\'\s<>]*/(app-[a-z-]+\.css)(?:\?[^"\']*)?["\']')


def _is_listing_source(path) -> bool:
    rel = path.relative_to(REPO).as_posix()
    return path.suffix in SEARCH_SUFFIXES and "/dist/" not in rel and not rel.endswith(".test.ts")


def listing_sources() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for root in SEARCH_ROOTS:
        for path in sorted((REPO / root).rglob("*")):
            if path.is_file() and _is_listing_source(path):
                linked = _LINK_RE.findall(path.read_text(encoding="utf-8"))
                if linked:
                    found[path.relative_to(REPO).as_posix()] = linked
    return found


def test_discovery_finds_the_known_pages() -> None:
    found = listing_sources()
    for page in ("client/index.html", "client/popout.html", "client/style-guide.html",
                 "web/src/widget-harness/index.html", "web/src/widget-preview/protocol.ts",
                 "scripts/contrast/harness.html"):
        assert page in found, f"{page} was not discovered"
    assert any(p.startswith("scripts/archive/verify/") for p in found)
    assert any(p.startswith("tests/manual/") for p in found)


@pytest.mark.parametrize("page", sorted(listing_sources()))
def test_page_links_the_split_files_in_load_order(page: str) -> None:
    text = (REPO / page).read_text(encoding="utf-8")
    assert _LINK_RE.findall(text) == app_css_files(), f"{page} must link the app-*.css files once each, in cascade order"
    assert "css/styles.css" not in text


def test_no_split_file_is_missing_or_past_the_cap() -> None:
    names = app_css_files()
    assert not (CSS_DIR / "styles.css").exists(), "styles.css was split; do not bring it back"
    assert sorted(p.name for p in CSS_DIR.glob("app-*.css")) == sorted(names), "a file on disk is not in the manifest"
    for name in names:
        lines = (CSS_DIR / name).read_text(encoding="utf-8").count("\n")
        assert lines <= MAX_LINES, f"{name} is {lines} lines, past {MAX_LINES}"
