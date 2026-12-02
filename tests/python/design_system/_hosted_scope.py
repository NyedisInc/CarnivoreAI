from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from tests.python.design_system._sources import css_of, split_selectors

HANDED_PROPS: dict[str, frozenset[str]] = {
    "Page": frozenset({"find", "bar", "tabs", "notes", "detail", "detailActions", "actions", "sub"}),
    "ManagerFrame": frozenset({"actions", "toolbar", "zone"}),
}
MANAGER_FRAME = "web/src/lib/manager-frame/ManagerFrame.svelte"
_SCRIPT = re.compile(r"<script[^>]*>.*?</script>", re.S)
_STYLE = re.compile(r"<style[^>]*>.*?</style>", re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_IMPORT = re.compile(r"""import\s+([A-Z]\w*)\s*(?:,\s*\{[^}]*\}\s*)?\s+from\s+['"](\.{1,2}/[^'"]+\.svelte)['"]""")
_SNIPPET_OPEN = re.compile(r"\{#snippet\s+(\w+)\s*\(")
_RENDER = re.compile(r"\{@render\s+(\w+)")
_TAG = re.compile(r"<([A-Z]\w*)(?=[\s/>])")
_CLASS_ATTR = re.compile(r"""\bclass=(["'])(.*?)\1""", re.S)
_CLASS_DIRECTIVE = re.compile(r"\bclass:([\w-]+)")
_CLASS_EXPR = re.compile(r"\bclass=\{([^{}]*)\}")
_DATA_ATTR = re.compile(r"""(?<![\w-])(data-[\w-]+)(?==|[\s/>])""")
_GLOBAL = re.compile(r":global\(([^()]*)\)")
_SEL_CLASS = re.compile(r"\.([\w-]+)")
_SEL_DATA = re.compile(r"\[(data-[\w-]+)")
_VAR_DEF = re.compile(r"(?<![\w-])(--[\w-]+)\s*:")
_VAR_READ = re.compile(r"var\(\s*(--[\w-]+)")


def markup_of(text: str) -> str:
    return _COMMENT.sub("", _STYLE.sub("", _SCRIPT.sub("", text)))


def blank_quotes(text: str) -> str:
    return re.sub(r"""(["'])(.*?)\1""", lambda m: m.group(1) + " " * len(m.group(2)) + m.group(1), text, flags=re.S)


def opening_tags(markup: str, name: str) -> list[str]:
    shape = blank_quotes(markup)
    tags: list[str] = []
    for match in re.finditer(rf"<{name}(?=[\s/>])", shape):
        depth = 0
        for end in range(match.end(), len(shape)):
            depth += (shape[end] == "{") - (shape[end] == "}")
            if shape[end] == ">" and depth == 0:
                tags.append(markup[match.start() : end + 1])
                break
    return tags


def snippet_bodies(markup: str) -> dict[str, str]:
    bodies: dict[str, str] = {}
    for match in _SNIPPET_OPEN.finditer(markup):
        depth = 1
        for close in re.finditer(r"\{#snippet\s|\{/snippet\}", markup[match.end() :]):
            depth += 1 if close.group(0).startswith("{#") else -1
            if depth == 0:
                bodies[match.group(1)] = markup[match.end() : match.end() + close.start()]
                break
    return bodies


def handed_names(tag: str, frame: str, bodies: dict[str, str]) -> set[str]:
    props = HANDED_PROPS[frame]
    names = {name for name in props if name in bodies}
    for prop, expr in re.findall(r"(?<![\w-])(\w+)=\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}", tag):
        if prop in props:
            names.update(word for word in re.findall(r"\b\w+\b", expr) if word in bodies)
    names.update(word for word in re.findall(r"\{(\w+)\}", tag) if word in props and word in bodies)
    return names


def hooks_in(markup: str) -> set[str]:
    hooks = {f".{word}" for _q, value in _CLASS_ATTR.findall(markup) for word in re.sub(r"\{[^}]*\}", " ", value).split()}
    hooks.update(f".{word}" for word in _CLASS_DIRECTIVE.findall(markup))
    hooks.update(f".{word}" for expr in _CLASS_EXPR.findall(markup) for _q, text in re.findall(r"""(['"])(.*?)\1""", expr) for word in text.split())
    hooks.update(f"[{word}" for word in _DATA_ATTR.findall(blank_quotes(markup)))
    return hooks


@dataclass
class Reader:

    root: Path
    _texts: dict[str, str] = field(default_factory=dict)

    def text(self, rel: str) -> str:
        if rel not in self._texts:
            self._texts[rel] = (self.root / rel).read_text()
        return self._texts[rel]

    def imports(self, rel: str) -> dict[str, str]:
        base = (self.root / rel).parent
        found = {}
        for name, spec in _IMPORT.findall(self.text(rel)):
            child = (base / spec).resolve()
            if child.is_file() and child.is_relative_to(self.root.resolve()):
                found[name] = child.relative_to(self.root.resolve()).as_posix()
        return found

    def component_hooks(self, rel: str, seen: set[str]) -> set[str]:
        if rel in seen:
            return set()
        seen.add(rel)
        markup = markup_of(self.text(rel))
        hooks = hooks_in(markup)
        imports = self.imports(rel)
        for name in set(_TAG.findall(markup)) & set(imports):
            hooks |= self.component_hooks(imports[name], seen)
        return hooks

    def handed_hooks(self, rel: str, names: set[str], bodies: dict[str, str]) -> set[str]:
        hooks: set[str] = set()
        todo, done, seen = list(names), set(), {rel}
        imports = self.imports(rel)
        while todo:
            name = todo.pop()
            if name in done or name not in bodies:
                continue
            done.add(name)
            body = bodies[name]
            hooks |= hooks_in(body)
            todo.extend(_RENDER.findall(body))
            for tag in set(_TAG.findall(body)) & set(imports):
                hooks |= self.component_hooks(imports[tag], seen)
        return hooks


@dataclass(frozen=True)
class HostedPage:

    rel: str
    roots: frozenset[str]
    hooks: frozenset[str]


def static_classes(tag: str) -> set[str]:
    return {word for _q, value in _CLASS_ATTR.findall(tag) for word in re.sub(r"\{[^}]*\}", " ", value).split()}


def manager_frame_roots(reader: Reader) -> set[str]:
    if not (reader.root / MANAGER_FRAME).is_file():
        return set()
    return {word for tag in opening_tags(markup_of(reader.text(MANAGER_FRAME)), "Page") for word in static_classes(tag)}


def hosted_page(reader: Reader, rel: str) -> HostedPage | None:
    markup = markup_of(reader.text(rel))
    bodies = snippet_bodies(markup)
    roots: set[str] = set()
    names: set[str] = set()
    for frame in HANDED_PROPS:
        for tag in opening_tags(markup, frame):
            roots |= static_classes(tag)
            if frame == "ManagerFrame":
                roots |= manager_frame_roots(reader)
            names |= handed_names(tag, frame, bodies)
    if not roots:
        return None
    return HostedPage(rel, frozenset(roots), frozenset(reader.handed_hooks(rel, names, bodies)))


def compounds(selector: str) -> list[str]:
    parts, depth, cur = [], 0, ""
    for ch in _GLOBAL.sub(r"\1", selector):
        depth += (ch in "([") - (ch in ")]")
        if depth == 0 and ch in " >+~":
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return [part for part in [*parts, cur] if part.strip()]


def rules(css: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    depth, start, head = 0, 0, ""
    for i, ch in enumerate(css):
        if ch == "{":
            if depth == 0:
                head, start = css[start:i].strip(), i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                body = css[start:i]
                found.extend(rules(body) if head.startswith("@") else [(head, body)])
                start = i + 1
    return found


def _hooks_of(compound: str) -> set[str]:
    return {f".{c}" for c in _SEL_CLASS.findall(compound)} | {f"[{d}" for d in _SEL_DATA.findall(compound)}


def names_handed(compound: str, hooks: frozenset[str]) -> bool:
    subject = _hooks_of(re.sub(r":(?:not|has)\([^()]*\)", "", compound))
    classes = {hook for hook in subject if hook.startswith(".")}
    return classes <= hooks if classes else bool(subject & hooks)


def reaches_through_root(selector: str, page: HostedPage) -> bool:
    parts = compounds(selector)
    roots = {f".{root}" for root in page.roots}
    for index, part in enumerate(parts[:-1]):
        if is_root_compound(part, roots):
            below = [nxt for nxt in parts[index + 1 :] if _hooks_of(nxt)]
            return bool(below) and names_handed(below[0], page.hooks)
    return False


def is_root_compound(compound: str, roots: set[str]) -> bool:
    classes = {hook for hook in _hooks_of(compound) if hook.startswith(".")}
    return bool(classes & roots) and classes <= roots


def root_only_vars(sheet_rules: list[tuple[str, str]], page: HostedPage) -> set[str]:
    roots = {f".{root}" for root in page.roots}
    on_root: set[str] = set()
    elsewhere: set[str] = set()
    read: set[str] = set()
    for head, body in sheet_rules:
        for selector in split_selectors(head):
            parts = compounds(selector)
            defs = set(_VAR_DEF.findall(body))
            (on_root if any(_hooks_of(p) & roots for p in parts) else elsewhere).update(defs)
            if parts and names_handed(parts[-1], page.hooks) and not any(_hooks_of(p) & roots for p in parts):
                read.update(_VAR_READ.findall(body))
    return (read & on_root) - elsewhere


def sheet_rules(root: Path) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for path in sorted((root / "web" / "src").rglob("*")):
        if path.suffix in {".css", ".svelte"} and path.is_file():
            out[path.relative_to(root).as_posix()] = rules(css_of(path))
    return out
