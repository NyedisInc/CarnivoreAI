
from __future__ import annotations

from typing import Callable, List, Optional, Sequence

UP, DOWN, ENTER, SPACE = "\x1b[A", "\x1b[B", "\r", " "
RULE = "─" * 80


class ReviewPane:

    def __init__(self, headers: Sequence[str], options: Sequence[str], multi: bool, review: Callable[[List[str]], List[str]],
                 descriptions: Optional[Sequence[str]] = None, review_after_polls: int = 0, wrap_at: int = 0,
                 closes: bool = False) -> None:
        self.headers, self.options, self.multi, self.review = list(headers), list(options), multi, review
        self.descriptions = list(descriptions) if descriptions else [""] * len(options)
        self.state, self.cursor, self.keys, self.ticks = "q", 0, [], [False] * len(options)
        self.submitted, self.picked = False, ""
        self.review_after_polls, self.reads = review_after_polls, 0
        self.wrap_at, self.closes = wrap_at, closes

    def _strip(self, last_done: bool) -> str:
        tabs = [f"{h} ✔" for h in self.headers[:-1]] + [f"{self.headers[-1]} {'✔' if last_done else ' '}"]
        return "  Ask  " + "   ".join(tabs) + "  Submit"

    def screen(self) -> str:
        if self.state == "done":
            return "⏺ Answered Claude's questions:\n❯ \n" + RULE
        if self.state == "q":
            body: List[str] = []
            for i, label in enumerate(self.options):
                box = f"[{'✔' if self.ticks[i] else ' '}] " if self.multi else ""
                first, rest = (label[:self.wrap_at].rstrip(), label[self.wrap_at:].strip()) if self.wrap_at and len(label) > self.wrap_at else (label, "")
                body.append(f"  {'❯ ' if i == self.cursor else '  '}{i + 1}. {box}{first}")
                for extra in (rest, self.descriptions[i]):
                    if extra:
                        body.append(" " * (11 if self.multi else 7) + extra)
            if self.multi:
                body.append(f"  {'❯ ' if self.cursor == len(self.options) else '  '}   Submit")
            hint = "Space to toggle" if self.multi else "enter to select"
            return "\n".join(["", RULE, self._strip(any(self.ticks)), "", "  Which one?", *body, "",
                              f"  ↑/↓ to navigate · ←/→ to switch · {hint} · Esc to cancel"])
        self.reads += 1
        if self.reads <= self.review_after_polls:
            return self._question_frame()
        lines = self.review([o for o, t in zip(self.options, self.ticks) if t] if self.multi else [self.picked])
        return "\n".join(["", RULE, self._strip(True), "", *lines, "",
                          f"  {'❯ ' if self.cursor == 0 else '  '}1. Submit answers", f"  {'❯ ' if self.cursor == 1 else '  '}2. Cancel", "",
                          "  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel"])

    def _question_frame(self) -> str:
        saved, self.state = self.state, "q"
        try:
            return self.screen()
        finally:
            self.state = saved

    async def capture(self) -> str:
        return self.screen()

    async def send(self, key: str) -> None:
        self.keys.append(key)
        top = len(self.options) if self.multi and self.state == "q" else (1 if self.state == "review" else len(self.options) - 1)
        if key == DOWN:
            self.cursor = min(self.cursor + 1, top)
        elif key == UP:
            self.cursor = max(self.cursor - 1, 0)
        elif key == SPACE and self.state == "q" and self.multi and self.cursor < len(self.options):
            self.ticks[self.cursor] = not self.ticks[self.cursor]
        elif key == ENTER and self.state == "q" and (not self.multi or self.cursor == len(self.options)):
            if not self.multi:
                self.picked = self.options[self.cursor]
            self.state, self.cursor = ("done", 0) if self.closes else ("review", 0)
            self.submitted = self.closes
        elif key == ENTER and self.state == "review" and self.cursor == 0:
            self.state, self.submitted = "done", True
