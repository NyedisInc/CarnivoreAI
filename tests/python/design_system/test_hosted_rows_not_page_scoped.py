from __future__ import annotations

from pathlib import Path

from tests.python.design_system._hosted_scope import (
    MANAGER_FRAME,
    HostedPage,
    Reader,
    hosted_page,
    reaches_through_root,
    root_only_vars,
    sheet_rules,
)
from tests.python.design_system._sources import split_selectors
from tests.python.design_system.test_no_nested_page_body import _component_graph

REPO = Path(__file__).resolve().parents[3]
KNOWN_ROOT_REACHES: list[str] = []
KNOWN_ROOT_VARS: list[str] = []


def hosted_pages(root: Path = REPO) -> list[HostedPage]:
    pages, insets, importers, _read, _navs = _component_graph(root)
    reader = Reader(root)
    found: list[HostedPage] = []
    for rel in sorted(pages | ({MANAGER_FRAME} if (root / MANAGER_FRAME).is_file() else set())):
        seen: set[str] = set()
        todo = [rel]
        while todo:
            node = todo.pop()
            if node in seen:
                continue
            seen.add(node)
            todo.extend(parent for parent, _name in importers.get(node, []))
        if seen & insets and (page := hosted_page(reader, rel)) is not None:
            found.append(page)
    return found


def root_reaches(root: Path = REPO) -> tuple[list[str], list[str], int]:
    pages = hosted_pages(root)
    sheets = sheet_rules(root)
    every_rule = [rule for found in sheets.values() for rule in found]
    reaches = {
        f"{sheet}::{selector}"
        for page in pages
        for sheet, found in sheets.items()
        for head, _body in found
        for selector in split_selectors(head)
        if reaches_through_root(selector, page)
    }
    props = {f"{page.rel}::{name}" for page in pages for name in root_only_vars(every_rule, page)}
    return sorted(reaches), sorted(props), sum(len(page.hooks) for page in pages)


def test_scan_sees_hosted_pages() -> None:
    pages = hosted_pages()
    rels = {page.rel for page in pages}
    assert {"web/src/lib/widgets-page/WidgetsScreen.svelte", MANAGER_FRAME} <= rels, f"hosted pages read: {sorted(rels)}"
    widgets = next(page for page in pages if page.rel.endswith("WidgetsScreen.svelte"))
    assert {".pn-detail", ".oc-toolbar", "[data-pl"} <= widgets.hooks, "the widgets page's handed hooks were not read"


def test_no_rule_reaches_handed_markup_through_a_page_root() -> None:
    reaches, _props, hooks = root_reaches()
    assert hooks > 50, f"read only {hooks} handed hooks; the reader is broken"
    grown = sorted(set(reaches) - set(KNOWN_ROOT_REACHES))
    assert not grown, (
        "a rule styles markup a hosted page hands up to its host, but only through the page's root class, so it never matches when "
        "the page is hosted: hang it off the component's own root or move it up to a shared variant:\n  " + "\n  ".join(grown)
    )
    gone = sorted(set(KNOWN_ROOT_REACHES) - set(reaches))
    assert not gone, "a root reach was fixed: delete its row from KNOWN_ROOT_REACHES:\n  " + "\n  ".join(gone)


def test_no_handed_rule_reads_a_root_only_property() -> None:
    _reaches, props, _hooks = root_reaches()
    grown = sorted(set(props) - set(KNOWN_ROOT_VARS))
    assert not grown, (
        "a rule on handed-up markup reads a custom property that only a hosted page's root defines, so it is unset when hosted: "
        "move the value into the token layer (web/src/opscenter/tokens.css):\n  " + "\n  ".join(grown)
    )
    gone = sorted(set(KNOWN_ROOT_VARS) - set(props))
    assert not gone, "a root-only property was fixed: delete its row from KNOWN_ROOT_VARS:\n  " + "\n  ".join(gone)


def _plant(tmp_path: Path) -> None:
    lib = tmp_path / "web" / "src" / "lib" / "x"
    lib.mkdir(parents=True)
    (lib / "Pane.svelte").write_text('<section class="xp-pane" data-tone="a"><span class="xp-mark">m</span></section>')
    (lib / "Inner.svelte").write_text(
        '<script>import Page from "./P.svelte"; import Pane from "./Pane.svelte";</script>\n'
        '{#snippet pane()}<Pane />{/snippet}\n{#snippet box()}<span class="xp-find">f</span>{/snippet}\n'
        '<Page class="xp-screen" title="a > b" frame="nav" find={box} detail={open ? pane : undefined}>'
        '<div class="xp-card">c</div></Page>'
    )
    (lib / "Wrap.svelte").write_text(
        '<script>import Inner from "./Inner.svelte"; import { provideInset } from "./i"; provideInset();</script>\n<Inner />'
    )
    (lib / "Host.svelte").write_text('<script>import Wrap from "./Wrap.svelte";</script>\n<Page title="h" frame="nav"><Wrap /></Page>')
    (lib / "x.css").write_text(
        ".xp-screen { --xp-hue: red; }\n.xp-screen .xp-card { color: var(--xp-hue); }\n"
        "@layer pages { .xp-screen .xp-pane, .xp-screen [data-tone='a'] { a: b } }\n"
        ".xp-mark { color: var(--xp-hue); }\n.xp-pane .xp-mark { a: b }\n.xp-screen .xp-rail .xp-mark { a: b }\n"
    )
    (lib / "Ok.svelte").write_text('<div class="xp-find"></div><style>:global(.xp-screen) .xp-find { a: b }</style>')


def test_negative_control_planted_root_reaches_go_red(tmp_path: Path) -> None:
    _plant(tmp_path)
    reaches, props, _hooks = root_reaches(tmp_path)
    assert reaches == [
        "web/src/lib/x/Ok.svelte:::global(.xp-screen) .xp-find",
        "web/src/lib/x/x.css::.xp-screen .xp-pane",
        "web/src/lib/x/x.css::.xp-screen [data-tone='a']",
    ]
    assert props == ["web/src/lib/x/Inner.svelte::--xp-hue"]


def _plant_manager_tab(tmp_path: Path) -> None:
    frame = tmp_path / "web" / "src" / "lib" / "manager-frame"
    frame.mkdir(parents=True)
    (frame / "ManagerFrame.svelte").write_text(
        '<script>import Page from "./P.svelte";</script>\n{#snippet tb()}<span class="mgr-own">o</span>{/snippet}\n'
        '<Page class="pledger mgr {className}" title="t" toolbar={tb}><div class="mgr-body">b</div></Page>'
    )
    lib = tmp_path / "web" / "src" / "lib" / "y"
    lib.mkdir(parents=True)
    (lib / "Tab.svelte").write_text(
        '<script>import ManagerFrame from "../manager-frame/ManagerFrame.svelte";</script>\n'
        '{#snippet toolbar()}<span class="lsk-mark">m</span>{/snippet}\n<ManagerFrame title="skills" {toolbar} />'
    )
    (lib / "Wrap.svelte").write_text(
        '<script>import Tab from "./Tab.svelte"; import { provideInset } from "./i"; provideInset();</script>\n<Tab />'
    )
    (lib / "Host.svelte").write_text('<script>import Wrap from "./Wrap.svelte";</script>\n<Page title="h" frame="nav"><Wrap /></Page>')
    (lib / "y.css").write_text(".pledger .lsk-mark { a: b }\n.mgr .lsk-mark { a: b }\n.lsk-mark { a: b }\n.other.pledger .lsk-mark { a: b }\n.mgr div .lsk-mark, .pledger > * .lsk-mark { a: b }\n")


def test_negative_control_class_less_manager_page_inherits_frame_roots(tmp_path: Path) -> None:
    _plant_manager_tab(tmp_path)
    reaches, _props, _hooks = root_reaches(tmp_path)
    assert "web/src/lib/y/y.css::.pledger .lsk-mark" in reaches, f"a class-less ManagerFrame page lost the frame's roots: {reaches}"
    assert "web/src/lib/y/y.css::.mgr .lsk-mark" in reaches, reaches
    assert "web/src/lib/y/y.css::.lsk-mark" not in reaches, reaches
    assert "web/src/lib/y/y.css::.other.pledger .lsk-mark" not in reaches, "another page's root compound is not this page's root"
    assert "web/src/lib/y/y.css::.mgr div .lsk-mark" in reaches, "a tag-only compound between the root and the hook hid the reach"
    assert "web/src/lib/y/y.css::.pledger > * .lsk-mark" in reaches, "a universal compound between the root and the hook hid the reach"
