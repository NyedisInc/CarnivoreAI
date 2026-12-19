
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping


class ReportRefused(RuntimeError):
    pass


def _inside(path: Path, root: Path) -> bool:
    path, root = path.expanduser().resolve(), root.expanduser().resolve()
    if not root.exists():
        return path == root or root in path.parents
    for candidate in (path, *path.parents):
        try:
            if candidate.exists() and os.path.samefile(candidate, root):
                return True
        except OSError:
            continue
    return False


def check_report_path(report: Path, protected: Mapping[str, Path]) -> None:
    for name, folder in protected.items():
        if _inside(report, folder):
            raise ReportRefused(f"the report path {report} is inside the {name} ({folder}); the tool writes nothing there. Choose a path outside the install.")


def check_scratch_path(scratch: Path, protected: Mapping[str, Path]) -> None:
    for name, folder in protected.items():
        if _inside(scratch, folder) or _inside(folder, scratch):
            raise ReportRefused(f"the scratch folder {scratch} overlaps the {name} ({folder}); the tool copies and restores into scratch. Choose an empty folder outside the install.")


def check_fresh_scratch(scratch: Path, reuse_copies: bool) -> None:
    if not reuse_copies and scratch.exists() and (not scratch.is_dir() or any(scratch.iterdir())):
        raise ReportRefused(f"the scratch folder {scratch} is not empty (an earlier run's files would be mistaken for this run's); give a new or empty folder, "
                            f"or pass --reuse-copies to continue the parts of one run. Nothing was changed.")
