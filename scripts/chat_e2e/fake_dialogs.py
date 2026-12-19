from __future__ import annotations

import textwrap
from typing import Any, Dict, List, Optional

RULE = "─" * 100
MARK = "❯"


def wrap_lines(lines: List[str], width: int) -> List[str]:
    out: List[str] = []
    for line in lines:
        if line.startswith(RULE[:10]):
            out.append(line[:width])
        elif len(line) <= width:
            out.append(line)
        else:
            lead = line[: len(line) - len(line.lstrip(" "))]
            out += textwrap.wrap(line, width, subsequent_indent=lead + ("  " if lead.strip() == "" and len(lead) > 4 else ""), break_long_words=False) or [line]
    return out


class AskDialog:

    def __init__(self, questions: List[Dict[str, Any]]) -> None:
        self.questions = questions
        self.at = 0
        self.row = 0
        self.picked: List[Optional[Any]] = [None] * len(questions)
        self.typed = ""

    def _tabs(self) -> str:
        if len(self.questions) == 1:
            return f"  Ask · {self.questions[0]['header']}"
        marks = [f"{q['header']}{' ✔' if self.picked[i] else ''}" for i, q in enumerate(self.questions)]
        return "  Ask  " + "   ".join(marks) + "   Submit"

    def _question(self) -> List[str]:
        q = self.questions[self.at]
        multi = bool(q.get("multiSelect"))
        out = [self._tabs(), "", f"  {q['question']}{' Select all that apply.' if multi else ''}"]
        for i, opt in enumerate(q["options"]):
            lead = f"{MARK} " if i == self.row else "  "
            box = (f"[{'✔' if opt['label'] in (self.picked[self.at] or set()) else ' '}] ") if multi else ""
            out += [f"  {lead}{i + 1}. {box}{opt['label']}", f"       {'    ' if multi else ''}{opt['description']}"]
        last = len(q["options"])
        free = self.typed or "Type something else"
        out.append(f"  {MARK if self.row == last else ' '} {last + 1}. {'[ ] ' if multi else ''}{free}")
        if multi:
            out.append(f"  {MARK if self.row == last + 1 else ' '}    Next")
        return out + ["", self._footer(multi, last)]

    def _footer(self, multi: bool, last: int) -> str:
        on_free = self.row == last
        lone = len(self.questions) == 1
        if multi:
            return "  ↑/↓ to navigate · Enter to confirm · esc to cancel" if self.row == last + 1 else "  ↑/↓ to navigate · ←/→ to switch · space to toggle · esc to cancel"
        if on_free:
            return "  ↑/↓ to navigate · enter to submit · ctrl+g to edit in Vim · esc to cancel"
        return "  ↑/↓ to navigate · enter to select · esc to cancel" if lone else "  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel"

    def _submit(self) -> List[str]:
        out = [self._tabs(), ""]
        pad = max(len(q["header"]) for q in self.questions) + 3
        for i, q in enumerate(self.questions):
            got = self.picked[i]
            out.append(f"  {(q['header'] + ':').ljust(pad)}{', '.join(sorted(got)) if isinstance(got, set) else (got or '')}")
        out += ["", f"  {MARK if self.row == 0 else ' '} 1. Submit answers", f"  {MARK if self.row == 1 else ' '} 2. Cancel", "",
                "  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel"]
        return out

    def lines(self) -> List[str]:
        return [RULE] + (self._submit() if self.at == len(self.questions) else self._question())

    def key(self, name: str) -> Optional[Dict[str, Any]]:
        rows = 2 if self.at == len(self.questions) else len(self.questions[self.at]["options"]) + (2 if self.questions[self.at].get("multiSelect") else 1)
        if name.startswith("text:") or name == "backspace":
            self._press(name) if self.at < len(self.questions) else None
        elif name == "up":
            self.row = max(0, self.row - 1)
        elif name == "down":
            self.row = min(rows - 1, self.row + 1)
        elif name == "esc":
            return {"cancelled": True}
        elif name in ("left", "right"):
            self.at = max(0, min(len(self.questions), self.at + (1 if name == "right" else -1)))
            self.row, self.typed = 0, ""
        elif self.at == len(self.questions):
            if name == "enter":
                return {"cancelled": True} if self.row == 1 else {"answers": {q["header"]: self.picked[i] for i, q in enumerate(self.questions)}}
        else:
            self._press(name)
            if len(self.questions) == 1 and self.at == 1:
                return {"answers": {self.questions[0]["header"]: self.picked[0]}}
        return None

    def _press(self, name: str) -> None:
        q = self.questions[self.at]
        multi, count = bool(q.get("multiSelect")), len(q["options"])
        on_free = self.row == count
        if on_free and (name.startswith("text:") or name in ("space", "backspace")):
            self.typed = self.typed[:-1] if name == "backspace" else self.typed + (" " if name == "space" else name[5:])
        elif multi and name == "space" and self.row < count:
            chosen = set(self.picked[self.at] or set())
            chosen ^= {q["options"][self.row]["label"]}
            self.picked[self.at] = chosen or None
        elif name == "enter" and on_free:
            if not self.typed:
                return
            if multi:
                self.picked[self.at] = set(self.picked[self.at] or set()) | {self.typed}
                self.row = count + 1
            else:
                self.picked[self.at] = self.typed
                self._next()
        elif name == "enter" and (not multi or self.row == count + 1):
            if not multi:
                self.picked[self.at] = q["options"][self.row]["label"]
            self._next()

    def _next(self) -> None:
        self.at, self.row, self.typed = self.at + 1, 0, ""


class PlanDialog:

    OPTIONS = (("Yes, and switch to BYPASS PERMISSIONS", "(no further prompts) for this session"), ("Yes, manually approve edits", ""),
               ("Tell Claude what to change", "shift+tab to approve with this feedback"))

    def __init__(self, plan: List[str]) -> None:
        self.plan, self.row = plan, 0

    def lines(self) -> List[str]:
        out = [f" {line}" for line in self.plan] + ["", RULE, " Claude has written up a plan and is ready to execute. Would you like to proceed?", ""]
        for i, (label, note) in enumerate(self.OPTIONS):
            out.append(f" {MARK if i == self.row else ' '} {i + 1}. {label}")
            out += [f"      {note}"] if note else []
        return out + ["", " ctrl+g to edit in Vim"]

    def key(self, name: str) -> Optional[Dict[str, Any]]:
        if name == "up":
            self.row = max(0, self.row - 1)
        elif name == "down":
            self.row = min(len(self.OPTIONS) - 1, self.row + 1)
        elif name == "esc":
            return {"plan": "feedback"}
        elif name == "enter":
            return {"plan": ("yes", "manual", "feedback")[self.row]}
        return None


class PermissionDialog:

    def __init__(self, command: str) -> None:
        self.command, self.row = command, 0

    def lines(self) -> List[str]:
        opts = ["Yes", "Yes, and always allow access to /tmp/work from this project", "Yes, and switch to auto mode · auto mode handles these prompts for you", "No"]
        out = [RULE, " Bash command", "", f"   {self.command}", "   run the demo command", "", " Do you want to proceed?"]
        out += [f" {MARK if i == self.row else ' '} {i + 1}. {label}" for i, label in enumerate(opts)]
        return out + ["", " Esc to cancel · Tab to amend"]

    def key(self, name: str) -> Optional[Dict[str, Any]]:
        if name == "up":
            self.row = max(0, self.row - 1)
        elif name == "down":
            self.row = min(3, self.row + 1)
        elif name == "esc":
            return {"yes": False}
        elif name == "enter":
            return {"yes": self.row != 3}
        return None
