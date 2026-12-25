from __future__ import annotations

import functools
import os
import sys
from pathlib import Path
from typing import Any, Iterator, Optional

import pytest

from src.core.web_bundle import inputs

REPO = Path(__file__).resolve().parents[2]
INDIRECT = (
    "tests/python/automations/test_automations_narrow_layout.py",
    "tests/python/cplugs/reviewboard/public/test_visitor_page_no_scrollbar.py",
    "tests/python/design_system/test_widget_head_renders.py",
    "tests/python/menu_pages/test_menu_page_covers_screen.py",
    "tests/python/menu_pages/test_warez_phone_menu_fits.py",
    "tests/python/perf/test_startup_and_layout_perf.py::test_real_shell_bundles_cleanly_and_passes_node_syntax_check",
    "tests/python/plugins_v3/test_carnivore_frame_css_21a.py::test_served_carnivore_frame_css_defines_root_oc_vars_for_opaque_origins",
    "tests/python/widgets/test_widget_lab_frame.py",
    "tests/test_relay_viewer.py::test_in_a_real_browser_a_wrong_token_shows_the_refused_screen",
    "tests/test_relay_viewer.py::test_in_a_real_browser_the_page_streams_and_never_sends_the_token",
    "tests/test_restart_picker_arm_danger_style.py",
    "tests/test_restart_picker_geometry.py",
    "tests/test_restart_picker_renders.py",
    "tests/test_setup_wizard_renders.py",
    "tests/test_theme_follows_navigation_renders.py",
)
_TEST_LIBRARIES = ("http.server", "playwright")
_served_old: dict[str, str] = {}


@functools.lru_cache(maxsize=1)
def old_bundle_reason() -> Optional[str]:
    if inputs.state(REPO) != inputs.STALE:
        return None
    return f"client/dist is older than its sources, so a pass would prove nothing; build it with: {inputs.HOW_TO_BUILD}"


def node_command(script: Path) -> list[str]:
    watch = ["--require", str(REPO / "tests/helpers/old-bundle-skip.cjs")] if old_bundle_reason() else []
    return ["node", *watch, str(script)]


def mark_indirect(rel: str, item: Any) -> None:
    indirect = rel in INDIRECT or f"{rel}::{item.originalname}" in INDIRECT \
        or (rel.startswith("tests/rig/") and "playwright" in item.path.read_text(encoding="utf-8"))
    if indirect and (reason := old_bundle_reason()):
        item.add_marker(pytest.mark.skip(reason=reason))


def _reader() -> str:
    frame, nearest, library, under_pytest = sys._getframe(2), "", False, False
    while frame is not None:
        module, name = str(frame.f_globals.get("__name__", "")), os.path.realpath(frame.f_code.co_filename)
        if not nearest and name.startswith(f"{REPO}{os.sep}") and f"{os.sep}venv{os.sep}" not in name:
            nearest = "test" if name.startswith(f"{REPO}{os.sep}tests{os.sep}") else "app"
        library = library or module.startswith(_TEST_LIBRARIES)
        under_pytest = under_pytest or module.startswith("_pytest.")
        frame = frame.f_back
    if nearest == "app" or not (nearest or library):
        return "app"
    return "test" if under_pytest else "helper"


def _on_open(event: str, args: tuple) -> None:
    if event != "open" or not isinstance(args[0], (str, os.PathLike)):
        return
    path = os.fspath(args[0])
    if not isinstance(path, str) or "dist" not in path or not os.path.realpath(path).startswith(f"{REPO}{os.sep}client{os.sep}dist{os.sep}"):
        return
    reader = _reader()
    if reader == "app" or not (reason := old_bundle_reason()):
        return
    if reader == "test":
        raise pytest.skip.Exception(reason, allow_module_level=True)
    if running := os.environ.get("PYTEST_CURRENT_TEST", "").partition("::")[0]:
        _served_old[running] = reason


def pytest_runtest_setup(item: Any) -> None:
    if reason := _served_old.get(item.nodeid.partition("::")[0]):
        pytest.skip(reason)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: Any) -> Iterator[None]:
    report = (yield).get_result()
    reason = _served_old.get(item.nodeid.partition("::")[0])
    if reason and (report.failed or (report.passed and report.when == "call")):
        report.outcome, report.longrepr = "skipped", (str(item.path), item.location[1], f"Skipped: {reason}")


def install() -> None:
    sys.addaudithook(_on_open)
