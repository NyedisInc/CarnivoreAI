#!/usr/bin/env python3
"""Did this version get slower or heavier? Measured once per version bump; it only ever warns (ruled 2026-12-22, P11 b).

`scripts/release/bump.sh` runs this after every other step is green. It waits a while for a quiet computer, takes every
number `perf_budget.ITEMS` names on isolated servers of its own (never the live app, never the ``cloude`` socket), and
writes two files next to each other: ``<out>.txt``, the report in plain words, and ``<out>.tsv``, this version's lines
for docs/perf-versions.tsv, the file that keeps the numbers of every version. Numbers are only ever compared with an
earlier version's from the same computer.

Exit code: 0 measured (warnings are in the report), 2 not measured (a busy computer, a broken or too slow run). The first
line of the report says which. Nothing here can stop a bump.

Example, by hand on a busy computer (the numbers are not comparable and say so):
    venv/bin/python3 scripts/perf/version_budget.py 1.16.14 --out /tmp/speed --max-load 200
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import signal
import sys
import time
from dataclasses import astuple, dataclass
from datetime import date
from pathlib import Path
from typing import Optional, Sequence

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
for folder in (REPO_ROOT, HERE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import latency_harness  # noqa: E402
import perf_env  # noqa: E402
from perf_budget import BUDGET_MAX_LOAD_1M, ITEMS, MAX_GROWTH_PERCENT, UNMEASURED, Item, amount  # noqa: E402

HISTORY = REPO_ROOT / "docs" / "perf-versions.tsv"
LOAD_WAIT_S, TOTAL_S = 300, 540
AGAIN_S = 5


@dataclass(frozen=True)
class Row:

    version: str
    item: str
    value: str
    unit: str
    load: str
    model: str
    computer: str
    day: str


class TooSlow(BaseException):
    pass


def read_history(text: str) -> list[Row]:
    rows = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if len(cells) != 8:
            raise ValueError(f"line {number} has {len(cells)} columns, not 8")
        float(cells[2])
        rows.append(Row(*cells))
    return rows


def previous(history: Sequence[Row], item: Item, version: str, computer: str) -> Optional[Row]:
    return next((r for r in reversed(history) if r.item == item.key and r.computer == computer and r.version != version), None)


def judge(item: Item, value: float, before: Optional[Row], failed: str = "", slowest: Optional[float] = None) -> tuple[Optional[str], str]:
    old = float(before.value) if before else None
    change = f", {(value - old) / old * 100:+.0f}%" if old else ""
    told = f"{before.version} had {amount(old, item.unit)}{change}" if before else "no earlier version measured on this computer"
    said, wrong = f"{item.name}: {amount(value, item.unit)}", None
    if slowest is not None:
        said += f", slowest {amount(slowest, item.unit)}"
    if item.budget is not None:
        over = amount(value - item.budget, item.unit)
        said += f", {over} over the budget of {amount(item.budget, item.unit)}" if value > item.budget else f", budget {amount(item.budget, item.unit)}"
        wrong = f"{item.name} {over} over budget" if value > item.budget else None
    elif item.may_grow and old and value > old * (1 + MAX_GROWTH_PERCENT / 100):
        said += f", up more than {MAX_GROWTH_PERCENT:g}%"
        wrong = f"{item.name} up {(value - old) / old * 100:.0f}% on {before.version}"
    if failed:
        said += f", but {failed}"
        wrong = f"{wrong}, {failed}" if wrong else f"{item.name}: {failed}"
    return wrong, f"  {'WARNING' if wrong else 'ok' if item.budget is not None or (item.may_grow and old) else 'noted':<8} {said} ({told}){item.note}"


def report(version: str, results: dict, history: Sequence[Row], load: float, model: str, computer: str) -> tuple[list[str], list[Row]]:
    wrong, body, rows, missing = [], [], [], []
    for item in ITEMS:
        value, failed = item.read(results), item.failed_tries(results)
        if value is None:
            why = item.why_missing(results)
            if failed:
                wrong.append(f"{item.name}: {why}")
            else:
                missing.append(item.name)
            body.append(f"  {'WARNING' if failed else '?':<8} {item.name}: not measured ({why})")
            continue
        bad, line = judge(item, value, previous(history, item, version, computer), failed,
                          (results.get(item.metric) or {}).get("max_ms") if item.field == "p50_ms" else None)
        wrong += [bad] if bad else []
        body.append(line)
        rows.append(Row(version, item.key, f"{value:.6g}", item.unit, f"{load:.2f}", model, computer, date.today().isoformat()))
    body += [f"  {'?':<8} {name}: not measured ({why})" for name, why in UNMEASURED]
    if not rows and not wrong:
        return [f"not measured, every step failed (load {load:.1f})", *body], rows
    verdict = f"{len(wrong)} warning{'' if len(wrong) == 1 else 's'}: {'; '.join(wrong)}" if wrong else "nothing over budget"
    if load > BUDGET_MAX_LOAD_1M:
        verdict += f"; taken at load {load:.1f}, over the {BUDGET_MAX_LOAD_1M:g} the budgets are set for, so not comparable"
    return [verdict + (f"; not measured: {', '.join(missing)}" if missing else ""), f"  {version} on {model}, load {load:.1f}", *body], rows


def this_computer() -> tuple[str, str]:
    from src.core.hosts.machine_identity import ioreg_platform_uuid
    from src.core.pack.machines.snapshot import read_specs
    specs = read_specs()
    model = " ".join(part for part in (specs["model"], specs["chip"]) if part) or platform.machine()
    linux_id = Path("/etc/machine-id")
    uid = ioreg_platform_uuid() or (linux_id.read_text().strip() if linux_id.exists() else platform.node())
    return " ".join(model.split()), hashlib.sha256(uid.encode()).hexdigest()[:8]


def wait_for_quiet(max_load: float, seconds: float, poll_s: float = 10.0) -> Optional[float]:
    deadline = time.monotonic() + seconds
    while True:
        load = latency_harness.read_loadavg_1m()
        if load is None or load <= max_load or time.monotonic() >= deadline:
            return load
        left = deadline - time.monotonic()
        print(f"load {load:.1f}, waiting for {max_load:g} or lower ({left:.0f} s left)", flush=True)
        time.sleep(max(0.0, min(poll_s, left)))


def measure(args: argparse.Namespace) -> tuple[list[str], list[Row]]:
    def busy(load: Optional[float]) -> Optional[str]:
        return "not measured, load unreadable" if load is None else f"not measured, load {load:.1f}" if load > args.max_load else None

    before = wait_for_quiet(args.max_load, args.load_wait)
    if busy(before):
        return [f"{busy(before)} (still over {args.max_load:g} after {args.load_wait:g} s)"], []
    started = time.monotonic()
    doc = latency_harness.run_budget(latency_harness.parser().parse_args(["--budget"]))
    after = latency_harness.read_loadavg_1m()
    doc["loadavg_1m_before"], doc["loadavg_1m_after"], doc["took_s"] = before, after, round(time.monotonic() - started, 1)
    Path(f"{args.out}.json").write_text(json.dumps(doc, indent=1))
    if busy(after):
        return [f"{busy(after)} (it rose while measuring)"], []
    history, trouble = [], []
    try:
        history = read_history(Path(args.history).read_text())
    except (OSError, ValueError) as exc:
        trouble = [f"  the numbers of earlier versions could not be read, so nothing is compared: {exc}"]
    lines, rows = report(args.version, doc["results"], history, max(before, after), *this_computer())
    return lines + trouble, rows


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("version", help="the version being measured, X.Y.Z")
    ap.add_argument("--out", required=True, help="path without ending: .txt, .tsv and .json are written")
    ap.add_argument("--history", default=str(HISTORY), help="the numbers of earlier versions")
    ap.add_argument("--max-load", type=float, default=BUDGET_MAX_LOAD_1M, help="by hand only: measure at a higher load, marked as not comparable")
    ap.add_argument("--load-wait", type=float, default=LOAD_WAIT_S, help="seconds to wait for a quiet computer")
    ap.add_argument("--total", type=int, default=TOTAL_S, help="seconds for everything, the waiting included")
    args = ap.parse_args(argv)

    stopped: list[str] = []

    def out_of_time(signum: int, _frame: object) -> None:
        signal.signal(signal.SIGTERM, lambda *_: None)
        stopped.append(f"not finished after {args.total} s" if signum == signal.SIGALRM else "stopped from outside")
        for server in list(perf_env.RUNNING):
            server.stop()
        signal.alarm(AGAIN_S)
        raise TooSlow(stopped[0])

    signal.signal(signal.SIGALRM, out_of_time)
    signal.signal(signal.SIGTERM, out_of_time)
    signal.alarm(args.total)
    try:
        lines, rows = measure(args)
        if stopped:
            raise TooSlow(stopped[0])
    except (Exception, TooSlow) as exc:  # noqa: BLE001
        lines, rows = [f"not measured, {type(exc).__name__}: {(str(exc).strip().splitlines() or [''])[0][:200]}"], []
    signal.alarm(0)
    Path(f"{args.out}.tsv").write_text("".join("\t".join(astuple(r)) + "\n" for r in rows))
    Path(f"{args.out}.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if rows else 2


if __name__ == "__main__":
    sys.exit(main())
