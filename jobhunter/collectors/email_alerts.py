"""Job-alert emails: read the candidate's alert inbox (read-only) and turn alerts into jobs.

Read-only by design: the mailbox is opened with EXAMINE (select readonly) and messages are fetched
with BODY.PEEK, so nothing is marked read, moved or deleted. Only mail from known job sites is read.
The app password comes from DATA/<id>/3_logins.env and is never printed or logged.
"""
from __future__ import annotations

import email
import html as html_lib
import imaplib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime

from urllib.parse import unquote, urlsplit

from ..config import Candidate, TargetCompany
from .ats import Job, _job

HOST = "imap.gmail.com"
# Sender domains of the job sites whose alerts we read. Anything else in the inbox is ignored.
SITES = {
    "linkedin.com": "linkedin",
    "naukri.com": "naukri",
    "instahyre.com": "instahyre",
    "iimjobs.com": "iimjobs",
    "hirist.tech": "hirist",
    "hirist.com": "hirist",
    "wellfound.com": "wellfound",
    "indeed.com": "indeed",
    "cutshort.io": "cutshort",
}
# Account mail from the same sites (password resets, sign-in codes...) is never opened.
NOT_ALERTS = re.compile(r"password|verif|otp|one.time|sign.?in|security|login|account|confirm|"
                        r"invitation|message|connect|application was|applied|viewed your", re.I)
ALL_MAIL = '"[Gmail]/All Mail"'  # alerts can sit in Promotions/Updates or be filtered out of the inbox


class InboxError(Exception):
    pass


@dataclass
class Alert:
    site: str
    sender: str
    subject: str
    sent: str
    html: str
    text: str
    links: list[str] = field(default_factory=list)


def _header(msg: Message, name: str) -> str:
    try:
        return str(make_header(decode_header(msg.get(name, ""))))
    except (ValueError, LookupError):
        return msg.get(name, "")


def _bodies(msg: Message) -> tuple[str, str]:
    html, text = "", ""
    for part in msg.walk():
        kind = part.get_content_type()
        if kind not in ("text/html", "text/plain") or part.get_filename():
            continue
        raw = part.get_payload(decode=True) or b""
        body = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
        if kind == "text/html":
            html += body
        else:
            text += body
    return html, text


def site_of(sender: str) -> str | None:
    domain = sender.rsplit("@", 1)[-1].strip(" >").lower()
    for d, site in SITES.items():
        if domain == d or domain.endswith("." + d):
            return site
    return None


def read_alerts(candidate: Candidate, days: int = 2) -> list[Alert]:
    """Alert emails from known job sites received in the last `days` days, newest first."""
    user = candidate.logins.JOB_ALERTS_EMAIL
    secret = candidate.logins.JOB_ALERTS_APP_PASSWORD.get_secret_value().replace(" ", "")
    if not user or not secret:
        raise InboxError(f"{candidate.id}: JOB_ALERTS_EMAIL / JOB_ALERTS_APP_PASSWORD missing in 3_logins.env")
    since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
    try:
        box = imaplib.IMAP4_SSL(HOST, timeout=60)
    except OSError as e:
        raise InboxError(f"could not reach {HOST}: {e}") from None
    try:
        try:
            box.login(user, secret)
        except imaplib.IMAP4.error:
            # Never echo the server reply: it can quote what was sent.
            raise InboxError(f"{candidate.id}: Gmail refused the login. Check the app password "
                             f"in 3_logins.env and that IMAP is allowed for {user}.") from None
        folder = ALL_MAIL if box.select(ALL_MAIL, readonly=True)[0] == "OK" else "INBOX"
        if folder == "INBOX" and box.select("INBOX", readonly=True)[0] != "OK":
            raise InboxError("could not open the mailbox")
        ids: set[bytes] = set()
        for domain in SITES:
            status, data = box.search(None, "SINCE", since, "FROM", f'"{domain}"')
            if status == "OK" and data and data[0]:
                ids.update(data[0].split())
        alerts = []
        for num in sorted(ids, key=int, reverse=True):
            # Headers first, so account and security mail is skipped without opening it.
            status, data = box.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            if status != "OK" or not data or not isinstance(data[0], tuple):
                continue
            head = email.message_from_bytes(data[0][1])
            sender = email.utils.parseaddr(_header(head, "From"))[1]
            if not site_of(sender) or "security" in sender or NOT_ALERTS.search(_header(head, "Subject")):
                continue
            status, data = box.fetch(num, "(BODY.PEEK[])")  # PEEK: stays unread
            if status != "OK" or not data or not isinstance(data[0], tuple):
                continue
            msg = email.message_from_bytes(data[0][1])
            sender = email.utils.parseaddr(_header(msg, "From"))[1]
            site = site_of(sender)
            if not site:
                continue
            html, text = _bodies(msg)
            try:
                sent = parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except (TypeError, ValueError):
                sent = ""
            links = re.findall(r'href=["\'](https?://[^"\']+)', html) or re.findall(r"https?://\S+", text)
            alerts.append(Alert(site, sender, _header(msg, "Subject"), sent, html, text, links))
        return alerts
    finally:
        try:
            box.logout()
        except (imaplib.IMAP4.error, OSError):
            pass


# ---------- turning alert emails into jobs: one parser per site ----------

# Staffing firms post for a hidden employer; marked so the employer bonuses are not expected.
# Whole words only: "Talentica Software" and "Tata Consultancy Services" are employers, not agencies.
AGENCY = re.compile(r"\b(?:recruit\w*|staffing|consultants?|placements?|head ?hunt\w*|hunting|manpower|"
                    r"executive search|talent (?:partners|solutions|acquisition|search)|hr|hr solutions|"
                    r"human resources?)\b", re.I)


def _plain(fragment: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _real_link(tracked: str) -> str:
    """The job address inside a click-tracking link, without its query string.

    Never follow the tracking link, and never keep the query: Hirist puts a sign-in token there.
    """
    inner = re.search(r"/CL0/([^/]+)", tracked)
    url = unquote(unquote(inner[1])) if inner else tracked
    parts = urlsplit(url)
    return f"https://{parts.netloc}{parts.path}" if parts.netloc else ""


def hirist(alert: Alert) -> list[Job]:
    """Jobs in a Hirist "Jobs recommended for you" email: title, company, years, cities, link."""
    jobs = []
    for _, href, body in re.findall(r'(?s)<a[^>]+href=(["\'])(.+?)\1[^>]*>(.*?)</a>', alert.html):
        title = re.search(r'(?s)class="job-title-cell"[^>]*>(.*?)</p>', body)
        meta = re.search(r'(?s)class="meta-cell"[^>]*>(.*?)</p>', body)
        url = _real_link(html_lib.unescape(href))
        found = re.search(r"/j/[^/]*?-(\d+)/?$", urlsplit(url).path)
        if not (title and meta and found):
            continue    # course adverts link to /course/, not /j/
        bits = [b.strip() for b in _plain(meta[1]).split("·")]
        company = bits[0] if bits else ""
        years = next((b for b in bits if re.search(r"\byrs?\b", b, re.I)), "")
        # "Acme · 10-15 Yrs · Bangalore" or, with no years, "Acme · Bangalore".
        places = bits[-1] if len(bits) > 1 and bits[-1] != years else ""
        if AGENCY.search(company) or re.search(r"HR\b", company):   # "BrandMyHR", case-sensitive
            company += " (agency)"
        jobs.append(_job("hirist", TargetCompany(company=company or "Not stated", country=""),
                         found[1], _plain(title[1]), places, url, posted_at=alert.sent,
                         experience=f"{years} experience" if years else ""))
    return jobs


PARSERS = {"hirist": hirist}


def jobs_from_alerts(alerts: list[Alert]) -> tuple[list[Job], dict[str, int]]:
    """(jobs, {site: emails not read because no parser exists yet})."""
    jobs, waiting = [], {}
    for a in alerts:
        if a.site in PARSERS:
            jobs += PARSERS[a.site](a)
        else:
            waiting[a.site] = waiting.get(a.site, 0) + 1
    return jobs, waiting
