from __future__ import annotations

from pathlib import Path

import pytest

from tests.python.design_system._sources import inline_css

pytest.importorskip("playwright.sync_api", reason="playwright is not installed, so the frame rows were NOT measured. Not a pass.")

REPO = Path(__file__).resolve().parents[3]
ENTRY = REPO / "web" / "src" / "opscenter" / "app.css"
LAYERS = REPO / "client" / "css" / "layers.css"
EPS = 0.5
PHONE = {"width": 390, "height": 844}
TABLET = {"width": 900, "height": 900}
SHORT_PX = 30
WIDE = {"width": 1440, "height": 900}
SHELL = ":root { --overlay-top: 0px; } body { margin: 0; }"


def _button(label: str, variant: str = "secondary", size: str | None = None) -> str:
    sized = f' data-size="{size}"' if size else ""
    return f'<button data-button-root="true" type="button" data-btn="{variant}"{sized} data-act>{label}</button>'


def hosted_row() -> str:
    group = (
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px">'
        + _button("add from folder", "quiet", "sm") + _button("+ build a plugin") + _button("+ install from github", "confirm")
        + "</div>"
    )
    return (
        '<div class="oc-page" data-oc-base data-frame="column"><div id="row" class="oc-page__bar" data-frame-region="tools" '
        'data-btn-density="frame" data-tool-row="line" data-hosted data-tool-align="center">'
        '<div role="search"><label class="oc-page__search"><input type="search" class="oc-field" placeholder="find a plugin"></label></div>'
        '<div class="oc-page__inset-end"><span class="oc-titlebar__sub"><span class="oc-titlebar__count">4 items</span></span>'
        f'<div class="oc-titlebar__actions">{group}</div></div></div></div>'
    )


def find_header(page_px: int) -> str:
    actions = _button("refresh", size="sm") + _button("publish a skill", size="sm") + _button("?", size="icon")
    return (
        f'<div class="oc-page" data-oc-base data-frame="column" style="width:{page_px}px">'
        '<header id="strip" class="oc-titlebar oc-titlebar--find" data-frame-region="header" data-btn-density="frame">'
        '<h1 class="oc-titlebar__title">warez</h1><span class="oc-titlebar__sub"></span>'
        '<div class="oc-titlebar__find" role="search" data-frame-region="find"><label class="oc-page__search">'
        '<input id="find" type="search" class="oc-field" placeholder="name, publisher, description"></label></div>'
        f'<div class="oc-titlebar__actions">{actions}</div></header></div>'
    )


MEASURE = """(rowId) => {
    const row = document.getElementById(rowId).getBoundingClientRect();
    const buttons = [...document.querySelectorAll('[data-act]')].map((b) => {
        const r = b.getBoundingClientRect(); return { label: b.textContent, left: r.left, right: r.right, top: r.top }; });
    const find = document.getElementById('find');
    const f = find ? find.getBoundingClientRect() : null;
    const title = document.querySelector('.oc-titlebar__title');
    const token = getComputedStyle(document.documentElement).getPropertyValue('--oc-frame-find-w').trim();
    return { rowLeft: row.left, rowRight: row.right, buttons, find: f ? { left: f.left, right: f.right, width: f.width } : null,
             titleRight: title ? title.getBoundingClientRect().right : null, findToken: token, gap: parseFloat(getComputedStyle(document.getElementById(rowId)).columnGap) || 0, scrollW: document.documentElement.scrollWidth, innerW: innerWidth };
}"""


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch(args=["--use-mock-keychain"])
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"chromium could not launch ({exc}); the frame rows were NOT measured. Not a pass.")
        yield chromium
        chromium.close()


def measure(browser, viewport: dict, markup: str, row_id: str) -> dict:
    css = LAYERS.read_text() + inline_css(ENTRY) + SHELL
    context = browser.new_context(viewport=viewport)
    try:
        page = context.new_page()
        page.set_content(f"<!doctype html><html><head><style>{css}</style></head><body>{markup}</body></html>")
        page.wait_for_timeout(100)
        return page.evaluate(MEASURE, row_id)
    finally:
        context.close()


def test_hosted_row_actions_stay_inside_the_row_on_a_phone(browser):
    got = measure(browser, PHONE, hosted_row(), "row")
    spill = {b["label"]: round(b["right"] - got["rowRight"], 1) for b in got["buttons"] if b["right"] > got["rowRight"] + EPS}
    assert not spill, f"at 390px an action runs past the tool row's right edge ({got['rowRight']}px), px over: {spill}"
    assert got["scrollW"] <= got["innerW"], f"the page is {got['scrollW']}px wide in a {got['innerW']}px window"
    lines = {round(b["top"]) for b in got["buttons"]}
    assert len(lines) > 1, "the three actions stayed on one line in a 390px row, so the measurement did not exercise the wrap"


def test_header_search_clears_the_actions_at_900(browser):
    roomy = measure(browser, WIDE, find_header(WIDE["width"]), "strip")
    spare = roomy["find"]["left"] - roomy["titleRight"] - 2 * roomy["gap"]
    need = roomy["rowRight"] - roomy["rowLeft"] - spare
    page_px = int(need) - SHORT_PX
    assert page_px < TABLET["width"], f"the planted strip needs {need}px, more than the 900px window can show"
    got = measure(browser, TABLET, find_header(page_px), "strip")
    first = min(b["left"] for b in got["buttons"])
    assert got["find"]["right"] <= first + EPS, (
        f"the header search ends at {got['find']['right']}px, under the first action at {first}px "
        f"({round(got['find']['right'] - first, 1)}px overlap)"
    )
    spill = {b["label"]: round(b["right"] - got["rowRight"], 1) for b in got["buttons"] if b["right"] > got["rowRight"] + EPS}
    assert not spill, f"an action runs past the strip's right edge, px over: {spill}"


def test_header_search_keeps_its_width_with_room(browser):
    got = measure(browser, WIDE, find_header(WIDE["width"]), "strip")
    assert got["findToken"].endswith("px"), f"--oc-frame-find-w is {got['findToken']!r}, not a px length"
    assert abs(got["find"]["width"] - float(got["findToken"][:-2])) <= EPS, (
        f"the header search is {got['find']['width']}px wide at 1440, not the slot's {got['findToken']}"
    )
