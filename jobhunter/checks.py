"""When to read each company again, so quiet or unreadable companies do not slow every run.

Rules (days until the next read):
  useful jobs found (right role + place for someone)  -> 1   (every run)
  read fine, nothing useful: 1st time 2, then 4, then 7 (weekly from then on)
  site refused us (401/403/429/503)                    -> 7
  no reader for this site / no careers link            -> 30
  network or feed error                                -> 1   (probably temporary)
A company never read before is always read. `collect --all` reads everything.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

QUIET_STEPS = (2, 4, 7)
WAIT = {"useful": 1, "error": 1, "blocked": 7, "unsupported": 30}


@dataclass
class State:
    company: str
    last_read: date
    outcome: str         # useful | quiet | blocked | unsupported | error
    quiet_runs: int      # reads in a row with nothing useful
    next_read: date
    detail: str = ""


def days_to_wait(outcome: str, quiet_runs: int) -> int:
    if outcome == "quiet":
        return QUIET_STEPS[min(quiet_runs, len(QUIET_STEPS)) - 1]
    return WAIT[outcome]


class Checks:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS company (
            key TEXT PRIMARY KEY, company TEXT, last_read TEXT, outcome TEXT,
            quiet_runs INTEGER, next_read TEXT, detail TEXT)""")

    def get(self, key: str) -> State | None:
        row = self.db.execute("SELECT company, last_read, outcome, quiet_runs, next_read, detail "
                              "FROM company WHERE key = ?", (key,)).fetchone()
        if not row:
            return None
        return State(row[0], date.fromisoformat(row[1]), row[2], row[3],
                     date.fromisoformat(row[4]), row[5])

    def due(self, key: str, today: date) -> bool:
        s = self.get(key)
        return s is None or s.next_read <= today

    def record(self, key: str, company: str, outcome: str, today: date, detail: str = "") -> State:
        before = self.get(key)
        quiet = (before.quiet_runs if before else 0) + 1 if outcome == "quiet" else 0
        s = State(company, today, outcome, quiet,
                  today + timedelta(days=days_to_wait(outcome, quiet)), detail)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO company VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (key, company, s.last_read.isoformat(), outcome, quiet,
                             s.next_read.isoformat(), detail))
        return s

    def close(self) -> None:
        self.db.close()
