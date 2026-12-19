
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import FrozenSet, List, Optional, Sequence

from src.core.background_work.measured import ProcessSnapshot


@dataclass(frozen=True)
class _Grammar:

    flags: str = ""
    values: str = ""
    long_flags: FrozenSet[str] = frozenset()
    long_values: FrozenSet[str] = frozenset()
    positionals: int = 0


_WRAPPERS = {
    "sudo": _Grammar(flags="ABEHKknPS", values="ughprCDRTUt"),
    "timeout": _Grammar(flags="v", values="sk", long_flags=frozenset({"preserve-status", "foreground", "verbose"}),
                        long_values=frozenset({"signal", "kill-after"}), positionals=1),
    "env": _Grammar(flags="i0v", values="uC", long_flags=frozenset({"ignore-environment"})),
    "nohup": _Grammar(),
    "nice": _Grammar(flags="0123456789", values="n", long_values=frozenset({"adjustment"})),
}
_SSH = _Grammar(flags="46AaCfGgKkMNnqsTtVvXxYy", values="BbcDEeFIiJLlmOopQRSWw")
_TAIL = _Grammar(flags="qvzrf0123456789F", values="ncsb", long_flags=frozenset({"follow", "retry", "quiet", "silent", "verbose", "zero-terminated"}),
                 long_values=frozenset({"lines", "bytes", "pid", "sleep-interval", "max-unchanged-stats"}))
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _read_options(tokens: Sequence[str], grammar: _Grammar) -> Optional[tuple]:
    seen: set = set()
    i = 0
    while i < len(tokens) and tokens[i].startswith("-") and tokens[i] != "-":
        token = tokens[i]
        i += 1
        if token == "--":
            break
        if token.startswith("--"):
            name, has_value, _ = token[2:].partition("=")
            if name in grammar.long_values:
                if not has_value:
                    i += 1
            elif name not in grammar.long_flags:
                return None
            seen.add(name)
            continue
        for pos, letter in enumerate(token[1:], start=1):
            if letter in grammar.values:
                if pos == len(token) - 1:
                    i += 1
                break
            if letter not in grammar.flags:
                return None
            seen.add(letter)
    if i > len(tokens):
        return None
    return i, seen


def _strip_wrappers(tokens: List[str]) -> Optional[List[str]]:
    while tokens and os.path.basename(tokens[0]) in _WRAPPERS:
        grammar = _WRAPPERS[os.path.basename(tokens[0])]
        parsed = _read_options(tokens[1:], grammar)
        if parsed is None:
            return None
        rest = tokens[1 + parsed[0]:]
        if os.path.basename(tokens[0]) == "env":
            while rest and _ASSIGNMENT.match(rest[0]):
                rest = rest[1:]
        rest = rest[grammar.positionals:]
        tokens = rest
    return tokens or None


def program_words(command: str) -> Optional[List[str]]:
    return _strip_wrappers((command or "").split())


def _is_tail_follow(tokens: Sequence[str]) -> bool:
    if not tokens or os.path.basename(tokens[0]) != "tail":
        return False
    parsed = _read_options(tokens[1:], _TAIL)
    return parsed is not None and bool(parsed[1] & {"f", "F", "follow"})


def _ssh_remote(tokens: Sequence[str]) -> Optional[List[str]]:
    parsed = _read_options(tokens[1:], _SSH)
    if parsed is None:
        return None
    rest = tokens[1 + parsed[0]:]
    return list(rest[1:]) or None


def command_follows_log(command: str) -> bool:
    words = _strip_wrappers((command or "").split())
    if words is None:
        return False
    if os.path.basename(words[0]) == "ssh":
        remote = _ssh_remote(words)
        words = _strip_wrappers(remote) if remote else None
        if words is None:
            return False
    return _is_tail_follow(words)


def child_follows(snapshot: ProcessSnapshot, children: Sequence[int]) -> bool:
    return len(children) == 1 and command_follows_log(snapshot.commands.get(children[0], ""))
