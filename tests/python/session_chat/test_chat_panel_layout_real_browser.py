
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api", reason="Playwright is not installed: the chat panel's geometry was NOT measured")
from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.widgets.harness import CHROMIUM_ARGS, PAGE, build_if_stale, serve, wait_ready  # noqa: E402

QUERY = "widget=core.sessionchat&zone=terminal&size=l&fixture=data&theme={theme}&w={w}&h=420&host=tab"
THEMES = ("carnivore", "blade_runner")
WIDTHS = (320, 462, 900)
TOLERANCE = 1
WIDE_ITEM_PX = 628

LEVEL_JS = """() => {
  const row = document.querySelector('header[data-widget-head]').getBoundingClientRect();
  const level = document.querySelector('header[data-widget-head] .oc-segmented');
  if (!level) return { missing: true, inStrip: !!document.querySelector('.oc-frame-strip .oc-segmented') };
  const box = level.getBoundingClientRect();
  const name = document.querySelector('header[data-widget-head] [data-sc-name]').getBoundingClientRect();
  return { missing: false, inStrip: !!document.querySelector('.oc-frame-strip .oc-segmented'), rowLeft: row.left, rowRight: row.right, left: box.left, right: box.right,
           height: box.height, client: level.clientWidth, scroll: level.scrollWidth, nameRight: name.right, font: getComputedStyle(level.querySelector('[role=radio]')).fontSize,
           words: [...level.querySelectorAll('[role=radio]')].map((b) => b.textContent.trim()), caption: !!level.querySelector('.oc-segmented__caption') };
}"""


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    try:
        build_if_stale()
    except Exception as exc:
        pytest.skip(f"the widget harness did not build, so the chat panel's geometry was NOT measured: {exc}")
    httpd, url = serve()
    yield url
    httpd.shutdown()


def open_panel(base: str, pw: Any, width: int, theme: str = "carnivore") -> tuple[Any, Any]:
    try:
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
    except Exception as exc:
        pytest.skip(f"Chromium is unavailable, so the chat panel's geometry was NOT measured: {exc}")
    tab = browser.new_page(viewport={"width": 1100, "height": 700})
    tab.goto(f"{base}{PAGE}?{QUERY.format(theme=theme, w=width)}")
    wait_ready(tab)
    assert not tab.evaluate("document.hidden"), "a hidden tab freezes layout and would manufacture a result"
    tab.wait_for_timeout(600)
    return browser, tab


@pytest.mark.parametrize("theme", THEMES)
def test_nothing_inside_can_scroll_the_frame_sideways(base: str, theme: str) -> None:
    with sync_playwright() as pw:
        browser, page = open_panel(base, pw, 462, theme)
        page.evaluate(
            """(px) => { const wide = document.createElement('div'); wide.style.cssText = `flex:none;width:${px}px;height:10px`;
              document.querySelector('.oc-frame-strip').appendChild(wide); }""",
            WIDE_ITEM_PX,
        )
        got = page.evaluate("(() => { const f = document.querySelector('.oc-frame'); f.scrollLeft = 54; return { client: f.clientWidth, scroll: f.scrollWidth, left: f.scrollLeft }; })()")
        print(theme, got)
        browser.close()
    assert got["left"] == 0, f"the frame slid sideways: {got}"


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("width", WIDTHS)
def test_the_level_switch_is_small_and_quiet_at_the_right_of_the_title_row(base: str, width: int, theme: str) -> None:
    with sync_playwright() as pw:
        browser, page = open_panel(base, pw, width, theme)
        got = page.evaluate(LEVEL_JS)
        print(width, theme, got)
        browser.close()
    assert not got["missing"], f"the level switch is not in the chat's title row: {got}"
    assert not got["inStrip"], f"the level switch is still in the terminal's tab strip: {got}"
    assert not got["caption"] and got["words"] == ["talk", "work"], f"it is more than talk and work: {got}"
    assert got["font"] == "11px" and got["height"] <= 22, f"it is not the small quiet size: {got}"
    assert got["scroll"] <= got["client"] + TOLERANCE, f"an option is cut off inside it: {got}"
    assert got["left"] >= got["rowLeft"] - TOLERANCE and got["right"] <= got["rowRight"] + TOLERANCE, f"it runs outside the title row: {got}"
    assert got["nameRight"] <= got["left"] + TOLERANCE, f"it lies over the session name: {got}"
