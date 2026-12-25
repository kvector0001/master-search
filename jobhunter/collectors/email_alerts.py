"""Job-alert emails: read the candidate's alert inbox (read-only) and turn alerts into jobs.

Read-only by design: the mailbox is opened with EXAMINE (select readonly) and messages are fetched
with BODY.PEEK, so nothing is marked read, moved or deleted. Only mail from known job sites is read.
The app password comes from DATA/<id>/3_logins.env and is never printed or logged.
"""
from __future__ import annotations

import base64
import email
import gzip
import html as html_lib
import json
import imaplib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime

from urllib.parse import parse_qs, unquote, urlsplit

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
    "glassdoor.com": "glassdoor",
    "glassdoor.co.in": "glassdoor",
    "cutshort.io": "cutshort",
}
# Account mail from the same sites (password resets, sign-in codes...) is never opened.
NOT_ALERTS = re.compile(r"password|verif|otp|one.time|sign.?in|security|login|account|confirm|"
                        r"invitation|message|connect|application was|applied|viewed your|indeed application", re.I)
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
    return jobs or _hirist_weekly(alert)


TITLE_WORD = re.compile(r"\b(?:head|principal|director|senior|sr|lead|vp|vice|manager|engineer\w*|architect|chief|"
                        r"staff|avp|cto|associate)\b", re.I)


def _hirist_weekly(alert: Alert) -> list[Job]:
    """Hirist's weekly "10+ Matching Jobs" layout: one link per job, its text "Company - Title (14-25 yrs)"
    or "Title (12-20 yrs)"; no city in the email (the job page has it)."""
    jobs, seen = [], set()
    for href, parts in _blocks(alert, "hirist."):
        url = _real_link(href)
        found = re.search(r"/j/[^/]*?-(\d+)/?$", urlsplit(url).path)
        if not found or found[1] in seen or not parts:
            continue
        seen.add(found[1])
        text = re.sub(r"^\[[^\]]*\]:\s*", "", parts[0])          # "[PREMIUM]: "
        years = re.search(r"\((\d+\s*-\s*\d+)\s*yrs?\)\s*$", text, re.I)
        text = text[:years.start()].strip() if years else text
        left = text.split(" - ")[0]
        # "GreyOrange - Principal Engineer" names the company first; "Head - Product Engineering" does not.
        named = " - " in text and len(left.split()) <= 3 and not TITLE_WORD.search(left)
        company, _, title = text.partition(" - ") if named else ("", "", text)
        jobs.append(_job("hirist", _company(company), found[1], title.strip(), "", url, posted_at=alert.sent,
                         experience=f"{years[1].replace(' ', '')} Yrs experience" if years else ""))
    return jobs


def _company(name: str) -> TargetCompany:
    name = " ".join((name or "").replace("\u2606", "").split()) or "Not stated"
    if AGENCY.search(name):
        name += " (agency)"
    return TargetCompany(company=name, country="")


def _blocks(alert: Alert, href_has: str):
    """(link, [text parts]) for each link in the email whose address contains href_has."""
    for _, href, body in re.findall(r'(?s)<a[^>]+href=(["\'])(.+?)\1[^>]*>(.*?)</a>', alert.html):
        href = html_lib.unescape(href)
        if href_has in href:
            parts = [" ".join(html_lib.unescape(p).split()) for p in re.split(r"<[^>]+>", body)]
            yield href, [p for p in parts if re.search(r"\w", p)]   # drops "☆" and similar marks


def linkedin(alert: Alert) -> list[Job]:
    """LinkedIn job-alert digest: "Title | Company · Place | extras" per job. Collect only (D2):
    LinkedIn pages are never opened by the tool; the full ad comes from the employer's own site
    when the tool can find it, else the person opens the link."""
    jobs, seen = [], set()
    # The title is a link; "Company · Place" follows it outside the link, up to the next job link.
    pieces = re.split(r'(<a[^>]+href="https://www\.linkedin\.com/comm/jobs/view/\d+[^"]*"[^>]*>)', alert.html)
    for k in range(1, len(pieces) - 1, 2):
        jid = re.search(r"/jobs/view/(\d+)", pieces[k])
        parts = [" ".join(html_lib.unescape(x).split()) for x in re.split(r"<[^>]+>", pieces[k + 1])]
        parts = [x for x in parts if x]
        if not jid or jid[1] in seen or len(parts) < 2 or "·" not in parts[1]:
            continue
        seen.add(jid[1])
        company, _, place = parts[1].partition("·")
        place = place.strip()
        # "Easy Apply" badge under the job (25 Dec 2026): applied on LinkedIn by the person, never by the tool (D2).
        easy = any(x.casefold() == "easy apply" for x in parts[2:8])
        jobs.append(_job("linkedin", _company(company), jid[1], parts[0], place,
                         f"https://www.linkedin.com/jobs/view/{jid[1]}/", posted_at=alert.sent,
                         remote=bool(re.search(r"\bremote\b", place, re.I)),
                         apply_how="easy apply" if easy else ""))
    return jobs


def iimjobs(alert: Alert) -> list[Job]:
    """iimjobs alerts: "Title Company · 15-20 Yrs · City" per job. The tracked link carries the job
    address in its `redirect` part, which is kept without its query; the tracking link is never followed."""
    from urllib.parse import parse_qs
    jobs, seen = [], set()
    for href, parts in _blocks(alert, "iimjobs.com"):
        target = (parse_qs(urlsplit(href).query).get("redirect") or [href])[0]
        u = urlsplit(target)
        jid = re.search(r"^/j/.*?-(\d+)/?$", u.path)
        text = " ".join(parts)
        if not jid or jid[1] in seen or "·" not in text:
            continue
        seen.add(jid[1])
        bits = [b.strip() for b in text.split("·")]
        years = next((b for b in bits if re.search(r"\bYrs?\b", b, re.I)), "")
        place = bits[-1] if bits[-1] != years else ""
        # The first bit is "Title Company": the company is in the link ("/j/<company>-<title>-<id>")
        # only sometimes, so the split uses the job page later; here the title is taken from the parts.
        title, company = (parts[0], parts[1].split("·")[0]) if len(parts) > 1 else (bits[0], "")
        jobs.append(_job("iimjobs", _company(company), jid[1], title.split("·")[0], place,
                         f"https://{u.netloc}{u.path}", posted_at=alert.sent,
                         experience=f"{years} experience" if years else ""))
    return jobs


def instahyre(alert: Alert) -> list[Job]:
    """Instahyre "interested in these jobs?" email: Title, Company, City per job."""
    jobs, seen = [], set()
    for href, parts in _blocks(alert, "instahyre.com"):
        url = _real_link(href)
        jid = re.search(r"/job-(\d+)-", urlsplit(url).path)
        if not jid or jid[1] in seen or len(parts) < 3:
            continue
        seen.add(jid[1])
        jobs.append(_job("instahyre", _company(parts[1]), jid[1], parts[0], parts[2], url, posted_at=alert.sent))
    return jobs


def naukri(alert: Alert) -> list[Job]:
    """Naukri job-alert mail (daily alert, weekly recap): the title is the link, then company, rating and
    city. Years and the job id come from the link ("...-15-to-20-years-151226502324"). Only the email is
    read: the tool never opens Naukri pages itself (the person's own Naukri run reads full ads)."""
    jobs, seen = [], set()
    pieces = re.split(r'(<a[^>]+href="[^"]*job-listings-[^"]*"[^>]*>)', alert.html)
    for k in range(1, len(pieces) - 1, 2):
        href = html_lib.unescape(re.search(r'href="([^"]+)"', pieces[k])[1])
        path = urlsplit(href).path.replace("/jd/", "/")
        jid = re.search(r"-(\d{9,})/?$", path)
        parts = [" ".join(html_lib.unescape(x).split()) for x in re.split(r"<[^>]+>", pieces[k + 1])]
        parts = [x for x in parts if re.search(r"\w", x)]
        if not jid or jid[1] in seen or len(parts) < 2:
            continue
        seen.add(jid[1])
        # Drop the star rating; long names are cut short in the email ("PwC Acceleration Ce...").
        rest = [x.removesuffix("...").strip() for x in parts[1:5] if not re.fullmatch(r"\d(?:\.\d)?", x)]
        company, place = (rest + ["", ""])[:2]
        years = re.search(r"-(\d+)-to-(\d+)-years-\d+/?$", path)
        jobs.append(_job("naukri", _company(company), jid[1], parts[0], place, f"https://www.naukri.com{path}",
                         posted_at=alert.sent, experience=f"{years[1]}-{years[2]} Yrs experience" if years else ""))
    return jobs


def _indeed_target(href: str) -> str:
    """The job link packed (gzip + base64) inside Indeed's tracking link, decoded here without opening it."""
    m = re.search(r"/v3/([A-Za-z0-9_-]+)", href)
    if not m:
        return ""
    try:
        token = m[1] + "=" * (-len(m[1]) % 4)
        return json.loads(gzip.decompress(base64.urlsafe_b64decode(token))).get("u", "")
    except (ValueError, OSError, AttributeError):
        return ""


def indeed(alert: Alert) -> list[Job]:
    """Indeed alert or job-match mail: title link, then "Company · Place". Only the job key (jk) is kept.
    The tool never opens Indeed pages (its terms ban scripts); the person opens the link."""
    jobs, seen = [], set()
    pieces = re.split(r'(<a[^>]+href="https://cts\.indeed\.com/[^"]*"[^>]*>)', alert.html)
    for k in range(1, len(pieces) - 1, 2):
        target = _indeed_target(html_lib.unescape(re.search(r'href="([^"]+)"', pieces[k])[1]))
        jk = (parse_qs(urlsplit(target).query).get("jk") or [""])[0]
        parts = [" ".join(html_lib.unescape(x).split()) for x in re.split(r"<[^>]+>", pieces[k + 1])]
        parts = [x for x in parts if re.search(r"\w", x)]
        if not re.fullmatch(r"[0-9a-f]{16}", jk) or jk in seen or len(parts) < 2 or "·" not in parts[1]:
            continue
        seen.add(jk)
        company, _, place = parts[1].partition("·")
        easy = any(re.fullmatch(r"(?i)easily apply|easy apply|apply with indeed", x) for x in parts[2:8])
        jobs.append(_job("indeed", _company(company), jk, parts[0], place.strip(),
                         f"https://in.indeed.com/viewjob?jk={jk}", posted_at=alert.sent,
                         remote=bool(re.search(r"\bremote\b", place, re.I)), apply_how="easy apply" if easy else ""))
    return jobs


def glassdoor(alert: Alert) -> list[Job]:
    """Glassdoor job alert: per job "Company, rating, Title, City, pay estimate, Easy Apply, age".
    The pay is Glassdoor's own estimate, not the employer's, so it is not used. Only the listing id is
    kept; the tool never opens Glassdoor pages."""
    jobs, seen = [], set()
    for href, parts in _blocks(alert, "jobListing"):
        jid = (parse_qs(urlsplit(href).query).get("jobListingId") or [""])[0]
        easy = any(x.casefold() == "easy apply" for x in parts)
        parts = [x for x in parts if not re.search(r"★|Glassdoor Est|^Easy Apply$|^\d+[dh]$|^\d+\.\d$", x)]
        if not jid.isdigit() or jid in seen or len(parts) < 3:
            continue
        seen.add(jid)
        company, title, place = parts[0], parts[1], parts[2]
        jobs.append(_job("glassdoor", _company(company), jid, title, place,
                         f"https://www.glassdoor.co.in/partner/jobListing.htm?jobListingId={jid}", posted_at=alert.sent,
                         remote=bool(re.search(r"\bremote\b", place, re.I)), apply_how="easy apply" if easy else ""))
    return jobs


PARSERS = {"hirist": hirist, "linkedin": linkedin, "iimjobs": iimjobs, "instahyre": instahyre,
           "naukri": naukri, "indeed": indeed, "glassdoor": glassdoor}


def jobs_from_alerts(alerts: list[Alert]) -> tuple[list[Job], dict[str, int]]:
    """(jobs, {site: emails not read because no parser exists yet})."""
    jobs, waiting = [], {}
    for a in alerts:
        if a.site in PARSERS:
            jobs += PARSERS[a.site](a)
        else:
            waiting[a.site] = waiting.get(a.site, 0) + 1
    return jobs, waiting
