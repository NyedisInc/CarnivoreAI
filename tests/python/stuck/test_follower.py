
from __future__ import annotations

import pytest

from src.core.stuck.follower import command_follows_log


@pytest.mark.parametrize("command", [
    "tail -f x.log", "tail -F x", "tail -n 0 -F a b c", "tail -n5 -f x", "tail -fn 5 x", "tail --follow=name x", "tail --lines=5 --follow x",
    "tail --pid 123 -f x", "tail -c 10K -F a", "tail -qF a b", "/usr/bin/tail -f x",
    "sudo tail -f x", "sudo -u root tail -f x", "sudo timeout 5400 tail -n 0 -F a b c", "timeout -s KILL 60 tail -f x", "env A=1 B=2 tail -f x",
    "nohup tail -f x", "nice -n 5 tail -f x", "nice -10 tail -f x", "sudo -n env -i timeout --foreground 5 nice tail -F x",
    "ssh host tail -f y", "ssh -J u@h1 u@h2 tail -F y", "ssh -o ConnectTimeout=20 -o ServerAliveInterval=30 -J u@h1 u@h2 sudo timeout 5400 tail -n 0 -F a b",
    "ssh -oBatchMode=yes -p 2222 -l ops host tail -f y", "ssh -tt host timeout 60 tail -f y", "ssh -- host tail -f y", "sudo ssh host tail -f y",
])
def test_a_follower(command: str) -> None:
    assert command_follows_log(command) is True


@pytest.mark.parametrize("command", [
    "", "tail", "tail x", "tail -n 5 x", "tail x -f", "tail -n 0 x -F", "tail -n", "tailf x", "mytail -f x", "echo tail -f x",
    "cat x | tail -f", "bash -c 'tail -f x'", "ssh host", "ssh host cd x && tail -f y", "ssh host ./deploy.sh tail", "ssh host tail x", "ssh -Z host tail -f y",
    "ssh -o", "ssh host echo ok; tail", "sudo", "sudo -h tail -f x", "timeout tail -f x", "timeout 5", "env -Z tail -f x", "sudo --bogus tail -f x",
    "tail --bogus -f x", "tail --foll x", "grep -f pats x", "sleep 5 -f",
])
def test_not_a_follower(command: str) -> None:
    assert command_follows_log(command) is False
