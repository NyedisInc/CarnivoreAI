
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from src.plugins.save.offload.e2e import guards, mirror, runner
from src.plugins.save.vault import location
from src.plugins.sdk import state_lookup


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="End-to-end report of offloaded conversations.")
    parser.add_argument("--scratch", type=Path, default=None, help="database copies and sample restores go here (required unless --merge)")
    parser.add_argument("--report", type=Path, required=True, help="the JSON report to write")
    parser.add_argument("--state", type=Path, default=None, help="state directory, read only (default: this install's)")
    parser.add_argument("--vault", type=Path, default=None, help="vault root (default: this install's configured vault)")
    parser.add_argument("--mirror", type=Path, default=mirror.DEFAULT_MIRROR)
    parser.add_argument("--sample", type=int, default=runner.SAMPLE_DEFAULT)
    parser.add_argument("--seed", type=int, default=runner.SEED_DEFAULT)
    parser.add_argument("--mirror-shallow", action="store_true", help="check mirror chunk presence and size only, no decompress")
    parser.add_argument("--slice", type=int, nargs=2, metavar=("MOD", "REM"), default=None, help="check only this part of the rows")
    parser.add_argument("--reuse-copies", action="store_true", help="check the database copies an earlier part left in --scratch")
    parser.add_argument("--merge", type=Path, nargs="+", default=None, help="join these part reports into --report; runs nothing")
    return parser.parse_args(argv)


def _finish(report: dict, path: Path) -> int:
    runner.write_report(report, path)
    print(json.dumps({"overall": report["overall"], "conversations": report["conversations"], "totals": report["totals"]}))
    return runner.exit_code(report)


def _load_part(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise runner.MergeRefused(f"cannot read part {path}: {type(exc).__name__}") from exc


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    state = args.state or state_lookup.default_state_dir()
    vault = args.vault or location.resolve_root(state)
    try:
        if args.merge:
            guards.check_report_path(args.report, {"state folder": state, "vault": vault, "mirror": args.mirror})
            report = runner.merge_reports([_load_part(p) for p in args.merge])
            return _finish(report, args.report)
        if args.scratch is None:
            print("--scratch is required to run the checks", file=sys.stderr)
            return 2
        opts = runner.Options(vault=vault, state=state, scratch=args.scratch, report=args.report, mirror=args.mirror, sample=args.sample,
                              seed=args.seed, mirror_deep=not args.mirror_shallow, slice=tuple(args.slice) if args.slice else None,
                              reuse_copies=args.reuse_copies)
        report = runner.run(opts, note=lambda msg: print(msg, file=sys.stderr))
    except (guards.ReportRefused, runner.MergeRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except runner.LedgerNotRead as exc:
        print(f"cannot read the offload ledger: {exc}", file=sys.stderr)
        return 2
    return _finish(report, args.report)
