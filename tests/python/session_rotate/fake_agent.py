
from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

state = Path(sys.argv[1])
(state / "conversation").write_text("conv-" + uuid.uuid4().hex[:8])


def conversation() -> str:
    return (state / "conversation").read_text()


def turn(seconds: float) -> None:
    (state / "busy").write_text("1")
    time.sleep(seconds)
    (state / "busy").unlink()


def draw_box() -> None:
    rule = "\u2500" * 40
    sys.stdout.write(f"{rule}\n\u276f \n{rule}\n\x1b[2A\x1b[3G")
    sys.stdout.flush()


draw_box()
for line in sys.stdin:
    sys.stdout.write("\x1b[2B")
    draw_box()
    line = line.strip()
    if not line:
        continue
    log = state / f"transcript-{conversation()}.log"
    with log.open("a") as handle:
        handle.write(line + "\n")
    if line.startswith("Write a handoff file at "):
        turn(0.3)
        target = Path(line.split("Write a handoff file at ", 1)[1].split(" so ", 1)[0])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "# Handoff\n\n"
            "## Goal\nProve the rotation on a real tmux pane with a full valid handoff above the minimum byte floor.\n\n"
            "## Current State\nFake agent is running on the isolated test socket and ready to accept /clear and the pointer prompt.\n"
        )
    elif line == "/clear":
        time.sleep(0.4)
        (state / "conversation").write_text("conv-" + uuid.uuid4().hex[:8])
    else:
        turn(0.3)
