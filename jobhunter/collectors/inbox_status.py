"""What employers and recruiters answered: interview, shortlist, recruiter interest, rejection
(29 Dec 2026, user's request). Read from the person's Gmail with the same read-only login as the
alert reader: the mailbox is opened read-only and mail is fetched with PEEK, so nothing is marked
read, moved or deleted. Job alerts, digests, promotions and "application sent" confirmations are
left out. From each kept email only the date, kind, company, job title, site and subject are kept.
"""
from __future__ import annotations

import email
import imaplib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

from .applied_emails import SENT, _company_from
from .email_alerts import ALL_MAIL, HOST, InboxError, _bodies, _header, _plain

# Kinds, strongest first. A rejection is checked first: "not moving forward to interview" is a no.
REJECTED = re.compile(
    r"(?:decided to|chosen to|will) (?:pursue|move forward with|proceed with|progress with) other candidates|"
    r"not (?:be )?(?:moving|move|progressing|proceeding) (?:forward )?with your (?:application|candidacy)|"
    r"not a close match|regret to inform|we are unable to (?:offer|move|progress)|not been (?:selected|shortlisted)|"
    r"(?:position|role) has (?:now )?been filled|unsuccessful|other candidates whose (?:experience|profile)|"
    r"will not be (?:moving|progressing|taking)", re.I)
INTERVIEW = re.compile(
    r"\binterview (?:invite|invitation|schedul\w*|slot|call|round|confirmation)|schedul\w* (?:an?|your|the) interview|"
    r"invite you (?:to|for) (?:an? )?(?:interview|discussion|conversation)|interview (?:with|for) (?:us|the)|"
    r"(?:first|technical|hr|hiring manager|final) round", re.I)
SHORTLIST = re.compile(
    r"short-?listed|next (?:round|step|stage) (?:of|in) (?:the|our) (?:process|hiring)|"
    r"(?:moved?|moving) (?:you )?forward (?:to|in) (?:the )?next|online (?:test|assessment)|coding (?:test|assessment)|"
    r"hackerrank|codility|would (?:like|love) to (?:speak|discuss|connect|talk|schedule)|"
    r"share your (?:updated )?(?:cv|resume)|(?:your|a) convenient time|your availability", re.I)
INTEREST = re.compile(
    r"expressed interest|showed interest|recruiters? (?:are|is) noticing|cv was downloaded|resume was downloaded|"
    r"application was viewed|viewed your (?:profile|application)|invited to apply|invites? you to apply|job invite|"
    r"you(?:'| a)re invited to apply|recruiter actions", re.I)
# Mass mailers and alerts: never a reply about one application.
BULK = re.compile(
    r"job alert|apply now|jobs? (?:for you|matching|that match)|new job|premium jobs|opening at|you may be a fit|"
    r"hot job|reviews|welcome|shared some google|verify|account creation|track your|hot tip|newsletter|steps left|"
    r"searching alone|christmas|secret to|role awaits|let your next job|discover|top companies|beware|introducing|"
    r"new jobs at|other jobs|jobs match your profile|starts here|real person|haven.?t applied|recommendations|"
    r"incomplete applications|talent community|exclusive opportunities|part.?time trainer", re.I)
PLATFORMS = {"naukri": "naukri", "foundit": "foundit", "linkedin": "linkedin", "iimjobs": "iimjobs",
             "hirist": "hirist", "indeed": "indeed", "instahyre": "instahyre", "glassdoor": "glassdoor",
             "shine": "shine", "cutshort": "cutshort"}


@dataclass
class Signal:
    on: str
    kind: str          # Interview, Shortlisted, Rejected, Recruiter interest
    company: str
    title: str
    site: str          # job site that sent it, or "company"
    subject: str


def _site(sender: str) -> str:
    dom = sender.split("@")[-1].lower()
    return next((v for k, v in PLATFORMS.items() if k in dom), "company")


def _kind(subject: str, body: str) -> str:
    head = f"{subject} {body[:2500]}"
    if REJECTED.search(head):
        return "Rejected"
    if INTERVIEW.search(head):
        return "Interview"
    if SHORTLIST.search(head):
        return "Shortlisted"
    if INTEREST.search(subject) or INTEREST.search(body[:600]):
        return "Recruiter interest"
    return ""


COMPANY_PATTERNS = [
    re.compile(r"viewed by ([A-Z][\w&.,'\- ]{1,50}?)$"),
    re.compile(r"your application (?:to|with|at) ([A-Z][\w&.,'\- ]{1,50}?)(?:\s*[-:|!]|$)"),
    re.compile(r"\brole at ([A-Z][\w&.,'\- ]{1,50}?)(?:\s+(?:Private|Pvt|Limited|Ltd)\b|[.!,]|$)"),
    re.compile(r"\b(?:with|at|to join) ([A-Z][\w&.'\-]+(?: [A-Z][\w&.'\-]+){0,3})(?=[.!,]| We | for | as )"),
]
TITLE_PATTERNS = [
    re.compile(r"following (?:opportunity|position|role|job)\s*:\s*(?:[A-Z]?\d[\w-]*\s+)?(.{4,90}?)\.\s"),
    re.compile(r"(?:interest in|applying for|applied for|application for) (?:our|the) (.{4,90}?) "
               r"(?:opportunity|position|role|job)\b"),
    re.compile(r"(?:invited to apply for|great match for our) (?:the )?(.{4,90}?) (?:role|position|at)\b"),
    re.compile(r"applying for the (.{4,90}) with "),
    re.compile(r"^\W*job \| (.{4,90}?) in \[", re.I),
]


def parse(sender: str, sender_name: str, subject: str, body: str, sent: str) -> Signal | None:
    if BULK.search(subject) or (SENT.search(subject) and not REJECTED.search(body[:2500])):
        return None
    kind = _kind(subject, body)
    if not kind:
        return None
    site = _site(sender)
    title = next((m[1].strip(" .:-") for p in TITLE_PATTERNS if (m := p.search(f"{subject}. {body[:2500]}"))), "")
    company = ""
    if site == "company":
        company = next((m[1].strip(" .,") for p in COMPANY_PATTERNS if (m := p.search(subject))), "") \
            or _company_from(sender_name, sender)
    else:
        company = next((m[1].strip(" .,") for p in COMPANY_PATTERNS[:3] if (m := p.search(subject))), "")
        if not company and sender_name and not any(k in sender_name.lower() for k in PLATFORMS):
            company = sender_name.strip(" .\"'")         # a recruiter writing through the site ("IZMO LTD.")
    return Signal(sent, kind, company[:60], title[:90], site, re.sub(r"\s+", " ", subject)[:140])


def read(login_email: str, app_password: str, days: int = 45) -> list[Signal]:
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
        st, d = box.search(None, "SINCE", since)
        nums = d[0].split() if st == "OK" and d and d[0] else []
        heads = []
        for i in range(0, len(nums), 200):          # headers in batches, bodies only for likely replies
            st, data = box.fetch(b",".join(nums[i:i + 200]), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            heads += [(x[0].split()[0], x[1]) for x in (data if st == "OK" else []) if isinstance(x, tuple)]
        out: list[Signal] = []
        for num, raw in heads:
            head = email.message_from_bytes(raw)
            name, sender = email.utils.parseaddr(_header(head, "From"))
            subject = re.sub(r"\s+", " ", _header(head, "Subject"))
            if BULK.search(subject):
                continue
            if _site(sender) != "company" and not re.match(r"\W*job \|", subject, re.I) \
                    and not any(r.search(subject) for r in (REJECTED, INTERVIEW, SHORTLIST, INTEREST)):
                continue          # a job site's mail is kept only when its subject says what it is
            if any(x in sender.lower() for x in ("google.com", "ambitionbox", "medium.com", "substack")):
                continue
            st, data = box.fetch(num, "(BODY.PEEK[])")
            if st != "OK" or not data or not isinstance(data[0], tuple):
                continue
            msg = email.message_from_bytes(data[0][1])
            html, text = _bodies(msg)
            body = " ".join((text or _plain(html or "")).split())
            try:
                sent = parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except (TypeError, ValueError):
                sent = ""
            sig = parse(sender, name, subject, body, sent)
            if sig:
                out.append(sig)
        return out
    finally:
        try:
            box.logout()
        except (imaplib.IMAP4.error, OSError):
            pass
