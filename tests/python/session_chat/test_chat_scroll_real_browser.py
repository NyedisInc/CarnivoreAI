
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("playwright.sync_api", reason="Playwright is not installed: the chat's scroll geometry was NOT measured")
from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.widgets.harness import CHROMIUM_ARGS, PAGE, build_if_stale, serve, wait_ready  # noqa: E402

FEED = Path(__file__).with_name("late_text_feed.js").read_text()
QUERY = "widget=core.sessionchat&zone=home&size=l&fixture=data&theme=carnivore&w=520&h=420"
TOLERANCE = 2
SETTLED_MS = 1800
HAND = "document.querySelector('[data-sc-log]').dispatchEvent(new WheelEvent('wheel', { deltaY: -1, bubbles: true }))"
BIND = (
    "(id) => { window.TerminalController._sessionId = () => id;"
    " window.dispatchEvent(new CustomEvent('cloude:primary-session-bound', { detail: { sessionId: id } })); }"
)


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    try:
        build_if_stale()
    except Exception as exc:
        pytest.skip(f"the widget harness did not build, so the chat's scroll geometry was NOT measured: {exc}")
    httpd, url = serve()
    yield url
    httpd.shutdown()


@pytest.fixture()
def page(base: str) -> Iterator[Any]:
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        except Exception as exc:
            pytest.skip(f"Chromium is unavailable, so the chat's scroll geometry was NOT measured: {exc}")
        tab = browser.new_page(viewport={"width": 900, "height": 700})
        tab.add_init_script(FEED)
        tab.goto(f"{base}{PAGE}?{QUERY}")
        wait_ready(tab)
        assert not tab.evaluate("document.hidden"), "a hidden tab freezes layout and would manufacture a result"
        tab.evaluate("([other, long]) => window.__chatFeed.start(other, long)", ["ses_docssite", "ses_billingapi"])
        yield tab
        browser.close()


def view(page: Any) -> dict:
    return page.evaluate("window.__chatView()")


def settle(page: Any, ms: int = SETTLED_MS) -> None:
    page.wait_for_timeout(ms)


def log_scroll(page: Any, top: float) -> None:
    page.evaluate(f"(top) => {{ {HAND}; document.querySelector('[data-sc-log]').scrollTop = top; }}", top)
    page.wait_for_timeout(120)


def grow_last_message(page: Any, words: int) -> None:
    page.evaluate(
        "(words) => { const last = [...document.querySelectorAll('.sc-text')].pop();"
        " last.insertAdjacentHTML('beforeend', '<p>' + 'late '.repeat(words) + '</p>'); }",
        words,
    )
    page.wait_for_timeout(400)


def test_opens_on_the_newest_line_although_the_text_loads_late(page: Any) -> None:
    early = view(page)
    settle(page)
    done = view(page)
    print(f"OPEN early {early}  settled {done}")
    assert done["height"] > 4 * done["view"], "the late text must make the chat many screens tall, or this proves nothing"
    assert abs(done["gap"]) <= TOLERANCE
    assert done["latest"] is False


def test_late_growth_at_the_end_keeps_the_end(page: Any) -> None:
    settle(page)
    page.evaluate("document.querySelector('[data-session-chat]').parentElement.style.width = '320px'")
    page.wait_for_timeout(400)
    narrow = view(page)
    grow_last_message(page, 60)
    grown = view(page)
    print(f"GROW narrow {narrow}  grown {grown}")
    assert abs(narrow["gap"]) <= TOLERANCE
    assert abs(grown["gap"]) <= TOLERANCE
    assert grown["latest"] is False


def test_older_turns_and_their_text_leave_the_line_being_read_still(page: Any) -> None:
    settle(page)
    before = page.evaluate(f"(() => {{ {HAND}; document.querySelector('[data-sc-log]').scrollTop = 0; return window.__chatLineNow(); }})()")
    page.wait_for_timeout(150)
    added = page.evaluate("window.__chatLine()")
    settle(page)
    after = page.evaluate("window.__chatLine()")
    still = view(page)
    print(f"OLDER before {before}  after the page was added {added}  after the text {after}  scroller {still}")
    assert before is not None and after is not None
    assert after["key"] == before["key"], "the line under his eye must still be the same line"
    assert abs(after["offset"] - before["offset"]) <= TOLERANCE
    assert still["top"] > 0, "the older page must have been added above the reader"


@pytest.mark.parametrize("width", [520, 390])
def test_a_real_wheel_scroll_up_holds_the_line_while_older_turns_and_late_text_land(base: str, width: int) -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        tab = browser.new_page(viewport={"width": 900, "height": 700})
        tab.add_init_script(FEED)
        tab.goto(f"{base}{PAGE}?{QUERY.replace('w=520', f'w={width}')}")
        wait_ready(tab)
        tab.evaluate("([other, long]) => window.__chatFeed.start(other, long)", ["ses_docssite", "ses_billingapi"])
        settle(tab)
        box = tab.locator("[data-sc-log]").bounding_box()
        assert box is not None
        tab.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        for _ in range(60):
            tab.mouse.wheel(0, -2000)
            tab.wait_for_timeout(30)
            if tab.evaluate("document.querySelector('[data-sc-log]').scrollTop") < 40:
                break
        reading = tab.evaluate("window.__chatLineNow()")
        tab.wait_for_timeout(150)
        added = tab.evaluate("window.__chatLine()")
        settle(tab)
        after = tab.evaluate("window.__chatLine()")
        still = view(tab)
        print(f"WHEEL {width}px reading {reading}  page added {added}  text landed {after}  scroller {still}")
        browser.close()
    assert after["key"] == added["key"] and abs(after["offset"] - added["offset"]) <= TOLERANCE, "the text landing above must not move the line he reads"
    assert still["latest"] is True and still["gap"] > 10 * still["view"], "he stays up in the history, with the latest button, and the older pages were added"


def test_scrolled_up_then_late_text_does_not_pull_him_down(page: Any) -> None:
    settle(page)
    log_scroll(page, view(page)["top"] / 2)
    reading = page.evaluate("window.__chatLine()")
    grow_last_message(page, 200)
    now = page.evaluate("window.__chatLine()")
    print(f"READING before {reading}  after growth below {now}  scroller {view(page)}")
    assert now["key"] == reading["key"] and abs(now["offset"] - reading["offset"]) <= TOLERANCE
    assert view(page)["latest"] is True


def test_text_landing_above_the_line_being_read_does_not_move_it(page: Any) -> None:
    settle(page)
    log_scroll(page, view(page)["top"] / 2)
    reading = page.evaluate("window.__chatLine()")
    page.evaluate(
        "(key) => { const line = document.querySelector(`[data-sc-key=\"${key}\"]`); const above = line.previousElementSibling.querySelector('.sc-text') || line.previousElementSibling;"
        " above.insertAdjacentHTML('beforeend', '<p>' + 'earlier '.repeat(120) + '</p>'); }",
        reading["key"],
    )
    page.wait_for_timeout(400)
    now = page.evaluate("window.__chatLine()")
    print(f"ABOVE before {reading}  after growth above {now}")
    assert now["key"] == reading["key"] and abs(now["offset"] - reading["offset"]) <= TOLERANCE


def test_a_switch_of_session_starts_at_the_newest_line_with_following_on(page: Any) -> None:
    settle(page)
    log_scroll(page, 0)
    assert view(page)["latest"] is True
    page.evaluate(BIND, "ses_docssite")
    settle(page, 1200)
    short = view(page)
    page.evaluate(BIND, "ses_billingapi")
    settle(page)
    back = view(page)
    print(f"SWITCH short {short}  back {back}")
    assert short["latest"] is False and abs(short["gap"]) <= TOLERANCE
    assert back["latest"] is False and abs(back["gap"]) <= TOLERANCE


def header_numbers(base: str, name: str | None, width: int = 320) -> dict:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        tab = browser.new_page(viewport={"width": 1200, "height": 700})
        tab.add_init_script(FEED)
        tab.add_init_script("window.__chatFeed.names = " + ("{}" if name is None else f"{{ ses_billingapi: '{name}' }}"))
        tab.goto(f"{base}{PAGE}?widget=core.sessionchat&zone=home&size=l&fixture=data&theme=carnivore&w={width}&h=420")
        wait_ready(tab)
        tab.wait_for_timeout(600)
        found = tab.evaluate(
            """() => {
              const head = document.querySelector('header[data-widget-head]').getBoundingClientRect();
              const name = document.querySelector('[data-sc-name]');
              const level = document.querySelector('header [role=radiogroup], header [data-segmented]');
              const switchRight = [...document.querySelectorAll('header button')].filter((el) => /talk|work/.test(el.textContent || '')).map((el) => el.getBoundingClientRect().right);
              const caption = document.querySelector('header .oc-segmented__caption');
              const box = document.querySelector('[data-sc-input]');
              return { caption: caption !== null, placeholder: box && box.getAttribute('placeholder'), name: name && name.textContent, nameWidth: name && name.getBoundingClientRect().width, headRight: head.right, levelRight: Math.max(...switchRight) };
            }"""
        )
        browser.close()
    return found


def test_the_session_name_sits_in_the_header_and_a_long_one_never_pushes_out_the_level_switch(base: str) -> None:
    roomy = header_numbers(base, "billing-api", 520)
    short = header_numbers(base, "billing-api")
    long = header_numbers(base, "a-session-with-a-very-long-name-that-just-keeps-going-and-going-and-going")
    print(f"NAME 520px {roomy}  320px short {short}  long {long}")
    assert roomy["name"] == "billing-api" and roomy["nameWidth"] > 40, "with room the name is read"
    assert long["name"] is not None and long["levelRight"] <= long["headRight"] + 1
    assert abs(long["levelRight"] - short["levelRight"]) <= 1, "the length of the name must not move the level switch"


def test_the_level_switch_has_no_caption_at_any_width_and_the_box_still_names_the_session(base: str) -> None:
    narrow = header_numbers(base, "billing-api", 320)
    roomy = header_numbers(base, "billing-api", 520)
    print(f"CAPTION 320px {narrow}  520px {roomy}")
    assert narrow["caption"] is False and roomy["caption"] is False
    assert narrow["placeholder"] == "message billing-api" and roomy["placeholder"] == "message billing-api"


def capped_page(pw: Any, base: str) -> Any:
    browser = pw.chromium.launch(args=CHROMIUM_ARGS)
    tab = browser.new_page(viewport={"width": 900, "height": 700})
    tab.add_init_script(FEED)
    tab.add_init_script("Object.assign(window.__chatFeed.cfg, { turns: 3400, first: 2900, older: 300, paras: 1, delay: 5 })")
    tab.goto(f"{base}{PAGE}?{QUERY}")
    wait_ready(tab)
    tab.evaluate("([other, long]) => window.__chatFeed.start(other, long)", ["ses_docssite", "ses_billingapi"])
    tab.wait_for_timeout(2500)
    return tab


def wait_capped_settled(tab: Any, min_ms: int = 600, stable_ms: int = 300, max_ms: int = 60000) -> None:
    tab.wait_for_timeout(min_ms)
    settled = tab.evaluate(
        """([stableMs, maxMs]) => new Promise((resolve) => {
          const log = document.querySelector('[data-sc-log]');
          const t0 = performance.now();
          let last = '';
          let since = t0;
          let frames = 0;
          const look = () => {
            const feed = window.__chatFeed;
            const now = performance.now();
            const sig = `${log.scrollHeight}:${feed.log.length}:${feed.open}`;
            if (sig !== last || feed.open > 0) { last = sig; since = now; frames = 0; } else frames += 1;
            if (frames >= 5 && now - since >= stableMs) resolve(true);
            else if (now - t0 >= maxMs) resolve(false);
            else requestAnimationFrame(() => setTimeout(look, 0));
          };
          look();
        })""",
        [stable_ms, max_ms],
    )
    assert settled, f"the chat never stood still within {max_ms} ms, so nothing was measured"


def test_history_goes_back_to_the_first_message_past_the_memory_bound_and_one_click_returns(base: str) -> None:
    with sync_playwright() as pw:
        tab = capped_page(pw, base)
        first_key = "m:conv-ses_billingapi:main:10:0:s10"
        newest_key = "m:conv-ses_billingapi:main:%d:0:s%d" % (10 + 3399 * 3, 10 + 3399 * 3)
        assert tab.query_selector(f'[data-sc-key="{newest_key}"]') is not None, "the newest line must be on screen first"
        reading = tab.evaluate(f"(() => {{ {HAND}; document.querySelector('[data-sc-log]').scrollTop = 0; return window.__chatLineNow(); }})()")
        wait_capped_settled(tab)
        after = tab.evaluate(
            """(key) => new Promise((resolve) => requestAnimationFrame(() => setTimeout(() => {
              const log = document.querySelector('[data-sc-log]');
              const el = log && log.querySelector(`[data-sc-key="${CSS.escape(key)}"]`);
              resolve(el ? { key, offset: el.getBoundingClientRect().top - log.getBoundingClientRect().top } : null);
            }, 0)))""",
            reading["key"],
        )
        print(f"CAPPED line before {reading}  after {after}  view {view(tab)}")
        assert tab.query_selector(f'[data-sc-key="{newest_key}"]') is None, "the newest end must have been let go"
        assert after is not None and abs(after["offset"] - reading["offset"]) <= TOLERANCE
        assert view(tab)["latest"] is True, "latest must show while the newest end is let go"
        for _ in range(6):
            if tab.query_selector(f'[data-sc-key="{first_key}"]') is not None:
                break
            tab.evaluate(f"{HAND}; document.querySelector('[data-sc-log]').scrollTop = 0")
            wait_capped_settled(tab, min_ms=400, stable_ms=200)
        assert tab.query_selector(f'[data-sc-key="{first_key}"]') is not None, "the first message must be reachable"
        assert tab.query_selector("[data-sc-hint]") is None, "no older control once the first message is reached"
        tab.click("button:has-text('latest') >> nth=0")
        wait_capped_settled(tab)
        back = view(tab)
        print(f"CAPPED back {back}")
        assert tab.query_selector(f'[data-sc-key="{newest_key}"]') is not None
        assert abs(back["gap"]) <= TOLERANCE and back["latest"] is False


def test_his_scroll_back_counts_although_the_page_was_busy_when_it_came(page: Any) -> None:
    settle(page)
    assert view(page)["latest"] is False, "he must be at the newest line first"
    page.evaluate(
        f"() => {{ const log = document.querySelector('[data-sc-log]'); {HAND}; log.scrollTop = log.scrollHeight / 2;"
        " const until = performance.now() + 700; while (performance.now() < until) { /* the page is busy */ } }"
    )
    settle(page)
    now = view(page)
    print(f"BUSY {now}")
    assert now["gap"] > now["view"] and now["latest"] is True


def test_a_wheel_turn_that_moved_nothing_is_no_hand_for_a_clamp_that_comes_later(page: Any) -> None:
    settle(page)
    page.evaluate(f"() => {{ {HAND}; return new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(done, 800)))); }}")
    clamped = page.evaluate(
        "() => { const log = document.querySelector('[data-sc-log]'); const last = [...log.querySelectorAll('.sc-text')].pop();"
        " last.style.display = 'none'; void log.scrollTop; last.style.display = '';"
        " return log.scrollHeight - log.scrollTop - log.clientHeight; }"
    )
    settle(page)
    now = view(page)
    print(f"CLAMP left the view {clamped} px above the end, then {now}")
    assert clamped > 100, "the browser must really have clamped the view, or this proves nothing"
    assert abs(now["gap"]) <= TOLERANCE and now["latest"] is False


SAMPLE_FRAMES = """([key, want, ms]) => new Promise((resolve) => {
  const log = document.querySelector('[data-sc-log]'); const t0 = performance.now(); let worst = 0; let bad = 0; let frames = 0;
  const tick = () => {
    const el = log.querySelector(`[data-sc-key="${CSS.escape(key)}"]`);
    if (el) { const d = Math.abs(el.getBoundingClientRect().top - log.getBoundingClientRect().top - want); worst = Math.max(worst, d); if (d > 5) bad += 1; }
    frames += 1;
    const elapsed = performance.now() - t0;
    if (elapsed < ms || (frames < 4 && elapsed < 60000)) requestAnimationFrame(after); else resolve({ worst, bad, frames });
  };
  const after = () => setTimeout(tick, 0);
  requestAnimationFrame(after);
})"""


def test_each_older_read_with_the_window_full_leaves_the_line_being_read_still_on_every_frame(base: str) -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        tab = browser.new_page(viewport={"width": 900, "height": 700})
        tab.add_init_script(FEED)
        tab.add_init_script("Object.assign(window.__chatFeed.cfg, { turns: 3200, first: 3000, older: 20, paras: 1, delay: 60000 })")
        tab.goto(f"{base}{PAGE}?{QUERY}")
        wait_ready(tab)
        tab.evaluate("([other, long]) => window.__chatFeed.start(other, long)", ["ses_docssite", "ses_billingapi"])
        tab.wait_for_timeout(3000)
        newest = "m:conv-ses_billingapi:main:%d:0:s%d" % (10 + 3199 * 3, 10 + 3199 * 3)
        assert tab.query_selector(f'[data-sc-key="{newest}"]') is not None, "the window must be full of the newest page first"
        for load in range(3):
            reading = tab.evaluate(f"(() => {{ {HAND}; document.querySelector('[data-sc-log]').scrollTop = 0; return window.__chatLineNow(); }})()")
            seen = tab.evaluate(SAMPLE_FRAMES, [reading["key"], reading["offset"], 1200])
            print(f"FULL WINDOW load {load}: line {reading['key'][-12:]} frames {seen}")
            assert seen["frames"] > 3
            assert seen["worst"] <= 5 and seen["bad"] == 0, seen
        browser.close()

