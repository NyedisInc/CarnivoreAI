
from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Callable, TypeVar

from perf_client import PerfClient, wait_until
from perf_env import PerfServer

T = TypeVar("T")

TOAST_COUNT_JS = "() => document.querySelectorAll('#toast-container .toast').length"
TOAST_VISIBLE_JS = "() => { const b = window.__visibleBox && window.__visibleBox('#toast-container .toast'); return !!(b && b.visible); }"
TOAST_DISMISS_JS = "() => document.querySelectorAll('#toast-container .toast__dismiss').forEach(b => b.click())"

SIDEBAR_SCOPE = "#session-sidebar-panel"
SIDEBAR_OPEN_SELECTOR = "#session-sidebar-panel.session-sidebar-panel--open"
COLD_LOGIN_ATTEMPTS = 3
SETTINGS_SELECTOR = ".settings-page input"
SETTINGS_BUTTON = '.sbr-rail__btn[aria-label="settings"]'
PANEL_SETTLE_MS = 150
ROW_WAIT_MS = 15000
_FETCHED_JS = """() => {
  const all = [...performance.getEntriesByType('navigation'), ...performance.getEntriesByType('resource')];
  const files = all.filter((e) => !new URL(e.name).pathname.startsWith('/api/'));
  const sum = (k) => files.reduce((n, e) => n + e[k], 0);
  return { files: files.length, file_wire_bytes: sum('transferSize'), file_bytes: sum('decodedBodySize'),
           api_calls: all.length - files.length };
}"""
FIRST_LOAD_QUIET_S, FIRST_LOAD_CAP_S = 1.5, 15.0
_ROW_IN_DOM_JS = "(sid) => !!document.querySelector('[data-session-id=\"' + sid + '\"]')"


@dataclass
class BaselineRun:

    result: dict
    quick: bool
    run_tag: str
    server: PerfServer
    client: PerfClient
    pb: ModuleType
    context: Any
    page: Any
    entry_session: dict = field(default_factory=dict)
    launch_session: dict = field(default_factory=dict)


def quick_reps(quick: bool, normal: int, quick_n: int) -> int:
    return quick_n if quick else normal


def safe_step(label: str, fn: Callable[[], T], default: T) -> T:
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        print(f"measurement step {label!r} failed, continuing: {exc}", file=sys.stderr)
        return default


def _samples(run: BaselineRun, label: str, once: Callable[[], float]) -> list:
    samples = [safe_step(label, once, None) for _ in range(quick_reps(run.quick, 6, 2))]
    run.result.setdefault("missed", {})[label] = samples.count(None)
    return [ms for ms in samples if ms is not None]


def _row_in_dom(page: Any, session_id: str) -> None:
    page.wait_for_function(_ROW_IN_DOM_JS, arg=session_id, timeout=ROW_WAIT_MS)


def _first_load(page: Any) -> dict:
    cap = time.monotonic() + FIRST_LOAD_CAP_S
    seen, quiet_since = page.evaluate(_FETCHED_JS), time.monotonic()
    while time.monotonic() < cap and time.monotonic() - quiet_since < FIRST_LOAD_QUIET_S:
        time.sleep(0.1)
        now = page.evaluate(_FETCHED_JS)
        if now["files"] != seen["files"]:
            quiet_since = time.monotonic()
        seen = now
    return seen


def phase_startup_cold(run: BaselineRun) -> None:
    last_login_error = None
    for attempt in range(COLD_LOGIN_ATTEMPTS):
        run.client.wait_for_unused_code()
        try:
            run.result["startup_cold_ms"] = run.pb.login_via_ui(
                run.page, run.server.base_url, run.server.totp_secret
            )
            last_login_error = None
            break
        except Exception as exc:  # noqa: BLE001
            last_login_error = exc
            print(f"cold login attempt {attempt + 1} failed: {exc}", file=sys.stderr)
    if last_login_error is not None:
        raise last_login_error
    run.result["first_load"] = {**_first_load(run.page), "login_attempts": attempt + 1}


def phase_entry_session(run: BaselineRun) -> None:
    run.entry_session = run.client.create_session(run.server.work_dir, f"perf-entry-{run.run_tag}")
    wait_until(lambda: run.client.row_for(run.entry_session["id"]) is not None, timeout=15.0)
    _row_in_dom(run.page, run.entry_session["id"])


def phase_launch_cold(run: BaselineRun) -> None:
    run.launch_session, run.result["launch_cold_ms"] = run.pb.open_fresh_session_terminal(
        run.page, run.server.base_url, run.client.token, run.server.work_dir, f"perf-launch-cold-{run.run_tag}"
    )


def phase_typing(run: BaselineRun) -> None:
    run.result["typing_cold"] = run.pb.measure_typing_echo(run.page, count=quick_reps(run.quick, 5, 3))
    run.result["typing_warm"] = run.pb.measure_typing_echo(run.page, count=quick_reps(run.quick, 20, 4))


def phase_entry_cold(run: BaselineRun) -> None:
    def enter() -> float:
        entry_page = run.context.new_page()
        try:
            run.pb.inject_authenticated_session(entry_page, run.server.base_url, run.client.token)
            _row_in_dom(entry_page, run.entry_session["id"])
            return run.pb.open_session_row(entry_page, run.entry_session["id"])
        finally:
            entry_page.close()

    run.result["entry_cold_ms"] = _samples(run, "entry_cold", enter)


def _open_row_via_sidebar(run: BaselineRun, session_id: str, wait_for_paint: bool) -> Any:
    run.pb.ensure_sidebar_open(run.page)
    return run.pb.open_session_row(run.page, session_id, scope=SIDEBAR_SCOPE, wait_for_paint=wait_for_paint)


def phase_switch(run: BaselineRun) -> None:
    entry_id, launch_id = run.entry_session["id"], run.launch_session["id"]
    run.pb.ensure_sidebar_open(run.page)
    run.result["session_entry_switch_target_ms"] = safe_step(
        "session_entry_switch_target",
        lambda: run.pb.open_session_row(run.page, entry_id, scope=SIDEBAR_SCOPE, wait_for_paint=False),
        None,
    )
    run.result["session_switch_cold_ms"] = safe_step(
        "session_switch_cold",
        lambda: run.pb.open_session_row(run.page, launch_id, scope=SIDEBAR_SCOPE, wait_for_paint=True),
        None,
    )
    def there_and_back() -> float:
        _open_row_via_sidebar(run, entry_id, False)
        return _open_row_via_sidebar(run, launch_id, True)

    run.result["session_switch_warm_ms"] = _samples(run, "session_switch_warm", there_and_back)


def phase_launch_warm(run: BaselineRun) -> None:
    launched = safe_step(
        "launch_warm",
        lambda: run.pb.open_fresh_session_terminal(
            run.page, run.server.base_url, run.client.token, run.server.work_dir, f"perf-launch-warm-{run.run_tag}"
        ),
        (None, None),
    )
    run.result["launch_warm_ms"] = launched[1]


def phase_menu(run: BaselineRun) -> None:
    def reopen() -> float:
        run.pb.ensure_sidebar_open(run.page)
        run.page.click("#session-sidebar-collapse")
        run.page.wait_for_selector(SIDEBAR_OPEN_SELECTOR, state="detached", timeout=5000)
        run.page.wait_for_timeout(PANEL_SETTLE_MS)
        return run.pb.measure_visible_box(run.page, SIDEBAR_OPEN_SELECTOR, lambda: run.pb.open_sidebar_control(run.page))

    run.result["menu_open_cold_ms"] = safe_step("menu_open_cold", reopen, None)
    run.result["menu_open_warm_ms"] = _samples(run, "menu_open_warm", reopen)


def phase_settings(run: BaselineRun) -> None:
    def open_once() -> float:
        run.pb.ensure_sidebar_open(run.page)
        ms = run.pb.measure_visible_box(run.page, SETTINGS_SELECTOR, lambda: run.page.click(SETTINGS_BUTTON))
        run.page.keyboard.press("Escape")
        run.page.wait_for_selector(SETTINGS_SELECTOR, state="hidden", timeout=5000)
        run.page.wait_for_timeout(PANEL_SETTLE_MS)
        return ms

    run.result["settings_open_cold_ms"] = safe_step("settings_open_cold", open_once, None)
    run.result["settings_open_warm_ms"] = _samples(run, "settings_open_warm", open_once)


def _wait_no_toast(page: Any, seconds: float) -> bool:
    deadline = time.perf_counter() + seconds
    while page.evaluate(TOAST_COUNT_JS) != 0 and time.perf_counter() < deadline:
        time.sleep(0.05)
    return page.evaluate(TOAST_COUNT_JS) == 0


def _one_toast_sample(run: BaselineRun, index: int) -> float | None:
    t0 = time.perf_counter()
    run.client.create_toast(run.entry_session["id"], "Notification", "perf check", f"toast-{index}")
    deadline = time.perf_counter() + 3.0
    while time.perf_counter() < deadline:
        if run.page.evaluate(TOAST_VISIBLE_JS):
            return (time.perf_counter() - t0) * 1000.0
        time.sleep(0.005)
    return None


def _run_notification_reps(run: BaselineRun) -> list:
    _open_row_via_sidebar(run, run.launch_session["id"], True)
    samples: list = []
    for i in range(quick_reps(run.quick, 8, 3)):
        if not _wait_no_toast(run.page, 2.0):
            continue
        sample = _one_toast_sample(run, i)
        if sample is not None:
            samples.append(sample)
        run.page.evaluate(TOAST_DISMISS_JS)
        time.sleep(0.1)
    return samples


def phase_notifications(run: BaselineRun) -> None:
    run.result["notification_toast"] = safe_step("notification_toast", lambda: _run_notification_reps(run), [])


def phase_scroll_proxy(run: BaselineRun) -> None:
    def scroll() -> list:
        list_page = run.context.new_page()
        try:
            run.pb.inject_authenticated_session(list_page, run.server.base_url, run.client.token)
            list_page.wait_for_timeout(300)
            return run.pb.measure_scroll_frame_times(list_page, "#launchpad-screen .oc-content")
        finally:
            list_page.close()

    run.result["scroll_frame_gaps_ms"] = safe_step("scroll_frame_gaps", scroll, [])


def phase_startup_warm(run: BaselineRun) -> None:
    def open_home() -> float:
        t0 = time.perf_counter()
        run.page.goto(run.server.base_url, wait_until="domcontentloaded")
        run.page.wait_for_function(
            "() => { const b = window.__visibleBox && window.__visibleBox('#launchpad-screen.active'); return !!(b && b.visible); }",
            timeout=15000,
        )
        return (time.perf_counter() - t0) * 1000.0

    run.result["startup_warm_ms"] = _samples(run, "startup_warm", open_home)


PHASES: tuple[Callable[[BaselineRun], None], ...] = (
    phase_startup_cold,
    phase_entry_session,
    phase_launch_cold,
    phase_typing,
    phase_entry_cold,
    phase_switch,
    phase_launch_warm,
    phase_menu,
    phase_settings,
    phase_notifications,
    phase_scroll_proxy,
    phase_startup_warm,
)


def run_browser_phases(run: BaselineRun) -> None:
    for phase in PHASES:
        phase(run)
