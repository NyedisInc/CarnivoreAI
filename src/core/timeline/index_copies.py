
from __future__ import annotations

import itertools
import sqlite3
from bisect import bisect_left
from typing import Dict, FrozenSet, List, Mapping, NamedTuple, Optional, Set, Tuple

TURN_EVIDENCE_CAP: int = 2000


class _Turn(NamedTuple):

    turn: int
    start_off: int
    end_off: int
    opened_at: Optional[str]
    ended_at: Optional[str]
    end_via: Optional[str]


class _Loaded(NamedTuple):

    rows: List[_Turn]
    ids: List[int]
    starts: List[int]


class Window(NamedTuple):

    loaded: _Loaded
    start: int
    stop: int
    capped: bool

    def rows(self) -> List[_Turn]:
        return self.loaded.rows[self.start:self.stop]


class TurnReader:

    def __init__(self, conn: sqlite3.Connection, spans: Mapping[int, Tuple[int, int]]) -> None:
        self._conn, self._spans = conn, spans
        self._files: Dict[int, _Loaded] = {}

    def _load(self, file_id: int) -> _Loaded:
        found = self._files.get(file_id)
        if found is None:
            lo, hi = self._spans.get(file_id, (0, 0))
            cursor = self._conn.execute("SELECT turn, start_off, end_off, opened_at, ended_at, end_via FROM turns WHERE file_id = ?1 AND turn >= "
                                        "COALESCE((SELECT MAX(turn) FROM turns WHERE file_id = ?1 AND turn < ?2), 0) ORDER BY turn", (file_id, lo))
            rows: List[_Turn] = []
            for raw in cursor:
                if rows and raw[1] >= hi:
                    break
                rows.append(_Turn(*raw))
            cursor.close()
            found = self._files[file_id] = _Loaded(rows, [r.turn for r in rows], [r.start_off for r in rows])
        return found

    def window(self, file_id: int, lo: int, hi: int) -> Window:
        loaded = self._load(file_id)
        start = max(bisect_left(loaded.ids, lo) - 1, 0)
        stop = bisect_left(loaded.starts, hi, start)
        stop = max(stop, min(start + 1, len(loaded.rows)))
        capped = stop - start > TURN_EVIDENCE_CAP
        return Window(loaded, start, start + TURN_EVIDENCE_CAP if capped else stop, capped)


def _same_turn(mine: _Turn, theirs: _Turn, last: bool) -> bool:
    if (theirs.start_off, theirs.opened_at) != (mine.start_off, mine.opened_at):
        return False
    if mine.ended_at is not None and (theirs.ended_at, theirs.end_via) != (mine.ended_at, mine.end_via):
        return False
    return theirs.end_off >= mine.end_off if last else theirs.end_off == mine.end_off


def _within(short: Mapping[int, _Turn], long: Mapping[int, _Turn]) -> bool:
    last = max(short, default=None)
    for turn, mine in short.items():
        theirs = long.get(turn)
        if theirs is None or not _same_turn(mine, theirs, turn == last):
            return False
    return True


def _window_within(short: Window, long: Window) -> bool:
    mine, theirs = short.rows(), long.rows()
    if short.capped or not mine or len(mine) > len(theirs) or (long.capped and mine[-1].turn > theirs[-1].turn):
        return False
    at = bisect_left(long.loaded.ids, mine[0].turn, long.start, long.stop) - long.start
    end = at + len(mine) - 1
    if end < len(theirs) and theirs[at:end] == mine[:-1]:
        return theirs[end].turn == mine[-1].turn and _same_turn(mine[-1], theirs[end], True)
    return _within({t.turn: t for t in mine}, {t.turn: t for t in theirs})


def prefix_pairs(reader: TurnReader, file_ids: Set[int], lo: int, hi: int) -> Set[FrozenSet[int]]:
    windows: Dict[int, Window] = {fid: reader.window(fid, lo, hi) for fid in file_ids}
    out: Set[FrozenSet[int]] = set()
    for one, two in itertools.combinations(sorted(file_ids), 2):
        if _window_within(windows[one], windows[two]) or _window_within(windows[two], windows[one]):
            out.add(frozenset((one, two)))
    return out
