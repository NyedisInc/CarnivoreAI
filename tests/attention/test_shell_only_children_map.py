
from __future__ import annotations

import random
from typing import Dict, Mapping, Optional

import pytest

from src.core.attention import shell_only
from src.core.background_work.measured import ProcessSnapshot

HOPS = 64


def _descends_from(pid: int, root: int, parents: Mapping[int, int]) -> bool:
    cursor: Optional[int] = pid
    for _ in range(HOPS):
        if cursor is None:
            return False
        if cursor == root:
            return True
        cursor = parents.get(cursor)
    return False


def reference_only_shell(pane_pid: Optional[int], snap: ProcessSnapshot) -> Optional[bool]:
    if pane_pid is None or not snap.ok or pane_pid not in snap.commands:
        return None
    for pid, command in snap.commands.items():
        if _descends_from(pid, pane_pid, snap.parents) and not shell_only._is_shell(command):
            return False
    return True


def reference_no_agent(pane_pids, snap: ProcessSnapshot) -> Optional[bool]:
    pids = list(pane_pids)
    if not pids or not snap.ok or any(p is None or p not in snap.commands for p in pids):
        return None
    for pid, command in snap.commands.items():
        if any(_descends_from(pid, root, snap.parents) for root in pids) and shell_only.is_agent_process(command):
            return False
    return True


def random_table(seed: int, size: int = 120) -> ProcessSnapshot:
    rng = random.Random(seed)
    words = ["-zsh", "/bin/bash", "node /x/server.js", "tail -f x.log", "/usr/local/bin/claude --resume a", "sleep 9", "codex exec"]
    parents: Dict[int, int] = {}
    commands: Dict[int, str] = {}
    for pid in range(2, size):
        parents[pid] = rng.choice([1] + list(range(2, pid))) if rng.random() < 0.95 else rng.randint(2, size)
        commands[pid] = rng.choice(words)
    commands[1] = "/sbin/launchd"
    return ProcessSnapshot(parents=parents, commands=commands)


@pytest.mark.parametrize("seed", range(25))
def test_the_children_map_walk_answers_what_the_per_pane_scan_answered(seed: int) -> None:
    snap = random_table(seed)
    for pane in (2, 3, 5, 8, 13, 21, 55, 999, None):
        assert shell_only.pane_runs_only_shell(pane, snap) == reference_only_shell(pane, snap), (seed, pane)
    for panes in ([2], [3, 5], [8, 13, 21], [2, 999], []):
        assert shell_only.panes_run_no_agent(panes, snap) == reference_no_agent(panes, snap), (seed, panes)


def test_a_chain_deeper_than_the_hop_cap_is_not_walked_past_it() -> None:
    parents = {n: n - 1 for n in range(2, 140)}
    commands = {n: "-zsh" for n in range(1, 140)}
    commands[130] = "node server.js"
    snap = ProcessSnapshot(parents=parents, commands=commands)
    assert shell_only.pane_runs_only_shell(1, snap) == reference_only_shell(1, snap) is True
    commands[40] = "node server.js"
    assert shell_only.pane_runs_only_shell(1, ProcessSnapshot(parents=parents, commands=commands)) is False


def test_one_map_is_built_per_table_for_every_pane(monkeypatch: pytest.MonkeyPatch) -> None:
    snap = random_table(1, 400)
    builds = []
    real = shell_only.children_map
    monkeypatch.setattr(shell_only, "children_map", lambda parents: builds.append(1) or real(parents))
    for pane in range(2, 62):
        shell_only.pane_runs_only_shell(pane, snap)
        shell_only.panes_run_no_agent([pane], snap)
    assert len(builds) == 1
    shell_only.pane_runs_only_shell(2, random_table(2, 400))
    assert len(builds) == 2
