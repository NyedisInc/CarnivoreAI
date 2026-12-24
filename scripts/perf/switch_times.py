
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
EVENT = "switch_timing"
STEPS = ("details_ms", "box_ms", "socket_ms", "screen_ms", "history_ms", "first_pane_ms", "last_pane_ms",
         "open_ms", "list_ms", "live_ms")

Record = Dict[str, Any]


def default_log() -> Path:
    sys.path.insert(0, str(REPO_ROOT))
    from src.core.server_log.locate import default_log_path

    return default_log_path()


def log_files(log: Path) -> List[Path]:
    rotated = [p for p in log.parent.glob(f"{log.name}.*") if p.suffix[1:].isdigit()]
    return [*sorted(rotated, key=lambda p: -int(p.suffix[1:])), *([log] if log.is_file() else [])]


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()


def read_records(files: Iterable[Path], since: Optional[datetime], until: Optional[datetime]) -> Iterator[Record]:
    needle = EVENT.encode()
    for path in files:
        with path.open("rb") as handle:
            for line in handle:
                if needle not in line:
                    continue
                try:
                    record = json.loads(line)
                    if not isinstance(record, dict) or record.get("event") != EVENT:
                        continue
                    at = moment(record["timestamp"])
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                if (since is None or at >= since) and (until is None or at < until):
                    yield record


def percentile(ordered: List[int], share: float) -> int:
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def slowest_step(medians: Dict[str, int]) -> Tuple[int, str]:
    ordered = sorted(medians.items(), key=lambda item: item[1])
    return max((at - before, step) for (step, at), before in zip(ordered, [0, *(at for _, at in ordered)]))


def report(records: Iterable[Record]) -> str:
    groups: Dict[Tuple[str, str], List[Record]] = defaultdict(list)
    hidden = 0
    for record in records:
        if record.get("hidden"):
            hidden += 1
        else:
            groups[(str(record.get("what")), str(record.get("how")))].append(record)
    out: List[str] = []
    for (what, how), rows in sorted(groups.items()):
        whole = [r for r in rows if not r.get("abandoned")]
        notes = [f"{len(whole)} finished", f"{len(rows) - len(whole)} abandoned",
                 f"{sum(1 for r in whole if r.get('remote'))} on another computer"]
        if what == "agent":
            notes.append(f"{sum(1 for r in whole if r.get('history') == 'gave_up')} without old lines")
        if what == "layout":
            notes.append(f"{sum(r.get('reused', 0) for r in whole)} of {sum(r.get('panes', 0) for r in whole)} panes still alive")
        out.append(f"{what}, {how}: {', '.join(notes)}")
        times = {step: sorted(r[step] for r in whole if isinstance(r.get(step), int)) for step in STEPS}
        times = {step: values for step, values in times.items() if values}
        if times:
            out.append(f"  {'step':<14}{'count':>7}{'median':>9}{'p95':>9}{'worst':>9}")
            for step, values in times.items():
                out.append(f"  {step:<14}{len(values):>7}{percentile(values, 0.5):>9}{percentile(values, 0.95):>9}{values[-1]:>9}")
            wait, step = slowest_step({step: percentile(values, 0.5) for step, values in times.items()})
            out.append(f"  slowest step: {step}, {wait} ms after the step before it")
        out.append("")
    out.append(f"{sum(len(rows) for rows in groups.values())} switches, {hidden} more left out (page hidden)")
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="How long the owner's own switches took, from the server log.")
    parser.add_argument("log", nargs="?", type=Path, help="the server log (default: the running app's)")
    parser.add_argument("--since", type=moment, help="ISO time: leave out anything earlier")
    parser.add_argument("--until", type=moment, help="ISO time: leave out this moment and later")
    args = parser.parse_args(argv)
    log = args.log or default_log()
    files = log_files(log)
    if not files:
        print(f"no log at {log}", file=sys.stderr)
        return 2
    print(report(read_records(files, args.since, args.until)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
