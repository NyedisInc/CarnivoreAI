
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

SCRIPTS_PERF = Path(__file__).resolve().parents[2] / "scripts" / "perf"
if str(SCRIPTS_PERF) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_PERF))

import latency_harness  # noqa: E402
from latency_harness import exit_code, longest_gap_ms  # noqa: E402
from perf_client import proc_stat_seconds  # noqa: E402
from perf_stats import idle_cpu_percent, nearest_rank_percentile, parse_cputime  # noqa: E402


def test_percentiles_and_stall_math():
    samples = list(range(1, 101))
    assert nearest_rank_percentile(samples, 50) == 50
    assert nearest_rank_percentile(samples, 95) == 95
    assert nearest_rank_percentile(samples, 99) == 99
    assert longest_gap_ms([0.0, 0.01, 0.31, 0.32]) == pytest.approx(300.0)
    assert longest_gap_ms([1.0]) is None and longest_gap_ms([]) is None
    assert parse_cputime("1:02.50") == 62.5 and parse_cputime("1:00:01.00") == 3601.0
    assert proc_stat_seconds("7 (tmux: server) S 1 7 7 0 -1 4 9 9 9 9 150 50 3 4 20 0", 100) == 2.0
    assert idle_cpu_percent(10.0, 10.6, 60.0) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        idle_cpu_percent(5.0, 4.0, 60.0)


def test_exit_nonzero_when_nothing_was_measured():
    good = {"measured": 10}
    assert exit_code({"keystroke": good}, ["keystroke"]) == 0
    assert exit_code({}, ["keystroke"]) == 1
    assert exit_code({"keystroke": {"measured": 0}}, ["keystroke"]) == 1
    assert exit_code({"keystroke": {"error": "x", "measured": 5}}, ["keystroke"]) == 1
    assert exit_code({"keystroke": good}, ["keystroke", "burst"]) == 1
    assert exit_code({}, []) == 1


def _trap_run(monkeypatch, doc=None):
    calls = []

    def fake_run(args):
        calls.append(args)
        if doc is None:
            raise AssertionError("run_budget() must not start above the load limit")
        return doc

    monkeypatch.setattr(latency_harness, "run_budget", fake_run)
    return calls


@pytest.mark.parametrize("load", [9.0, 4.01, None])
def test_budget_mode_refuses_when_load_over_four(monkeypatch, capsys, load):
    calls = _trap_run(monkeypatch)
    monkeypatch.setattr(latency_harness, "read_loadavg_1m", lambda: load)
    assert latency_harness.main(["--budget"]) == 2
    out = capsys.readouterr().out
    assert "could not measure" in out and "pass" not in out.lower().replace("never a pass", "")
    assert calls == []


def test_budget_mode_load_boundary_and_after_check(monkeypatch, capsys):
    ok = {"revision": "x", "machine": "m", "selected": list(latency_harness.METRICS), "results": {}}
    _trap_run(monkeypatch, ok)
    monkeypatch.setattr(latency_harness, "read_loadavg_1m", lambda: 4.0)
    assert latency_harness.main(["--budget"]) == 1
    reads = iter([3.0, 9.0])
    monkeypatch.setattr(latency_harness, "read_loadavg_1m", lambda: next(reads))
    assert latency_harness.main(["--budget"]) == 2
    assert "tainted" in capsys.readouterr().out


def _res(p50=8.0, p95=16.0, gap=250.0, closes=0, boot=2.5, opened=1000.0, calls=70, cpu=3.0):
    return {"window": {"measured": 1, "api_calls": calls, "memory_mb": 150.0},
            "open": {"measured": 6, "missed": 0, "p50_ms": opened},
            "many": {"measured": 1, "cpu_percent": cpu, "memory_mb": 300.0},
            "keystroke": {"measured": 5, "p50_ms": p50, "p95_ms": p95},
            "burst": {"measured": 1, "longest_gap_ms": gap, "overflow_closes": closes},
            "boot": {"measured": 3, "health_median_s": boot}}


def test_budget_lines_pass_fail_and_never_pass_unmeasured():
    from perf_budget import budget_exit_code, budget_lines
    lines = budget_lines(_res())
    assert lines[0] == "echo p50: 8 ms <= 8 ms pass"
    assert [ln for ln in lines if ln.endswith("pass") or " pass (" in ln].__len__() == 8
    assert budget_exit_code(lines) == 1
    for worse in ({"opened": 1000.1}, {"calls": 71}, {"cpu": 3.1}):
        assert sum(" fail" in ln for ln in budget_lines(_res(**worse))) == 1, worse
    assert budget_lines(_res(p50=8.1))[0].endswith("fail")
    assert budget_lines(_res(gap=250.1))[2].split("(")[0].endswith("fail ")
    assert budget_lines(_res(gap=1.0, closes=1))[3].endswith("fail")
    assert budget_lines(_res(boot=2.6))[4].endswith("fail")
    lost = {**_res(p50=1.0, p95=2.0), "keystroke": {"measured": 499, "missed": 1, "p50_ms": 1.0, "p95_ms": 2.0}}
    assert [" fail (1 of 500 tries" in ln for ln in budget_lines(lost)][:3] == [True, True, False]
    empty = budget_lines({"keystroke": {"measured": 0}, "burst": {"error": "x", "measured": 3}})
    assert all("pass" not in ln.split(":", 1)[1].split("(")[0] for ln in empty)
    assert budget_exit_code(["a: 1 ms <= 8 ms pass", "b: tracked, no target, not measured"]) == 0


class _Viewer:

    def __init__(self, close_code: int) -> None:
        self.frames, self.close_code, self.resyncs, self.ws = [], None, 0, self
        self._code = close_code

    async def send(self, _data: bytes) -> None:
        pass

    async def wait_for(self, _needle: bytes, _timeout: float) -> bool:
        now = latency_harness.time.perf_counter()
        self.frames += [(now, 524288), (now + 0.007, 524288)]
        self.close_code = self._code
        return False

    async def close(self) -> None:
        pass


@pytest.mark.parametrize("code, says", [(1011, "1.0 of 50 MB, close code 1011"), (4429, "close code 4429, 20 overflow closes")])
def test_a_burst_that_never_arrived_whole_is_a_warning_not_a_fast_one(code, says):
    from version_budget import report

    async def reopen() -> _Viewer:
        return _Viewer(code)

    res = asyncio.run(latency_harness.measure_burst(_Viewer(code), latency_harness.BURST_BYTES, reopen))
    assert says in res["error"] and exit_code({"burst": res}, ["burst"]) == 1
    lines, rows = report("1.0.3", {**_res(), "burst": res}, [], 2.0, "model", "aaaa1111")
    told = [ln for ln in lines[2:] if "50 MB burst" in ln]
    assert len(told) == 2 and all("WARNING" in ln and says in ln for ln in told) and lines[0].startswith("2 warnings")
    assert not {"burst_stall", "burst_closes"} & {r.item for r in rows}
