
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Optional, Sequence

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        cli = importlib.import_module("src.plugins.save.offload.e2e.cli")
    except ModuleNotFoundError:
        print("save plugin is not installed", file=sys.stderr)
        return 2
    return int(cli.main(argv))


if __name__ == "__main__":
    sys.exit(main())
