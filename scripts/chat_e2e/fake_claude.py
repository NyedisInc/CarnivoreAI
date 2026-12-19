#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import select
import signal
import shutil
import subprocess
import sys
import termios
import time
import tty
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_agents import AgentFiles  # noqa: E402
from fake_dialogs import AskDialog, PermissionDialog, PlanDialog, wrap_lines  # noqa: E402

VERSION = "2.1.283"
RULE = "─" * 60
MARK = "❯"
PASTE_ON, PASTE_OFF = "\x1b[200~", "\x1b[201~"
FOREIGN_ESCAPES = re.compile(r"\x1b(?!\[20[01]~)(?:\[[0-9;?<>=]*[ -/]*[@-~]|O[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|(?!\[))")
TICK_S = 0.1


def derived_from_header(new_conv: str, old_conv: str) -> List[Dict[str, Any]]:
    return [{"type": "mode", "mode": "normal"},
            {"type": "derived-from", "v": 1, "sessionId": new_conv,
             "sessions": [{"type": "claude_code_session", "id": old_conv, "via": "clear"}]}]


def now_iso(offset: float = 0.0) -> str:
    return datetime.fromtimestamp(time.time() + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Pane:

    def __init__(self) -> None:
        tmux = shutil.which("tmux") or "/opt/homebrew/bin/tmux"
        out = subprocess.run([tmux, "display-message", "-p", "-t", os.environ["TMUX_PANE"],
                              "#{session_name}|#{session_created}|#{pane_id}|#{window_id}"],
                             capture_output=True, text=True, timeout=10, check=True).stdout.strip()
        self.name, created, self.pane_id, self.window_id = out.split("|")
        self.created = int(created)


class Standin:

    def __init__(self, args: argparse.Namespace) -> None:
        self.home = Path(os.environ["HOME"])
        self.cwd = os.path.realpath(os.getcwd())
        self.pane = Pane()
        self.delay = args.delay
        self.conv = args.resume or str(uuid.uuid4())
        self.box = ""
        self.said: List[str] = []
        self.repaint = False
        self.status = "idle"
        self.dialog = False
        self.mystery = False
        self.dlg: Optional[Any] = None
        self.dlg_call = ""
        self.reply_due: Optional[float] = None
        self.turn: Optional[str] = None
        self.queue: List[str] = []
        self.counter = 0
        self.agents = AgentFiles(self)
        self.clock = 0.0
        self.last_uuid: Optional[str] = None
        self.ctl = self.home / ".fake-claude" / f"{self.pane.name}.cmd"
        self.ctl.parent.mkdir(parents=True, exist_ok=True)
        self.ctl.write_text("")
        self.keylog = self.home / ".fake-claude" / f"{self.pane.name}.keys"
        self.registry = self.home / ".claude" / "sessions" / f"{os.getpid()}.json"
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        self.started = int(time.time() * 1000)
        self.proc_start = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(os.getpid())], capture_output=True, text=True,
                                         env={"LC_ALL": "C"}, timeout=10).stdout.strip()
        self.marker = subprocess.Popen(["claude", "2592000"], executable="/bin/sleep")
        for i in range(args.seed):
            self.write_turn(f"seed question {i + 1}", f"seed answer {i + 1}")
        self.publish()


    def transcript(self) -> Path:
        return self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", self.cwd) / f"{self.conv}.jsonl"

    def append(self, stamp: Optional[float] = None, **record: Any) -> None:
        path = self.transcript()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.counter += 1
        self.clock = max(time.time(), self.clock + 0.002)
        full = {"parentUuid": self.last_uuid, "isSidechain": False, "uuid": f"{self.conv[:8]}-{self.counter:05d}", "sessionId": self.conv,
                "cwd": self.cwd, "version": VERSION, "timestamp": now_iso((self.clock if stamp is None else stamp) - time.time()), **record}
        self.last_uuid = full["uuid"]
        with path.open("ab") as handle:
            handle.write(json.dumps(full).encode() + b"\n")

    def write_header(self, records: List[Dict[str, Any]]) -> None:
        path = self.transcript()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as handle:
            for record in records:
                handle.write(json.dumps(record).encode() + b"\n")

    def prompt(self, text: str, queued: bool = False) -> None:
        if queued:
            self.append(type="queue-operation", operation="dequeue")
            self.append(type="attachment", attachment={"type": "queued_command", "prompt": text, "commandMode": "prompt"})
        else:
            self.append(type="user", message={"role": "user", "content": text}, origin={"kind": "human"}, promptSource="typed")

    def reply(self, text: str, stop: str = "end_turn") -> None:
        self.counter += 1
        self.append(type="assistant", message={"id": f"msg_{self.conv[:6]}{self.counter}", "role": "assistant", "model": "stand-in",
                                               "stop_reason": stop, "content": [{"type": "text", "text": text}]})
        if stop == "end_turn":
            self.append(type="system", subtype="turn_duration", isMeta=False, durationMs=1000)

    def write_turn(self, question: str, answer: str) -> None:
        self.prompt(question)
        self.reply(answer)

    def publish(self) -> None:
        millis = int(time.time() * 1000)
        record: Dict[str, Any] = {
            "pid": os.getpid(), "sessionId": self.conv, "cwd": self.cwd, "startedAt": self.started, "procStart": self.proc_start, "version": VERSION, "kind": "interactive",
            "entrypoint": "cli", "tmux": f"{self.pane.name}:{self.pane.window_id}.{self.pane.pane_id}", "status": self.status,
            "updatedAt": millis, "statusUpdatedAt": millis,
        }
        if self.dialog:
            record["waitingFor"] = "permission prompt"
        with open(self.registry, "a+") as handle:
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(record))


    def draw(self) -> None:
        cols = shutil.get_terminal_size().columns
        rule = RULE[:cols]
        out = ["\x1b[2J\x1b[H", f"\x1b[1mClaude Code\x1b[0m v{VERSION}  (stand-in)\r\n", f"  {self.cwd}\r\n\r\n"]
        out += [f"{line}\r\n" for line in self.said[-20:]]
        if self.dialog and self.mystery:
            out = ["\x1b[2J\x1b[H"]
        elif self.dlg is not None:
            out += [f"{line}\r\n" for line in wrap_lines(self.dlg.lines(), cols)]
        elif self.dialog:
            out += ["\x1b[1mBash command\x1b[0m\r\n", "  echo hello\r\n", "Do you want to proceed?\r\n", f" {MARK} 1. Yes\r\n", "   2. No\r\n",
                    "Esc to cancel\r\n"]
        else:
            out += [rule + "\r\n"]
            rows = self.box.split("\n") if self.box else [""]
            for at, row in enumerate(rows):
                lead = f"{MARK} " if at == 0 else "  "
                hint = '\x1b[2mTry "fix the failing test"\x1b[0m' if not self.box and self.counter == 0 else ""
                out.append(f"{lead}{row}{hint}\r\n")
            out += [rule + "\r\n", f"  {'esc to interrupt' if self.status == 'busy' else '? for shortcuts'}\r\n"]
        sys.stdout.write("".join(out))
        sys.stdout.flush()


    def submit(self) -> None:
        text, self.box = self.box.strip(), ""
        if not text:
            return
        if text == "/clear":
            old = self.conv
            self.conv, self.last_uuid, self.counter = str(uuid.uuid4()), None, 0
            self.write_header(derived_from_header(self.conv, old))
            self.append(type="user", isMeta=True, message={"role": "user", "content": "<command-name>/clear</command-name><command-message>clear</command-message>"})
            self.append(type="user", message={"role": "user", "content": "<local-command-stdout></local-command-stdout>"})
            self.publish()
        elif self.status == "busy":
            self.queue.append(text)
            self.append(type="queue-operation", operation="enqueue", content=text)
        else:
            self.begin(text)

    def begin(self, text: str, queued: bool = False) -> None:
        self.prompt(text, queued)
        self.turn = text
        self.status = "busy"
        self.reply_due = time.time() + self.delay
        self.publish()

    def finish(self) -> None:
        self.reply(f"echo: {self.turn}")
        self.turn, self.reply_due = None, None
        self.status = "idle"
        self.publish()
        if self.queue:
            self.begin(self.queue.pop(0), queued=True)

    def open_dialog(self) -> None:
        self.append(type="assistant", message={"id": f"msg_tool{self.counter}", "role": "assistant", "model": "stand-in", "stop_reason": "tool_use",
                                               "content": [{"type": "tool_use", "id": f"toolu_{self.counter}", "name": "Bash", "input": {"command": "echo hello"}}]})
        self.dialog, self.status = True, "waiting"
        self.publish()

    def open_real(self, kind: str, spec: Any, written_first: bool = False) -> None:
        self.counter += 1
        self.dlg_msg, self.dlg_call, self.dlg_kind = f"msg_dlg{self.counter}", f"toolu_dlg{self.counter}", kind
        self.dlg_tool = {"ask": lambda: ("AskUserQuestion", {"questions": spec}), "perm": lambda: ("Bash", {"command": spec, "description": "run the demo command"}),
                         "plan": lambda: ("ExitPlanMode", {"plan": "\n".join(spec)})}[kind]()
        self.dlg = {"ask": AskDialog, "perm": PermissionDialog, "plan": PlanDialog}[kind](spec)
        if written_first:
            self.write_dialog_call()
        self.dlg_opened = time.time()
        self.dialog, self.status, self.repaint = True, "waiting", True
        self.publish()

    def write_dialog_call(self) -> None:
        text = {"ask": "I need a decision from you before I go on.", "perm": "I will run one command to check this.", "plan": "I have a plan; it needs your yes."}[self.dlg_kind]
        late = self.dlg_opened if getattr(self, "dlg_late", False) else None
        self.append(stamp=late, type="assistant", message={"id": self.dlg_msg, "role": "assistant", "model": "stand-in", "stop_reason": None, "content": [{"type": "text", "text": text}]})
        self.append(stamp=None if late is None else late + 0.002, type="assistant", message={"id": self.dlg_msg, "role": "assistant", "model": "stand-in", "stop_reason": "tool_use",
                                               "content": [{"type": "tool_use", "id": self.dlg_call, "name": self.dlg_tool[0], "input": self.dlg_tool[1]}]})
        self.dlg_written = True

    def dialog_keys(self, data: str) -> None:
        names = {"\x1b[A": "up", "\x1b[B": "down", "\x1b[C": "right", "\x1b[D": "left", " ": "space", "\r": "enter", "\n": "enter", "\x1b": "esc", "\x7f": "backspace"}
        data = re.sub(r"\x1b\[(?![ABCD])[0-9;?<>=]*[ -/]*[@-~]", "", data)
        for token in re.findall(r"\x1b\[[ABCD]|\x1b|.", data, re.S):
            result = self.dlg.key(names.get(token, f"text:{token}"))
            self.repaint = True
            if result is not None:
                if not getattr(self, "dlg_written", False):
                    self.dlg_late = True
                    self.write_dialog_call()
                    self.dlg_late = False
                answer = json.dumps(result.get("answers", result), sort_keys=True, default=sorted)
                by_text = self.answers_by_question(result)
                said = ", ".join(f'"{q}"="{a}"' for q, a in by_text.items())
                record: Dict[str, Any] = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": self.dlg_call, "content": f"User has answered your questions: {said}. You can now continue with the user's answers in mind." if by_text else answer}]}}
                if by_text:
                    record["toolUseResult"] = {"questions": self.dlg.questions, "answers": by_text}
                self.append(**record)
                self.reply(f"got it: {answer}")
                self.dlg, self.dialog, self.status, self.dlg_written = None, False, "idle", False
                self.publish()
                return

    def answers_by_question(self, result: Dict[str, Any]) -> Dict[str, str]:
        asked = {q["header"]: q["question"] for q in getattr(self.dlg, "questions", [])}
        given = result.get("answers")
        if not isinstance(given, dict):
            return {}
        return {asked.get(head, head): ", ".join(sorted(a)) if isinstance(a, (set, list)) else str(a) for head, a in given.items()}

    def close_dialog(self) -> None:
        self.append(type="user", message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"toolu_{self.counter}", "content": "hello"}]})
        self.reply("done")
        self.dialog, self.mystery, self.status = False, False, "idle"
        self.publish()

    def copy_conversation(self) -> None:
        old_path, old = self.transcript(), self.conv
        self.conv, self.last_uuid, self.counter = str(uuid.uuid4()), None, 0
        for line in old_path.read_text().splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if "uuid" not in record:
                continue
            source = record["uuid"]
            self.counter += 1
            record.update(sessionId=self.conv, uuid=f"{self.conv[:8]}-{self.counter:05d}", parentUuid=self.last_uuid,
                          forkedFrom={"sessionId": old, "messageUuid": source})
            self.last_uuid = record["uuid"]
            with self.transcript().open("ab") as handle:
                handle.write(json.dumps(record).encode() + b"\n")
        self.publish()

    def command(self, line: str) -> None:
        word, _, rest = line.strip().partition(" ")
        if word == "delay":
            self.delay = float(rest)
        elif word == "say":
            self.said.append(rest)
            self.repaint = True
        elif word == "dialog":
            self.open_dialog()
        elif word == "mystery":
            self.mystery = True
            self.open_dialog()
        elif word.removesuffix("_first") in ("ask", "perm", "plan"):
            kind = word.removesuffix("_first")
            self.open_real(kind, json.loads(rest) if kind == "ask" else rest.split("|") if kind == "plan" else rest, written_first=word.endswith("_first"))
        elif word == "agent":
            self.agents.command(rest)
        elif word == "copy":
            self.copy_conversation()
        elif word == "die":
            os._exit(137)

    def key(self, data: str) -> None:
        with self.keylog.open("a") as handle:
            handle.write(json.dumps(data) + "\n")
        if self.dlg is not None:
            self.dialog_keys(data)
            return
        data = FOREIGN_ESCAPES.sub("", data)
        pasting = False
        data = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", data)
        for token in re.split(r"(\x1b\[200~|\x1b\[201~|\x1b\[[0-9;?<>=]*[ -/]*[@-~]|\r|\n|\x7f)", data):
            if token not in (PASTE_ON, PASTE_OFF):
                token = token.replace("\x1b", "") if not token.startswith("\x1b[") else ""
            if token == PASTE_ON:
                pasting = True
            elif token == PASTE_OFF:
                pasting = False
            elif token == "\n" or (token == "\r" and pasting):
                self.box += "\n"
            elif token == "\r":
                self.dialog_or_submit()
            elif token == "\x7f":
                self.box = self.box[:-1]
            elif token and not self.dialog:
                self.box += token
            elif token in ("1", "y") and self.dialog:
                self.close_dialog()

    def dialog_or_submit(self) -> None:
        if self.dialog:
            self.close_dialog()
        else:
            self.submit()

    def run(self) -> None:
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        tty.setraw(fd)
        sys.stdout.write("\x1b[?2004h")
        shown = None
        signal.signal(signal.SIGWINCH, lambda *_: setattr(self, "repaint", True))
        try:
            while True:
                if self.repaint:
                    shown, self.repaint = None, False
                if (self.box, self.status, self.dialog) != shown:
                    shown = (self.box, self.status, self.dialog)
                    self.draw()
                ready, _, _ = select.select([fd], [], [], TICK_S)
                if ready:
                    self.key(os.read(fd, 65536).decode("utf-8", errors="replace"))
                for line in self.ctl.read_text().splitlines():
                    self.command(line)
                if self.ctl.stat().st_size:
                    self.ctl.write_text("")
                if self.reply_due is not None and time.time() >= self.reply_due and not self.dialog:
                    self.finish()
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            self.registry.unlink(missing_ok=True)
            self.marker.terminate()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--delay", type=float, default=1.5)
    args, _ = parser.parse_known_args()
    options = Path(os.getcwd()) / ".fake-claude.json"
    if options.exists():
        for key, value in json.loads(options.read_text()).items():
            setattr(args, key, value)
    Standin(args).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
