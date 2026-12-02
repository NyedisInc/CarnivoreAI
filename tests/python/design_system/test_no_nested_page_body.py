from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
WEB_SRC = REPO / "web" / "src"
FRAME = "web/src/opscenter/ui/Page.svelte"
_BODY = re.compile(r"(?<![\w-])oc-page__body(?![\w-])")
_ROWS = re.compile(r"(?<![\w-])oc-page__(?:tabs|bar)(?![\w-])")
_STYLE = re.compile(r"<style[^>]*>.*?</style>", re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)

KNOWN_NESTED_BODIES: list[str] = []


KNOWN_OWN_ROWS: list[str] = []
SPECIMENS = "web/src/style-guide/"


def nested_body_files(root: Path = REPO, pattern: re.Pattern[str] = _BODY) -> tuple[list[str], int]:
    found: list[str] = []
    read = 0
    for path in sorted((root / "web" / "src").rglob("*.svelte")):
        read += 1
        rel = path.relative_to(root).as_posix()
        if rel == FRAME:
            continue
        markup = _COMMENT.sub("", _STYLE.sub("", path.read_text()))
        if pattern.search(markup):
            found.append(rel)
    return found, read


def test_scan_sees_the_tree() -> None:
    _found, read = nested_body_files()
    assert read > 300, f"read only {read} Svelte files; the walk is broken"


def test_no_page_grew_a_nested_body() -> None:
    found, _ = nested_body_files()
    grown = sorted(set(found) - set(KNOWN_NESTED_BODIES))
    assert not grown, "a page draws its own oc-page__body inside the frame's; use a plain layout class:\n  " + "\n  ".join(grown)


def test_known_list_is_not_stale() -> None:
    found, _ = nested_body_files()
    gone = sorted(set(KNOWN_NESTED_BODIES) - set(found))
    assert not gone, "a nested body was removed: delete its row from KNOWN_NESTED_BODIES:\n  " + "\n  ".join(gone)
    assert len(set(KNOWN_NESTED_BODIES)) == len(KNOWN_NESTED_BODIES)


def test_negative_control_a_planted_nested_body_goes_red(tmp_path: Path) -> None:
    page = tmp_path / "web" / "src" / "lib" / "x" / "X.svelte"
    page.parent.mkdir(parents=True)
    page.write_text('<Page frame="column"><div class="oc-page__body x-body">a</div></Page>\n<style>.oc-page__body { a: b }</style>')
    ok = tmp_path / "web" / "src" / "lib" / "x" / "Ok.svelte"
    ok.write_text('<div class="oc-page__body--reading y"></div><!-- oc-page__body --><style>.oc-page__body { a: b }</style>')
    found, read = nested_body_files(tmp_path)
    assert (found, read) == (["web/src/lib/x/X.svelte"], 2)


def test_no_page_draws_its_own_tab_or_tool_row() -> None:
    found = [rel for rel in nested_body_files(pattern=_ROWS)[0] if not rel.startswith(SPECIMENS)]
    grown = sorted(set(found) - set(KNOWN_OWN_ROWS))
    assert not grown, "a page draws the frame's tab or tool row itself; hand it to Page's tabs or bar snippet:\n  " + "\n  ".join(grown)
    gone = sorted(set(KNOWN_OWN_ROWS) - set(found))
    assert not gone, "a page stopped drawing its own row: delete it from KNOWN_OWN_ROWS:\n  " + "\n  ".join(gone)


def test_negative_control_a_planted_tool_row_goes_red(tmp_path: Path) -> None:
    page = tmp_path / "web" / "src" / "lib" / "x" / "X.svelte"
    page.parent.mkdir(parents=True)
    page.write_text('<div class="oc-page__bar x-bar"><input /></div>\n<style>.oc-page__tabs { a: b }</style>')
    ok = tmp_path / "web" / "src" / "lib" / "x" / "Ok.svelte"
    ok.write_text('<div class="oc-page__bar--picker y"></div><!-- oc-page__tabs -->')
    found, read = nested_body_files(tmp_path, _ROWS)
    assert (found, read) == (["web/src/lib/x/X.svelte"], 2)



FRAME_FILES = (FRAME, "web/src/lib/manager-frame/ManagerFrame.svelte")
_PAGE_TAG = re.compile(r"<(?:Page|ManagerFrame)(?=[\s/>])")
_SCRIPT = re.compile(r"<script[^>]*>.*?</script>", re.S)
_IMPORT = re.compile(r"""import\s+([A-Z]\w*)\s*(?:,\s*\{[^}]*\}\s*)?\s+from\s+['"](\.{1,2}/[^'"]+\.svelte)['"]""")
_PROVIDE_INSET = re.compile(r"\bprovideInset\(\)")
_INSET_HOST = re.compile(r"\binsetHost\(\)")
_JS_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
_NAV_FRAME = re.compile(r"""\bframe=(?:["']nav["']|\{)""")

KNOWN_UNHOSTED_NESTS: list[str] = []
KNOWN_UNHOSTED_NAV_NESTS: list[str] = []
ALTERNATIVES: dict[str, str] = {
    "web/src/lib/skills-page/SkillsScreen.svelte::SkillPage": "an opened skill is drawn in place of the skills manager frame, not inside it",
}


def _page_tags(markup: str) -> list[str]:
    tags: list[str] = []
    for match in re.finditer(r"<Page(?=[\s/>])", markup):
        depth = 0
        quote = ""
        for end in range(match.end(), len(markup)):
            char = markup[end]
            if quote:
                quote = "" if char == quote else quote
            elif char in "\"'`":
                quote = char
            else:
                depth += (char == "{") - (char == "}")
                if char == ">" and depth == 0:
                    tags.append(markup[match.start() : end + 1])
                    break
    return tags


def _component_graph(root: Path) -> tuple[set[str], set[str], dict[str, list[tuple[str, str]]], int, set[str]]:
    pages: set[str] = set()
    insets: set[str] = set()
    navs: set[str] = set()
    importers: dict[str, list[tuple[str, str]]] = {}
    read = 0
    for path in sorted((root / "web" / "src").rglob("*.svelte")):
        read += 1
        rel = path.relative_to(root).as_posix()
        text = path.read_text()
        markup = _COMMENT.sub("", _STYLE.sub("", _SCRIPT.sub("", text)))
        code = _JS_COMMENT.sub("", _COMMENT.sub("", text))
        if rel not in FRAME_FILES and _PAGE_TAG.search(markup):
            pages.add(rel)
            if any(_NAV_FRAME.search(tag) for tag in _page_tags(markup)) and not _INSET_HOST.search(code):
                navs.add(rel)
        if _PROVIDE_INSET.search(code):
            insets.add(rel)
        for name, spec in _IMPORT.findall(text):
            child = (path.parent / spec).resolve()
            if child.is_relative_to(root.resolve()):
                importers.setdefault(child.relative_to(root.resolve()).as_posix(), []).append((rel, name))
    return pages, insets, importers, read, navs


def _reaches_page(start: str, pages: set[str], insets: set[str], importers: dict[str, list[tuple[str, str]]]) -> bool:
    seen: set[str] = set()
    todo = [start]
    while todo:
        rel = todo.pop()
        if rel in seen or rel in insets:
            continue
        seen.add(rel)
        if rel in pages:
            return True
        todo.extend(parent for parent, _name in importers.get(rel, []))
    return False


def unhosted_nests(root: Path = REPO) -> tuple[list[str], int]:
    pages, insets, importers, read, _navs = _component_graph(root)
    found = {
        f"{site}::{name}"
        for page in pages - insets
        for site, name in importers.get(page, [])
        if _reaches_page(site, pages, insets, importers)
    }
    return sorted(found - set(ALTERNATIVES)), read


def test_unhosted_scan_sees_the_tree() -> None:
    _found, read = unhosted_nests()
    assert read > 300, f"read only {read} Svelte files; the walk is broken"
    pages, insets, importers, _read, navs = _component_graph(REPO)
    assert len(pages) >= 20, f"read only {len(pages)} page components; _PAGE_TAG stopped matching"
    assert len(insets) >= 3, f"read only {len(insets)} provideInset() files; the inset scan stopped matching"
    assert len(importers) >= 300, f"read only {len(importers)} imported components; _IMPORT stopped matching"
    assert "web/src/lib/widgets-page/WidgetsScreen.svelte" in pages, "the widgets page is not read as a page"
    assert "web/src/lib/catalog/CatalogScreen.svelte" in navs, "warez is not read as a nav frame; _NAV_FRAME stopped matching"


def test_no_page_nests_unhosted() -> None:
    found, _ = unhosted_nests()
    grown = sorted(set(found) - set(KNOWN_UNHOSTED_NESTS))
    assert not grown, (
        "a page is mounted inside another page with no provideInset() between, so it draws a second frame and body; wrap its "
        "mount in a component that calls provideInset() (web/src/opscenter/ui/page-inset.ts):\n  " + "\n  ".join(grown)
    )
    gone = sorted(set(KNOWN_UNHOSTED_NESTS) - set(found))
    assert not gone, "an unhosted nest was fixed: delete its row from KNOWN_UNHOSTED_NESTS:\n  " + "\n  ".join(gone)


def test_alternatives_still_exist() -> None:
    pages, _insets, importers, _read, _navs = _component_graph(REPO)
    sites = {f"{site}::{name}" for page in pages for site, name in importers.get(page, [])}
    stale = sorted(set(ALTERNATIVES) - sites)
    assert not stale, "an ALTERNATIVES row no longer mounts a page: delete it:\n  " + "\n  ".join(stale)


def test_negative_control_a_planted_unhosted_nest_goes_red(tmp_path: Path) -> None:
    lib = tmp_path / "web" / "src" / "lib" / "x"
    lib.mkdir(parents=True)
    (lib / "Inner.svelte").write_text('<script>import Page from "./P.svelte";</script>\n<Page\n  frame="column" title="in">a</Page>')
    (lib / "Bare.svelte").write_text('<script>import Inner from "./Inner.svelte";</script>\n<div><Inner /></div>')
    (lib / "Wrapped.svelte").write_text(
        '<script>import Inner from "./Inner.svelte"; import { provideInset } from "./i"; provideInset();</script>\n<Inner />'
    )
    (lib / "Host.svelte").write_text(
        '<script>import Bare from "./Bare.svelte"; import Wrapped from "./Wrapped.svelte";</script>\n'
        '<ManagerFrame title="h"><Bare /><Wrapped /></ManagerFrame>\n<!-- <Page> --><style>.x { a: b }</style>'
    )
    (lib / "Loose.svelte").write_text('<script>import Inner from "./Inner.svelte"; const s = "<Page>";</script>\n<Inner />')
    (lib / "Named.svelte").write_text(
        '<!-- calls provideInset() -->\n<script>import Inner from "./Inner.svelte"; // provideInset()\n</script>\n<Page title="n"><Inner /></Page>'
    )
    found, read = unhosted_nests(tmp_path)
    assert (found, read) == (["web/src/lib/x/Bare.svelte::Inner", "web/src/lib/x/Named.svelte::Inner"], 6)


def unhosted_nav_nests(root: Path = REPO) -> list[str]:
    pages, _insets, importers, _read, navs = _component_graph(root)
    found = {f"{site}::{name}" for page in navs for site, name in importers.get(page, []) if _reaches_page(site, pages, set(), importers)}
    return sorted(found - set(ALTERNATIVES))


def test_no_nav_page_nests() -> None:
    found = unhosted_nav_nests()
    grown = sorted(set(found) - set(KNOWN_UNHOSTED_NAV_NESTS))
    assert not grown, (
        "a nav page (``<Page frame=\"nav\">``) is mounted inside another page but never reads insetHost(); the host owns the side "
        "region, so its side is dropped when hosted: fold the side into its rows under insetHost():\n  " + "\n  ".join(grown)
    )
    gone = sorted(set(KNOWN_UNHOSTED_NAV_NESTS) - set(found))
    assert not gone, "a nav nest was fixed: delete its row from KNOWN_UNHOSTED_NAV_NESTS:\n  " + "\n  ".join(gone)


def test_negative_control_a_planted_nav_nest_goes_red(tmp_path: Path) -> None:
    lib = tmp_path / "web" / "src" / "lib" / "x"
    lib.mkdir(parents=True)
    (lib / "Nav.svelte").write_text(
        '<script>import Page from "./P.svelte";</script>\n<Page title="n" onClose={() => go()}\n  frame="nav" side={s}>a</Page>'
    )
    (lib / "Col.svelte").write_text('<script>import Page from "./P.svelte";</script>\n<Page frame="column" title="c">a</Page>')
    (lib / "Wrap.svelte").write_text(
        '<script>import Nav from "./Nav.svelte"; import Col from "./Col.svelte"; import { provideInset } from "./i"; provideInset();</script>\n'
        "<Nav /><Col />"
    )
    (lib / "Host.svelte").write_text('<script>import Wrap from "./Wrap.svelte";</script>\n<ManagerFrame title="h"><Wrap /></ManagerFrame>')
    (lib / "Alone.svelte").write_text('<script>import Nav from "./Nav.svelte";</script>\n<div><Nav /></div>')
    (lib / "Folds.svelte").write_text(
        '<script>import Page from "./P.svelte"; import { insetHost } from "./i"; const hosted = !!insetHost();</script>\n'
        '<Page title="f" frame="nav" side={hosted ? undefined : s}>a</Page>'
    )
    (lib / "Named.svelte").write_text(
        '<script>import Page from "./P.svelte"; // insetHost()\n</script>\n<!-- insetHost() -->\n<Page title="m" frame="nav">a</Page>'
    )
    (lib / "Wrap2.svelte").write_text(
        '<script>import Folds from "./Folds.svelte"; import Named from "./Named.svelte"; import { provideInset } from "./i"; '
        "provideInset();</script>\n<Folds /><Named />"
    )
    (lib / "Host2.svelte").write_text('<script>import Wrap2 from "./Wrap2.svelte";</script>\n<ManagerFrame title="h"><Wrap2 /></ManagerFrame>')
    (lib / "Quoted.svelte").write_text('<script>import Page from "./P.svelte";</script>\n<Page title="a > b" frame="nav">a</Page>')
    (lib / "Dynamic.svelte").write_text("<script>import Page from \"./P.svelte\";</script>\n<Page title=\"d\" frame={'nav'}>a</Page>")
    (lib / "Wrap3.svelte").write_text(
        '<script>import Quoted, { type Q } from "./Quoted.svelte"; import Dynamic from "./Dynamic.svelte"; import { provideInset } '
        'from "./i"; provideInset();</script>\n<Quoted /><Dynamic />'
    )
    (lib / "Host3.svelte").write_text('<script>import Wrap3 from "./Wrap3.svelte";</script>\n<ManagerFrame title="h"><Wrap3 /></ManagerFrame>')
    assert unhosted_nav_nests(tmp_path) == [
        "web/src/lib/x/Wrap.svelte::Nav",
        "web/src/lib/x/Wrap2.svelte::Named",
        "web/src/lib/x/Wrap3.svelte::Dynamic",
        "web/src/lib/x/Wrap3.svelte::Quoted",
    ]
    assert unhosted_nests(tmp_path)[0] == []
