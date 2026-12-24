
import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from src.core.pack.load import process_tree as pt
from src.core.pack.placement import maintain
from src.core.pack.reserve import attached, session_demote as sd, throttle as th
from src.core.session_delivery.input_lock import KEYSTROKES
from src.core.terminal_size import TerminalSizeNegotiator

P = pt.Proc
BG = th.PRIO_DARWIN_BG
OVER, UNDER = (9.0, 7.5, 10), (1.0, 7.5, 10)
FAR_OVER = (9.5, 5.5, 10)


def H(pid, ppid, cpu=100.0, running=1):
    return P(pid, ppid, cpu, 0, running)


class Fleet:

    def __init__(self, procs, starts=None, agents=()):
        self.agents = set(agents)
        self.procs = list(procs)
        self.starts = dict(starts or {p.pid: f"t{p.pid}" for p in procs})
        self.prio, self.calls = {}, []

    def setpriority(self, which, pid, value):
        self.calls.append((pid, value))
        self.prio[pid] = value

    def argv_of(self, pids):
        return {p: ("claude",) for p in pids if p in self.agents}

    def start_of(self, pids):
        return {p: self.starts[p] for p in pids if p in self.starts}


def _throttle(fleet, roots, figures, *, exempt=None, select=None, **more):
    return th.Throttle(measure=lambda: figures[0], roots=lambda: roots, exempt=exempt, ps=lambda: fleet.procs, enabled=True,
                       setpriority=fleet.setpriority, start_of=fleet.start_of, select=select, argv_of=fleet.argv_of, **more)



def _stray_fleet():
    return Fleet([P(10, 1, 0, 0), P(11, 10, 0, 0), H(12, 11)], agents={11})


def _orphan(fleet, pid):
    fleet.procs = [p._replace(ppid=1) if p.pid == pid else p for p in fleet.procs]


def test_stray_with_the_same_start_time_is_restored_once_and_forgotten():
    fleet, figures = _stray_fleet(), [OVER]
    t = _throttle(fleet, [10], figures)
    assert t.tick() == 1 and fleet.prio[12] == BG and BG not in (fleet.prio.get(10), fleet.prio.get(11))
    _orphan(fleet, 12)
    fleet.calls.clear()
    assert t.tick() == 0 and (12, 0) in fleet.calls and fleet.prio[12] == 0
    fleet.calls.clear()
    t.tick()
    assert fleet.calls == [] and 12 not in t.held_pids()


def test_stray_whose_start_time_changed_is_never_touched():
    fleet, figures = _stray_fleet(), [OVER]
    t = _throttle(fleet, [10], figures)
    t.tick()
    _orphan(fleet, 12)
    fleet.starts[12] = "reused"
    fleet.calls.clear()
    t.tick()
    assert fleet.calls == [] and fleet.prio[12] == BG and 12 not in t.held_pids()


def test_dead_stray_is_forgotten_without_a_call():
    fleet, figures = _stray_fleet(), [OVER]
    t = _throttle(fleet, [10], figures)
    t.tick()
    fleet.procs = [p for p in fleet.procs if p.pid != 12]
    del fleet.starts[12]
    fleet.calls.clear()
    t.tick()
    assert fleet.calls == [] and 12 not in t.held_pids()


def test_stray_is_restored_under_the_line_too_and_no_start_read_without_a_stray():
    fleet, figures, reads = _stray_fleet(), [OVER], []
    t = _throttle(fleet, [10], figures)
    real = fleet.start_of
    t._start_of = lambda pids: (reads.append(set(pids)), real(pids))[1]
    t.tick()
    assert reads == [{12}]
    reads.clear()
    t.tick()
    assert reads == []
    _orphan(fleet, 12)
    figures[0] = UNDER
    fleet.calls.clear()
    t.tick()
    assert fleet.calls == [(12, 0)]



def _db():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE sessions (id INTEGER PRIMARY KEY, tmux_socket TEXT, tmux_name TEXT, origin TEXT NOT NULL);
        CREATE TABLE swarm_agents (id INTEGER PRIMARY KEY, session_row_id INTEGER, torn_down_at TEXT);
        CREATE TABLE swarm_wakes (agent_id INTEGER, ended_at TEXT);
        CREATE TABLE swarm_remote_bodies (session_row_id INTEGER, torn_down_at TEXT);
    """)
    return conn


def _open(conn):
    class Handle:
        def __getattr__(self, name):
            return getattr(conn, name)

        def close(self):
            pass

    return lambda: Handle()


def _seed(conn):
    conn.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)", [
        (1, "testsock", "body_one", "created"), (2, "testsock", "body_two", "created"), (3, "testsock", "plain", "created"),
        (4, "peer", "remote_one", "peer"), (5, "peer", "remote_body", "peer")])
    conn.executemany("INSERT INTO swarm_agents VALUES (?, ?, NULL)", [(1, 1), (2, 2)])
    conn.executemany("INSERT INTO swarm_wakes VALUES (?, NULL)", [(1,), (2,)])
    conn.execute("INSERT INTO swarm_remote_bodies VALUES (5, NULL)")


@pytest.fixture()
def tmux(monkeypatch):
    asked = []

    def prefix(socket):
        asked.append(socket)
        return ["tmux", "-L", socket]

    monkeypatch.setattr(sd, "tmux_argv_prefix", prefix)
    monkeypatch.setattr(th, "tmux_argv_prefix", prefix)
    return asked


def test_peer_rows_never_cause_a_tmux_call_in_either_throttle_path(tmux):
    conn = _db()
    _seed(conn)
    ran = []

    def run(argv):
        ran.append(argv)
        extra = "\t0" if "attached" in argv[-1] else ""
        return "".join(f"{n}\t{p}{extra}\n" for n, p in (("body_one", 101), ("body_two", 102), ("plain", 103)))

    panes = sd.pane_roots(_open(conn), run=run)
    assert panes == {"plain": [103]}
    loose, held = th.agent_panes(_open(conn), run=run)
    assert sorted(loose + held) == [101, 102]
    assert {a[2] for a in ran} == {"testsock"} and set(tmux) == {"testsock"}



def _bodies(run_lines):
    conn = _db()
    conn.executemany("INSERT INTO sessions VALUES (?, 'testsock', ?, 'created')", [(i, n) for i, n in enumerate(("tmuxed", "watched", "typed", "plain", "hidden"), 1)])
    conn.executemany("INSERT INTO swarm_agents VALUES (?, ?, NULL)", [(i, i) for i in range(1, 6)])
    conn.executemany("INSERT INTO swarm_wakes VALUES (?, NULL)", [(i,) for i in range(1, 6)])
    return conn, lambda argv: run_lines


LINES = "tmuxed\t11\t1\nwatched\t21\t0\ntyped\t31\t0\nplain\t41\t0\nhidden\t51\t0\n"


def test_agent_panes_splits_attached_from_loose(tmux):
    conn, run = _bodies(LINES)
    loose, held = th.agent_panes(_open(conn), run=run, viewing=lambda names: {"watched", "typed"} & names)
    assert sorted(loose) == [41, 51] and sorted(held) == [11, 21, 31]


class _Registry:
    def __init__(self, ids):
        self.ids = ids

    def registered_ids_for_tmux_name(self, name):
        return self.ids.get(name, [])


class _Manager:
    def __init__(self, ids):
        self._registry = _Registry(ids)
        self._terminal_size_negotiator = TerminalSizeNegotiator()


def test_viewing_counts_a_visible_terminal_viewer_and_recent_input_but_not_a_hidden_tab():
    mgr = _Manager({"watched": ["ses_w"], "hidden": ["ses_h"], "typed": ["ses_t"], "plain": ["ses_p"]})
    neg = mgr._terminal_size_negotiator
    neg.set_client_size("ses_w", "ws1", 80, 24, voting=True)
    neg.set_client_size("ses_h", "ws2", 80, 24, voting=False)
    sd.note_viewer_input("typed")
    try:
        got = attached.make_viewing(lambda: mgr)({"watched", "hidden", "typed", "plain"})
    finally:
        KEYSTROKES.clear()
    assert got == {"watched", "typed"}
    assert attached.make_viewing(lambda: None)({"watched"}) == set()


def _fleet_of_bodies():
    procs = []
    for root in (11, 21, 31, 41, 51):
        procs += [P(root, 1, 0, 0), P(root + 1, root, 0, 0), H(root + 2, root + 1)]
    return Fleet(procs, agents={root + 1 for root in (11, 21, 31, 41, 51)})


def test_attached_bodies_are_not_demoted_and_earlier_demotions_come_back_within_one_tick(tmux):
    conn, run = _bodies(LINES)
    fleet = _fleet_of_bodies()
    for pid in (11, 12, 13, 21, 22, 23, 31, 32, 33):
        fleet.prio[pid] = BG
    box = attached.BodyPanes(_open(conn), run=run, viewing=lambda names: {"watched", "typed"} & names)
    t = _throttle(fleet, [], [OVER], exempt=box.attached)
    t._roots = box.loose
    assert t.held_pids() == frozenset()
    t.tick()
    assert {fleet.prio.get(p) for p in (11, 12, 13, 21, 22, 23, 31, 32, 33)} == {0}
    assert {fleet.prio[p] for p in (43, 53)} == {BG}
    assert fleet.prio.get(42, 0) == 0 and fleet.prio.get(52, 0) == 0
    fleet.calls.clear()
    t.tick()
    assert fleet.calls == []


def test_a_body_that_becomes_attached_is_restored_on_the_next_beat(tmux):
    conn, run = _bodies(LINES)
    fleet, watching = _fleet_of_bodies(), [set()]
    box = attached.BodyPanes(_open(conn), run=run, viewing=lambda names: watching[0] & names)
    t = _throttle(fleet, [], [FAR_OVER], exempt=box.attached)
    t._roots = box.loose
    t.tick()
    assert fleet.prio[43] == BG and fleet.prio.get(42, 0) == 0
    watching[0] = {"plain"}
    t.tick()
    assert fleet.prio[43] == 0 and 43 not in t.held_pids()


@pytest.mark.parametrize("figures", [(7.2, 7.5, 10), (1.0, 7.5, 10)], ids=["inside_the_band", "fully_under_the_line"])
def test_a_body_that_becomes_attached_is_restored_even_when_the_machine_is_no_longer_over_the_line(tmux, figures):
    conn, run = _bodies(LINES)
    fleet, watching, load = _fleet_of_bodies(), [set()], [FAR_OVER]
    box = attached.BodyPanes(_open(conn), run=run, viewing=lambda names: watching[0] & names)
    t = th.Throttle(measure=lambda: load[0], roots=box.loose, exempt=box.attached, ps=lambda: fleet.procs, enabled=True,
                    setpriority=fleet.setpriority, start_of=fleet.start_of, argv_of=fleet.argv_of)
    t.tick()
    assert fleet.prio[43] == BG
    load[0] = figures
    watching[0] = {"plain"}
    t.tick()
    assert fleet.prio[43] == 0 and 43 not in t.held_pids()
    assert fleet.prio[53] == BG and 53 in t.held_pids()


def test_boot_clear_restores_every_agent_tree_whatever_the_line_says():
    fleet = _fleet_of_bodies()
    for p in fleet.procs:
        fleet.prio[p.pid] = BG
    t = _throttle(fleet, [41], [OVER], exempt=lambda: [11])
    assert t.boot_clear() == 6 and {fleet.prio[p] for p in (11, 12, 13, 41, 42, 43)} == {0}
    assert fleet.prio[21] == BG


def test_the_agent_process_is_never_lowered_only_its_descendants():
    fleet = Fleet([P(10, 1, 0, 0), H(11, 10), H(12, 11), H(13, 12)], agents={11})
    fleet.prio[11] = BG
    t = _throttle(fleet, [10], [OVER])
    assert t.tick() == 2
    assert fleet.prio[12] == BG and fleet.prio[13] == BG and fleet.prio[11] == 0 and fleet.prio.get(10, 0) == 0
    assert (11, BG) not in fleet.calls and (10, BG) not in fleet.calls


def test_a_pane_with_no_agent_process_has_everything_below_its_root_lowered():
    fleet = Fleet([P(10, 1, 0, 0), H(11, 10), H(12, 11)])
    t = _throttle(fleet, [10], [OVER])
    assert t.tick() == 2 and fleet.prio[11] == BG and fleet.prio[12] == BG and fleet.prio.get(10, 0) == 0



def _agent_with(*children):
    return Fleet([P(10, 1, 0, 0), P(11, 10, 0, 0), *children], agents={11})


class _Meter:

    def __init__(self, share):
        self.share = share

    def busy_fraction(self, window):
        return self.share


def test_a_light_child_is_never_parked_however_far_over_the_line_the_machine_is():
    unmeasured = P(14, 11, 100.0, 0)
    fleet = _agent_with(H(12, 11, cpu=0.4, running=1), H(13, 11, cpu=th.BURN_PCT - 0.1), unmeasured)
    t = _throttle(fleet, [10], [(10.0, 7.0, 10)])
    assert t.tick() == 0 and BG not in fleet.prio.values()


def test_the_heaviest_go_first_and_only_until_the_machine_is_back_under_the_line():
    fleet = _agent_with(H(12, 11, cpu=30.0), H(13, 11, cpu=90.0), H(14, 11, cpu=60.0), H(15, 11, cpu=80.0))
    meter = _Meter(0.9)
    t = _throttle(fleet, [10], [OVER], meter=meter)
    assert t.tick() == 2 and t.held_pids() == {13, 15}
    assert t.parked_cores == pytest.approx(1.7)
    meter.share = 0.73
    assert t.tick() == 2 and t.held_pids() == {13, 15}
    meter.share = 0.8
    assert t.tick() == 3 and t.held_pids() == {13, 14, 15}


def test_two_throttles_on_one_beat_do_not_both_cover_the_same_excess():
    first, second = _agent_with(H(12, 11), H(13, 11)), _agent_with(H(12, 11), H(13, 11))
    a, b = _throttle(first, [10], [OVER]), _throttle(second, [10], [(9.0, 6.5, 10)])

    class EndOfBeat(BaseException):
        pass

    def open_db():
        raise EndOfBeat

    with pytest.raises(EndOfBeat):
        asyncio.run(maintain.run(None, SimpleNamespace(open_db=open_db), a, tick=0, extra=(b,)))
    assert len(a.held_pids()) == 2 and len(b.held_pids()) == 1


def test_a_cooled_process_is_released_at_once_and_a_starved_one_is_not():
    fleet = _agent_with(H(12, 11), H(13, 11))
    t = _throttle(fleet, [10], [OVER], meter=_Meter(0.9))
    assert t.tick() == 2
    t._meter.share = 0.7
    fleet.procs = _agent_with(H(12, 11, cpu=0.0, running=0), H(13, 11, cpu=0.0, running=1)).procs
    fleet.calls.clear()
    assert t.tick() == 1 and t.held_pids() == {13} and fleet.calls == [(12, 0)]


def test_state_inherited_from_a_parked_parent_is_cleared_once():
    fleet = _agent_with(H(12, 11))
    t = _throttle(fleet, [10], [OVER], meter=_Meter(0.8))
    assert t.tick() == 1
    t._meter.share = 0.7
    fleet.procs.append(H(20, 12, cpu=0.0, running=0))
    fleet.prio[20] = BG
    fleet.calls.clear()
    assert t.tick() == 1 and fleet.calls == [(20, 0)]
    fleet.calls.clear()
    t.tick()
    assert fleet.calls == []


def test_a_child_forked_while_its_parked_parent_was_being_released_is_found_by_one_more_pass():
    fleet, figures, passes = _agent_with(H(12, 11)), [OVER], []
    t = _throttle(fleet, [10], figures)
    t._ps = lambda: (passes.append(1), list(fleet.procs))[1]
    t.tick()
    figures[0], fleet.procs[2] = UNDER, H(12, 11, cpu=0.0, running=0)
    assert t.tick() == 0 and fleet.prio[12] == 0
    fleet.procs.append(H(20, 12, cpu=0.0, running=0))
    fleet.prio[20] = BG
    t.tick()
    assert fleet.prio[20] == 0 and len(passes) == 3
    t.tick()
    assert len(passes) == 3


def test_one_still_burning_under_the_line_is_held_to_the_end_of_its_turn():
    fleet, figures, now = _agent_with(H(12, 11)), [OVER], [0.0]
    t = _throttle(fleet, [10], figures, clock=lambda: now[0])
    t.tick()
    figures[0] = UNDER
    for now[0], held in ((10.0, 1), (29.0, 1), (30.0, 0)):
        assert t.tick() == held
    assert fleet.prio[12] == 0



def _turns(fleet, figures=OVER):
    now = [0.0]
    return _throttle(fleet, [10], [figures], clock=lambda: now[0], meter=_Meter(None)), now


def test_a_steady_burner_takes_turns_and_runs_at_least_half_the_time():
    fleet = _agent_with(H(12, 11))
    t, now = _turns(fleet)
    held = []
    for beat in range(12):
        now[0] = beat * 10.0
        t.tick()
        held.append(fleet.prio[12] == BG)
    assert held == ([True] * 3 + [False] * 3) * 2


def test_two_burners_swap_when_one_is_enough_to_cover_the_excess():
    fleet = _agent_with(H(12, 11, cpu=90.0), H(13, 11, cpu=80.0))
    t, now = _turns(fleet, (8.0, 7.5, 10))
    seen = []
    for now[0] in (0.0, 30.0, 60.0, 90.0):
        t.tick()
        seen.append((set(t.held_pids()), fleet.prio.get(12), fleet.prio.get(13)))
    assert seen == [({12}, BG, 0), ({13}, 0, BG), ({12}, BG, 0), ({13}, 0, BG)]


def test_a_cooled_one_earns_no_free_spell_and_is_parked_again_only_when_it_burns():
    fleet = _agent_with(H(12, 11))
    t, now = _turns(fleet)
    t.tick()
    fleet.procs[2] = H(12, 11, cpu=0.0, running=0)
    now[0] = 10.0
    assert t.tick() == 0 and fleet.prio[12] == 0
    now[0] = 20.0
    assert t.tick() == 0
    fleet.procs[2] = H(12, 11)
    now[0] = 30.0
    assert t.tick() == 1 and fleet.prio[12] == BG


def test_a_reused_pid_number_does_not_inherit_a_free_spell():
    fleet = _agent_with(H(12, 11))
    t, now = _turns(fleet)
    t.tick()
    for now[0] in (30.0, 40.0):
        assert t.tick() == 0
    fleet.starts[12] = "reused"
    now[0] = 50.0
    assert t.tick() == 1 and fleet.prio[12] == BG


def test_turn_state_for_gone_pids_does_not_pile_up():
    fleet = _agent_with()
    t, now = _turns(fleet)
    for beat in range(40):
        pid = 100 + beat // 4
        fleet.procs = _agent_with(H(pid, 11)).procs
        fleet.starts[pid] = f"t{pid}"
        now[0] = beat * 10.0
        t.tick()
        assert len(t._free) <= 1 and set(t._since) == t.held_pids()
