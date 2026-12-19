
from __future__ import annotations

import os
import select
import shutil
import sys
import termios
import time
import tty

RULE = "─" * 40
HINT = '\x1b[2mTry "how do I log an error?"\x1b[0m'
PASTE_ON, PASTE_OFF = "\x1b[200~", "\x1b[201~"


def paint(history: list, box: str, tick: int, dialog: bool = False) -> None:
    if dialog:
        sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(history[-20:] + ["Do you want to proceed?", "1. Yes", "2. No"]))
        sys.stdout.flush()
        return
    rows = box.split("\n") if box else [HINT]
    body = [("❯ " if i == 0 else "  ") + row for i, row in enumerate(rows)]
    screen = history[-20:] + [f"working {tick}" if tick else "ready", RULE, *body, RULE, "footer"]
    screen = screen[-shutil.get_terminal_size().lines:]
    sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join(screen))
    sys.stdout.flush()


def main() -> None:
    spin = float(sys.argv[sys.argv.index("--spin") + 1]) if "--spin" in sys.argv else 0.0
    input_delay = float(sys.argv[sys.argv.index("--input-delay") + 1]) if "--input-delay" in sys.argv else 0.0
    log = sys.argv[sys.argv.index("--log") + 1] if "--log" in sys.argv else None
    dialog_after_paste, dialog = "--dialog-after-paste" in sys.argv, False
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    tty.setraw(fd)
    sys.stdout.write("\x1b[?2004h")
    history: list = []
    box, tick, spin_until, in_paste, pending = "", 0, 0.0, False, ""
    paint(history, box, tick)
    try:
        while True:
            ready, _, _ = select.select([fd], [], [], 0.05)
            if spin_until and time.monotonic() < spin_until:
                tick += 1
                paint(history, box, tick, dialog)
            elif spin_until:
                spin_until, tick = 0.0, 0
                paint(history, box, tick, dialog)
            if not ready:
                continue
            chunk = os.read(fd, 4096).decode("utf-8", "replace")
            if log:
                with open(log, "a", encoding="utf-8") as fh:
                    fh.write(repr(chunk) + "\n")
            if input_delay and not in_paste and PASTE_ON not in chunk and PASTE_OFF not in chunk:
                end = time.monotonic() + input_delay
                while time.monotonic() < end:
                    tick += 1
                    paint(history, box, tick, dialog)
                    time.sleep(0.05)
            pending += chunk
            while pending:
                if pending.startswith(PASTE_ON):
                    in_paste, pending = True, pending[len(PASTE_ON):]
                    continue
                if pending.startswith(PASTE_OFF):
                    in_paste, pending = False, pending[len(PASTE_OFF):]
                    spin_until = time.monotonic() + spin if spin else 0.0
                    dialog = dialog_after_paste
                    continue
                if pending.startswith("\x1b[") and len(pending) >= 3 and not in_paste:
                    pending = pending[3:]
                    continue
                ch, pending = pending[0], pending[1:]
                if in_paste or (ch.isprintable() and ch != "\x1b"):
                    box += "\n" if ch in "\r\n" and in_paste else ch
                elif ch == "\r":
                    history.append(f"SUBMITTED<{box}>")
                    box = ""
                elif ch == "\x03":
                    box = ""
                elif ch == "\x7f":
                    box = box[:-1]
            paint(history, box, tick, dialog)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


if __name__ == "__main__":
    main()
