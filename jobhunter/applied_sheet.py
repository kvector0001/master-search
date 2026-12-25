"""Every applied job in one Google Sheet, one tab per person (25 Dec 2026, user's request).

The tool rewrites columns A-I of the person's tab from applied.csv after each search and apply run.
A job link the person pastes into the "link" column on a new row is taken as "applied by you" first
(written to applied.csv, so the page, the phone site and the bot all see it). Column J ("your notes")
is the person's own and is kept with its job. Only job details go to the sheet: no names, pay or
contacts. The sheet is opened with the service account (settings google.service_account_file).
"""
from __future__ import annotations

import re

from .config import Candidate, Settings

HEADER = ["applied on", "score", "title", "company", "site", "link", "how", "note", "found on", "your notes"]
LINK, NOTES = HEADER.index("link"), HEADER.index("your notes")


def sheet_key(url: str | None) -> str | None:
    m = re.search(r"/spreadsheets/d/([\w-]+)", url or "")
    return m[1] if m else None


def how(detail: str) -> str:
    d = (detail or "").lower()
    if "applied by you" in d:
        return "you"
    if "already applied" in d:
        return "already applied on the site"
    return "bot"


def rows_for(log: list[dict], saved: dict[str, dict], notes: dict[str, str]) -> list[list[str]]:
    """One row per applied job, newest first (the last record of a link wins)."""
    last = {r["url"]: r for r in log}
    out = []
    for r in sorted((r for r in last.values() if r["status"] == "Applied"), key=lambda r: r["on"], reverse=True):
        s = saved.get(r["url"], {})
        out.append([r["on"], str(s.get("score", "")), r["title"] or s.get("title", ""),
                    r["company"] or s.get("company", ""), r["site"] or s.get("source", ""), r["url"],
                    how(r["detail"]), r["detail"], s.get("date_found", ""), notes.get(r["url"], "")])
    return out


def sync(settings: Settings, c: Candidate) -> str:
    """Bring in links pasted into the sheet, then rewrite the tab. Returns a one-line summary."""
    key = sheet_key(getattr(c.prefs, "applied_sheet_url", None))
    if not key:
        return ""
    import gspread
    from . import report
    from .__main__ import record_applied
    from .apply_jobs import log_path, read_log

    tab = getattr(c.prefs, "applied_sheet_tab", None) or c.id.removesuffix("-MS")
    sh = gspread.service_account(filename=settings.service_account_path).open_by_key(key)
    try:
        ws = sh.worksheet(tab)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(tab, rows=200, cols=len(HEADER))
    values = ws.get_all_values()
    body = values[1:] if values and values[0][:1] == HEADER[:1] else values
    pasted, notes = [], {}
    for row in body:
        row = row + [""] * (len(HEADER) - len(row))
        link = row[LINK].strip()
        if not link.startswith("http"):
            # A bare link pasted into any cell of an otherwise empty row.
            link = next((x.strip() for x in row if x.strip().startswith("http")), "")
        if link:
            pasted.append(link)
            if row[NOTES].strip():
                notes[link] = row[NOTES].strip()
    log = read_log(log_path(settings, c.id))
    applied = {r["url"] for r in log if r["status"] == "Applied"}
    new = [u for u in dict.fromkeys(pasted) if u not in applied]
    added = record_applied(settings, c, new) if new else 0
    saved = {r["url"]: r for r in report.load_rows(settings.output(c.id))}
    rows = rows_for(read_log(log_path(settings, c.id)), saved, notes)
    ws.clear()
    ws.update([HEADER] + rows, "A1", value_input_option="RAW")
    try:
        ws.format("A1:J1", {"textFormat": {"bold": True}})
        ws.freeze(rows=1)
    except Exception:   # formatting is a nicety
        pass
    return f"{len(rows)} applied jobs in the sheet tab '{tab}'" + (f", {added} added from links pasted there" if added else "")
