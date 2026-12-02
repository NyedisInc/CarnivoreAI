
from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path
from typing import Iterator, List, Optional, Pattern, Set, Tuple

JS_STRING = re.compile(r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*\"""")
CATALOG_KEY = re.compile(r"""^\s*(?:'[^'\n]*'|"[^"\n]*"|[A-Za-z_]\w*)\s*:""")
JS_COMMENT = re.compile(r"^\s*(?://|/\*|\*)")
QUOTE_MARKS = '"“”'


class ScanError(AssertionError):
    pass


def read_text(root: Path, path: str, max_bytes: int, strict: bool) -> str:
    full = root / path
    try:
        if not full.is_file() or full.stat().st_size > max_bytes:
            raise OSError(f"missing or over {max_bytes} bytes")
        return full.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        if strict:
            raise ScanError(f"{path} is in a scanned scope but could not be read: {exc}") from exc
        return ""


def catalog_values(text: str) -> Iterator[Tuple[int, str, str]]:
    for no, line in enumerate(text.splitlines(), 1):
        if JS_COMMENT.match(line):
            continue
        key = CATALOG_KEY.match(line)
        if not key:
            continue
        for literal in JS_STRING.findall(line[key.end():]):
            yield no, line, literal[1:-1]


def catalog_entry_count(text: str) -> int:
    return sum(1 for line in text.splitlines() if not JS_COMMENT.match(line) and CATALOG_KEY.match(line))


def toml_strings(text: str, path: str) -> Iterator[Tuple[str, str]]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ScanError(f"{path} is not valid TOML: {exc}") from exc
    stack: List[Tuple[str, object]] = [("", data)]
    while stack:
        where, node = stack.pop()
        if isinstance(node, str):
            yield where, node
        elif isinstance(node, dict):
            stack.extend((f"{where}.{k}" if where else str(k), v) for k, v in node.items())
        elif isinstance(node, list):
            stack.extend((f"{where}[{i}]", v) for i, v in enumerate(node))


def _concat_leaves(node: ast.AST) -> List[ast.AST]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _concat_leaves(node.left) + _concat_leaves(node.right)
    return [node]


def _is_str(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def string_texts(tree: ast.AST, skip_lines: Set[int]) -> Iterator[Tuple[int, str]]:
    skip = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    used: Set[int] = set()
    for node in ast.walk(tree):
        if id(node) in used or id(node) in skip or getattr(node, "lineno", 0) in skip_lines:
            continue
        if isinstance(node, ast.JoinedStr):
            used.update(id(v) for v in node.values)
            yield node.lineno, "".join(v.value if _is_str(v) else "{}" for v in node.values)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and any(_is_str(leaf) for leaf in _concat_leaves(node)):
            leaves = _concat_leaves(node)
            used.update(id(leaf) for leaf in leaves)
            used.update(id(n) for n in ast.walk(node) if isinstance(n, ast.BinOp))
            yield node.lineno, "".join(leaf.value if _is_str(leaf) else "{}" for leaf in leaves)
        elif _is_str(node):
            yield node.lineno, node.value


def assignment_lines(tree: ast.Module, name: str) -> Set[int]:
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return set()


def mask_markdown_code(lines: List[str], code: Pattern[str]) -> List[str]:
    out, fenced = [], False
    for line in lines:
        if line.lstrip().startswith("```"):
            fenced = not fenced
            out.append("")
            continue
        out.append("" if fenced else code.sub(lambda m: " " * len(m.group(0)), line))
    return out


def _is_opener(line: str, col: int) -> bool:
    ch = line[col]
    return ch == "\u201c" or (ch == '"' and (col == 0 or not line[col - 1].isalnum()))


def _is_closer(line: str, col: int) -> bool:
    ch = line[col]
    return ch == "\u201d" or (ch == '"' and (col + 1 >= len(line) or not line[col + 1].isalnum()))


def _lead_in(lines: List[str], open_at: Tuple[int, int], floor: Tuple[int, int]) -> str:
    (ol, oc), (fl, fc) = open_at, floor
    parts = [lines[i][fc if i == fl else 0:oc if i == ol else len(lines[i])] for i in range(fl, ol + 1)]
    return " ".join(parts) + lines[ol][oc]


def attributed(lead: str, marker: Pattern[str], clause: Pattern[str]) -> bool:
    last = None
    for last in marker.finditer(lead):
        pass
    if last is None:
        return False
    framing = lead[last.end():-1].rsplit(";", 1)[-1]
    return re.search(r"[.!?](?:\s|$)", framing) is None and clause.fullmatch(framing) is not None


def blank_attributed_quotes(lines: List[str], marker: Pattern[str], lookback: int, clause: Pattern[str]) -> List[str]:
    out = [list(line) for line in lines]
    para_start, opened, prev_end = 0, None, (0, 0)
    for li, line in enumerate(lines):
        if not line.strip():
            para_start, opened, prev_end = li + 1, None, (li + 1, 0)
            continue
        for col, ch in enumerate(line):
            if ch not in QUOTE_MARKS:
                continue
            if opened is None:
                if _is_opener(line, col):
                    opened = (li, col)
                continue
            if not _is_closer(line, col):
                continue
            (ol, oc), opened = opened, None
            floor = max((max(para_start, ol - lookback), 0), prev_end)
            prev_end = (li, col + 1)
            if attributed(_lead_in(lines, (ol, oc), floor), marker, clause):
                for bl in range(ol, li + 1):
                    start = oc if bl == ol else 0
                    end = col + 1 if bl == li else len(out[bl])
                    out[bl][start:end] = [" "] * (end - start)
    return ["".join(chars) for chars in out]


def first_match(rows: List[Tuple[Pattern[str], Pattern[str]]], path: str, text: str) -> Optional[int]:
    return next((i for i, (g, rx) in enumerate(rows) if g.match(path) and rx.search(text)), None)
