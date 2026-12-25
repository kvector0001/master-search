"""Application confirmations in the person's Gmail -> applied jobs (25 Dec 2026, user's request).

Read-only, like the alert reader: the mailbox is opened read-only and mail is fetched with PEEK, so
nothing is marked read, moved or deleted. Only mail whose subject says an application was sent is
opened. From each one: the date, company, job title and job link where the email gives them.
Nothing from the email body is kept except those details.
"""
from __future__ import annotations

import email
import imaplib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import unquote

from .email_alerts import ALL_MAIL, HOST, InboxError, _bodies, _header, _plain

# Subjects that mean "your application was sent" (and not a digest, a promotion or a view notice).
SENT = re.compile(r"your application was sent|application successful|you applied for \d+ jobs?|"
                  r"indeed application:|thank you for (?:your )?appl|we.?ve (?:got|received) your application|"
                  r"application (?:received|submitted)|successfully applied|thanks for applying", re.I)
NOT_SENT = re.compile(r"viewed|check out jobs applied by|reviews|salaries|great fit|confirm your application", re.I)
NOT_SENDERS = ("ambitionbox.com", "glassdoor.", "match.indeed.com")


@dataclass
class Applied:
    on: str
    site: str
    company: str
    title: str
    url: str = ""
    note: str = ""


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip(" .:-–")


def _company_from(sender_name: str, sender: str) -> str:
    name = re.sub(r"(?i)\b(careers?|recruiting|recruitment|talent acquisition|hr|jobs|team|no-?reply|india)\b", "",
                  sender_name or "")
    name = _clean(re.sub(r"[\"'<>]", "", name))
    name = _clean(re.sub(r"(?<=[a-z])(?:HR|Careers|Jobs|Talent)$", "", name))   # "WellsFargoHR"
    if name and "@" not in name and name.lower() not in ("myworkday", "workday"):
        return name
    dom = sender.split("@")[-1].lower()
    m = re.match(r"(?:[\w-]+\.)*?([\w-]+)\.(?:wd\d+\.)?myworkday(?:jobs)?\.com", dom)
    if m:
        return m[1].title()
    parts = [p for p in dom.split(".") if p not in ("com", "co", "in", "net", "org", "mail", "email", "careers",
                                                    "workday", "myworkday", "hr", "jobs", "notifications")]
    return parts[-1].title() if parts else ""


TITLE_IN_BODY = [
    re.compile(r"for the following position:\s*(?:R-\d+\s*)?(.{4,90}?)\s+(?:We |Thank|Our |You )"),
    re.compile(r"for the position of\s+(.{4,90}?)(?:\s+(?:at|with)\s|[.!]\s|\s+Our )"),
    re.compile(r"application for the\s+(.{4,90}?)\s+(?:position|role|job)"),
    re.compile(r"interest in the\s+(.{4,90}?)\s+(?:position|role|job)"),
    re.compile(r"applying (?:for|to) the\s+(.{4,90}?)\s+(?:position|role|job)"),
]


def parse(site_sender: str, sender_name: str, subject: str, html: str, text: str, sent: str) -> list[Applied]:
    body = _clean(text if len(text) > 100 else _plain(html))
    dom = site_sender.split("@")[-1].lower()
    out: list[Applied] = []
    if "linkedin.com" in dom:
        m = re.search(r"application was sent to (.+?)\s*$", subject, re.I)
        company = _clean(m[1]) if m else ""
        jid = re.search(r"/jobs/view/(\d+)", html + text)
        t = re.search(re.escape("sent to " + company) + r"\s+(.+?)\s+" + re.escape(company), body) if company else None
        out.append(Applied(sent, "linkedin", company, _clean(t[1]) if t else "",
                           f"https://www.linkedin.com/jobs/view/{jid[1]}/" if jid else ""))
    elif "hirist" in dom or "iimjobs" in dom:
        site = "hirist" if "hirist" in dom else "iimjobs"
        m = re.search(r"application successful:\s*(.+)$", subject, re.I)
        title = re.sub(r"\s*\(\s*\d+\s*-\s*\d+\s*yrs?\s*\)\s*$", "", _clean(m[1]) if m else "", flags=re.I)
        company = ""
        if " - " in title and len(title.split(" - ")[0].split()) <= 4:
            head, rest = title.split(" - ", 1)
            if not re.search(r"(?i)engineer|manager|director|head|architect|lead|principal|vp\b", head):
                company, title = head, rest
        jid = re.search(r"%2F(\d{6,8})(?:/|%2F|\b)", html) or re.search(r"/(\d{6,8})(?:/|\b)", unquote(html))
        out.append(Applied(sent, site, company, title, note=f"job id {jid[1]}" if jid else ""))
    elif "naukri.com" in dom:
        m = re.search(r"Applied on [A-Z][a-z]+ \d+, \d{4}\s+(.+?)\s+Track applications", body)
        if m:
            out.append(Applied(sent, "naukri", "", _clean(m[1]), note="from Naukri's daily 'you applied' email"))
    elif "indeed" in dom:
        m = re.search(r"indeed application:\s*(.+)$", subject, re.I)
        out.append(Applied(sent, "indeed", "", _clean(m[1]) if m else ""))
    else:
        company = _company_from(sender_name, site_sender)
        title = ""
        m = re.match(r"(.+?)\s+at\s+(.+?):", subject)
        if m:
            title, company = _clean(m[1]), _clean(m[2])
        for pat in TITLE_IN_BODY:
            if not title and (t := pat.search(body)):
                title = _clean(t[1])
        if not company and (m := re.search(r"(?:career options with|joining|interest in|applying (?:to|with))\s+"
                                            r"([A-Z][\w&-]+(?: [A-Z][\w&-]+){0,3})", body)):
            company = _clean(m[1])
        if company or title:
            out.append(Applied(sent, "company site", company, title or "title not in the email"))
    return [a for a in out if a.company or a.title]


def read(login_email: str, app_password: str, days: int = 30) -> list[Applied]:
    if not login_email or not app_password:
        raise InboxError("JOB_ALERTS_EMAIL / JOB_ALERTS_APP_PASSWORD missing in 3_logins.env")
    since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
    box = imaplib.IMAP4_SSL(HOST, timeout=60)
    try:
        try:
            box.login(login_email, app_password.replace(" ", ""))
        except imaplib.IMAP4.error:
            raise InboxError("Gmail refused the login (check the app password in 3_logins.env)") from None
        if box.select(ALL_MAIL, readonly=True)[0] != "OK" and box.select("INBOX", readonly=True)[0] != "OK":
            raise InboxError("could not open the mailbox")
        st, d = box.search(None, "SINCE", since, "OR", "OR", "OR", "SUBJECT", "applied", "SUBJECT", "application",
                           "SUBJECT", "applying", "SUBJECT", "\"Thank you\"")
        out: list[Applied] = []
        for num in (d[0].split() if st == "OK" and d and d[0] else []):
            st, data = box.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            if st != "OK" or not data or not isinstance(data[0], tuple):
                continue
            head = email.message_from_bytes(data[0][1])
            name, sender = email.utils.parseaddr(_header(head, "From"))
            subject = re.sub(r"\s+", " ", _header(head, "Subject"))
            if not SENT.search(subject) or NOT_SENT.search(subject) or any(x in sender.lower() for x in NOT_SENDERS):
                continue
            st, data = box.fetch(num, "(BODY.PEEK[])")
            if st != "OK" or not data or not isinstance(data[0], tuple):
                continue
            msg = email.message_from_bytes(data[0][1])
            html, text = _bodies(msg)
            try:
                sent = parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except (TypeError, ValueError):
                sent = ""
            out += parse(sender, name, subject, html, text, sent)
        return out
    finally:
        try:
            box.logout()
        except (imaplib.IMAP4.error, OSError):
            pass
