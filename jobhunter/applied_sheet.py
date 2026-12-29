"""The 'Applied Jobs' Google Sheet: the one record of every applied job, one tab per person
(25 Dec 2026, user's request).

Every run starts from the sheet. It keeps every row already there (rows typed or edited by hand
too) and adds, once each, the applications it learns of from:
  - applied.csv: the apply bot, easy-apply, and "Mark applied" on the laptop page
  - the person's Gmail: "your application was sent" emails (collectors/applied_emails.py)
  - a job link pasted on a new row of the sheet (also written to applied.csv, so the bot skips it)
A new application is the same as a row already there when the link matches, or the company and
title match. The tool never deletes a row. The rows are saved to output/applied_sheet.json, from
which the page's Applied tab and the bots read. Only job details go to the sheet: no names, pay,
contacts or email text. Opened with the service account (settings google.service_account_file).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .config import Candidate, Settings

HEADER = ["applied on", "status", "status on", "score", "title", "company", "site", "link", "how", "recorded from",
          "note", "found on", "your notes"]
# What employers and recruiters answered (29 Dec 2026): one row per email, in the "<tab> replies" tab.
REPLY_HEADER = ["date", "kind", "company", "title", "site", "applied job", "subject"]
RANK = {"Offer": 5, "Interview": 4, "Shortlisted": 3, "Rejected": 2, "Recruiter interest": 1}
OLD = {"how": "how", "note": "note"}   # first version had no "recorded from"


def sheet_key(url: str | None) -> str | None:
    m = re.search(r"/spreadsheets/d/([\w-]+)", url or "")
    return m[1] if m else None


def how(detail: str) -> str:
    d = (detail or "").lower()
    if "applied by you" in d:
        return "you"
    if "already applied" in d:
        return "already applied on the site"
    if "easy-apply" in d:
        return "easy-apply bot"
    return "bot"


def json_path(settings: Settings, candidate_id: str) -> Path:
    return settings.output(candidate_id) / "applied_sheet.json"


def load(settings: Settings, candidate_id: str) -> list[dict]:
    p = json_path(settings, candidate_id)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    except ValueError:
        return []


def has(rows: list[dict], url: str, company: str, title: str) -> dict | None:
    """The sheet row for this job, if it is there."""
    me = {"link": url, "company": company, "title": title}
    return next((d for d in rows if same(d, me)), None)


def _firm(name: str) -> str:
    from .copies import firm
    return firm(re.sub(r"\band\b|&", " ", name or "", flags=re.I))


def same(a: dict, b: dict) -> bool:
    """One application: same link, or same company and the same job title."""
    from .copies import same_job
    if a.get("link") and a.get("link") == b.get("link"):
        return True
    fa, fb = _firm(a.get("company", "")), _firm(b.get("company", ""))
    if not fa and not fb and not a.get("link") and not b.get("link"):
        # An email with no company or link (Indeed, Hirist): same site, title and date (29 Dec 2026 fix:
        # these were added again on every run).
        return bool(a.get("title")) and a.get("title", "").casefold() == b.get("title", "").casefold() \
            and a.get("site") == b.get("site") and a.get("applied on") == b.get("applied on")
    short = min(len(fa), len(fb))
    if not fa or not fb or (fa != fb and (short < 3 or not (fa.startswith(fb) or fb.startswith(fa)))):
        return False
    ta, tb = a.get("title", ""), b.get("title", "")
    return bool(ta and tb and (ta.casefold() == tb.casefold() or same_job(ta, tb)))


def _from_log(log: list[dict], saved: dict[str, dict]) -> list[dict]:
    last = {r["url"]: r for r in log}
    out = []
    for r in last.values():
        if r["status"] != "Applied":
            continue
        s = saved.get(r["url"], {})
        out.append({"applied on": r["on"], "score": str(s.get("score", "")), "title": r["title"] or s.get("title", ""),
                    "company": r["company"] or s.get("company", ""), "site": r["site"] or s.get("source", ""),
                    "link": r["url"], "how": how(r["detail"]),
                    "recorded from": "page" if how(r["detail"]) == "you" else "bot",
                    "note": r["detail"], "found on": s.get("date_found", "")})
    return out


def _replies(c: Candidate, sheet_rows: list[dict], saved: dict[str, dict] | None = None) -> tuple[list[dict] | None, str]:
    """Interview / shortlist / rejection / recruiter-interest emails. Each is tied to an applied job
    when the company (and the title, if the email names one) matches; that row's status is set from
    the newest email, unless a newer status was typed in the sheet. Returns (replies, summary)."""
    from .collectors import inbox_status
    from .copies import same_job
    try:
        found = inbox_status.read(c.logins.JOB_ALERTS_EMAIL, c.logins.JOB_ALERTS_APP_PASSWORD.get_secret_value())
    except Exception as e:
        return None, f" (replies not read: {type(e).__name__})"
    out = []
    for g in sorted(found, key=lambda g: g.on):
        row = None
        fg = _firm(g.company)
        if fg:
            cands = [d for d in sheet_rows if (fd := _firm(d.get("company", ""))) and
                     (fd == fg or (min(len(fd), len(fg)) >= 3 and (fd.startswith(fg) or fg.startswith(fd))))]
            if g.title:
                cands = [d for d in cands if d.get("title", "").casefold() == g.title.casefold()
                         or same_job(d.get("title", ""), g.title)] or (cands if len(cands) == 1 else [])
            row = cands[0] if len(cands) == 1 or (cands and g.title) else None
        if row is None and g.kind in ("Rejected", "Interview", "Shortlisted") and fg and g.title:
            # A reply proves an application the tool had not seen (applied on the company's site, say).
            hit = next((r for r in (saved or {}).values() if _firm(r.get("company", "")).startswith(fg[:6])
                        and (r["title"].casefold() == g.title.casefold() or same_job(r["title"], g.title))), {})
            row = {"applied on": g.on, "score": str(hit.get("score", "")), "title": hit.get("title") or g.title,
                   "company": g.company, "site": "company site" if g.site == "company" else g.site,
                   "link": hit.get("url", ""), "how": "you", "recorded from": "email reply",
                   "note": "applied date not known: this is the date of the reply", "found on": hit.get("date_found", "")}
            sheet_rows.append(row)
        if row is not None and (g.kind != "Recruiter interest" and g.on >= row.get("status on", "")
                                or not row.get("status")):
            row["status"], row["status on"] = ("Viewed" if g.kind == "Recruiter interest" else g.kind), g.on
        out.append({"date": g.on, "kind": g.kind, "company": g.company, "title": g.title, "site": g.site,
                    "applied job": (row.get("link") or row.get("title", "")) if row else "", "subject": g.subject})
    out.sort(key=lambda r: (r["date"], RANK.get(r["kind"], 0)), reverse=True)
    counts = {k: sum(r["kind"] == k for r in out) for k in RANK}
    return out, ", replies: " + ", ".join(f"{n} {k.lower()}" for k, n in counts.items() if n) if out else ", no replies"


def _write_replies(sh, name: str, replies: list[dict]) -> None:
    import gspread
    try:
        ws = sh.worksheet(name)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(name, rows=200, cols=len(REPLY_HEADER))
    ws.clear()
    ws.update([REPLY_HEADER] + [[r.get(h, "") for h in REPLY_HEADER] for r in replies], "A1", value_input_option="RAW")
    try:
        ws.format("A1:G1", {"textFormat": {"bold": True}})
        ws.freeze(rows=1)
    except Exception:
        pass


def replies_path(settings: Settings, candidate_id: str) -> Path:
    return settings.output(candidate_id) / "replies.json"


def _from_emails(c: Candidate, saved: dict[str, dict]) -> list[dict]:
    from .collectors import applied_emails
    from .copies import same_job
    mails = applied_emails.read(c.logins.JOB_ALERTS_EMAIL, c.logins.JOB_ALERTS_APP_PASSWORD.get_secret_value(),
                                days=30)
    rows = list(saved.values())
    out = []
    for a in mails:
        link = a.url
        jid = re.search(r"job id (\d+)", a.note)
        if jid:      # Hirist / iimjobs: the saved job with that id
            link = next((r["url"] for r in rows if r["url"].rstrip("/").endswith("-" + jid[1])), "")
        if not link and a.title and not jid:
            fa = _firm(a.company)
            # Without a company only the exact title on the same site counts (25 Dec 2026).
            def fits(r):
                if fa:
                    return _firm(r["company"]) == fa and (r["title"].casefold() == a.title.casefold()
                                                          or same_job(r["title"], a.title))
                both = f'{r["title"]} {r["company"]}'.casefold()      # Naukri's email: "Title Company"
                return a.site == r.get("source") and a.title.casefold() in (r["title"].casefold(), both)
            hit = next((r for r in rows if fits(r)), None)
            link = hit["url"] if hit else ""
        s = saved.get(link, {})
        out.append({"applied on": a.on, "score": str(s.get("score", "")), "title": s.get("title") or a.title,
                    "company": a.company or s.get("company", ""), "site": a.site, "link": link,
                    "how": "you" if a.site in ("linkedin", "indeed", "company site") else "",
                    "recorded from": "email", "note": a.note, "found on": s.get("date_found", "")})
    return out


def sync(settings: Settings, c: Candidate) -> str:
    """Read the sheet, add what is new, write it back. Returns a one-line summary."""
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
        ws = sh.add_worksheet(tab, rows=300, cols=len(HEADER))
    values = ws.get_all_values()
    head = [h.strip().lower() for h in values[0]] if values and values[0] and values[0][0].strip().lower() == "applied on" else []
    sheet_rows = []
    for row in values[1:] if head else values:
        d = {h: (row[i].strip() if i < len(row) else "") for i, h in enumerate(head)} if head else {}
        if not head or not d.get("link"):
            link = next((x.strip() for x in row if x.strip().startswith("http")), "")
            if link:
                d["link"] = link
        if not any(d.values()):
            continue
        if not d.get("recorded from") or (d["recorded from"] == "added in sheet" and d.get("how") in
                                          ("bot", "you", "easy-apply bot", "already applied on the site") and d.get("note")):
            # Rows the first version wrote (it had no "recorded from" column) came from applied.csv.
            d["recorded from"] = ("page" if d.get("how") == "you" else "bot") if d.get("note") else "added in sheet"
        sheet_rows.append(d)
    # Rows that are one application (earlier runs added some twice) become one; blanks are filled
    # from the copies, so notes typed on any copy are kept.
    merged: list[dict] = []
    for d in sheet_rows:
        old = next((m for m in merged if same(m, d)), None)
        if old is None:
            merged.append(d)
        else:
            for k, v in d.items():
                if v and not old.get(k):
                    old[k] = v
                elif k == "your notes" and v and v not in old[k]:
                    old[k] += " | " + v
    sheet_rows = merged
    # Links pasted in the sheet count as applied for the bot and the page too.
    log = read_log(log_path(settings, c.id))
    applied = {r["url"] for r in log if r["status"] == "Applied"}
    pasted = [d["link"] for d in sheet_rows if d.get("link", "").startswith("http") and d["link"] not in applied]
    dates = {d["link"]: d.get("applied on", "") for d in sheet_rows if d.get("link")}
    added_links = record_applied(settings, c, pasted, on=dates) if pasted else 0
    saved = {r["url"]: r for r in report.load_rows(settings.output(c.id))}
    news = _from_log(read_log(log_path(settings, c.id)), saved)
    mail_note = ""
    try:
        news += _from_emails(c, saved)
    except Exception as e:      # no mailbox set up, Gmail down...: the rest still works
        mail_note = f" (Gmail not read: {type(e).__name__})"
    added = 0
    for n in news:
        old = next((d for d in sheet_rows if same(d, n)), None)
        if old is None:
            sheet_rows.append(n)
            added += 1
        else:   # fill blanks only; never overwrite what is there
            for k, v in n.items():
                if v and not old.get(k):
                    old[k] = v
    replies, reply_note = _replies(c, sheet_rows, saved)
    sheet_rows.sort(key=lambda d: d.get("applied on", ""), reverse=True)
    ws.clear()
    ws.update([HEADER] + [[d.get(h, "") for h in HEADER] for d in sheet_rows], "A1", value_input_option="RAW")
    try:
        ws.format("A1:M1", {"textFormat": {"bold": True}})
        ws.freeze(rows=1)
    except Exception:
        pass
    if replies is not None:
        _write_replies(sh, f"{tab} replies", replies)
        replies_path(settings, c.id).write_text(json.dumps(replies, ensure_ascii=False, indent=0), encoding="utf-8")
    p = json_path(settings, c.id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sheet_rows, ensure_ascii=False, indent=0), encoding="utf-8")
    return (f"{len(sheet_rows)} applied jobs in the sheet tab '{tab}', {added} new"
            + (f", {added_links} links pasted there recorded" if added_links else "") + mail_note + reply_note)
