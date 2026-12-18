"""Polite HTTP: waits between requests, follows robots.txt, stops at the first block (D6)."""
from __future__ import annotations

import random
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

AGENT = "MasterSearch"
# Documented public job-feed APIs, meant to be called by programs.
PUBLIC_APIS = {"boards-api.greenhouse.io", "api.lever.co", "api.eu.lever.co",
               "api.ashbyhq.com", "api.smartrecruiters.com"}


class Blocked(Exception):
    """The site refused us. Never retried or worked around; reported to the human."""


class Web:
    def __init__(self, delay: tuple[float, float], client: httpx.Client | None = None,
                 sleep=time.sleep):
        self.delay, self._sleep = delay, sleep
        self._client = client or httpx.Client(
            timeout=40, follow_redirects=True,
            headers={"User-Agent": f"Mozilla/5.0 (compatible; {AGENT}/1.0; personal job search)"})
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser] = {}
        self._refused: dict[str, str] = {}  # host -> reason, for the rest of this run

    def get(self, url: str, **kw) -> httpx.Response:
        return self._request("GET", url, **kw)

    def post(self, url: str, **kw) -> httpx.Response:
        return self._request("POST", url, **kw)

    def _request(self, method: str, url: str, **kw) -> httpx.Response:
        host = urlsplit(url).netloc
        crawl_delay = 0.0
        if host not in PUBLIC_APIS:
            rules = self._rules(url)
            if not rules.can_fetch(AGENT, url):
                raise Blocked(f"{host} does not allow automated reading (robots.txt)")
            crawl_delay = float(rules.crawl_delay(AGENT) or 0)
        return self._send(method, url, crawl_delay, **kw)

    def _rules(self, url: str) -> RobotFileParser:
        parts = urlsplit(url)
        if parts.netloc not in self._robots:
            r = self._send("GET", f"{parts.scheme}://{parts.netloc}/robots.txt", 0, ok=(400, 404, 410))   # RFC 9309: a 4xx answer means no rules
            rules = RobotFileParser()
            is_text = r.status_code == 200 and "html" not in r.headers.get("content-type", "")
            rules.parse(r.text.splitlines() if is_text else [])
            self._robots[parts.netloc] = rules
        return self._robots[parts.netloc]

    def _send(self, method, url, crawl_delay, ok=(), **kw) -> httpx.Response:
        host = urlsplit(url).netloc
        if host in self._refused:
            raise Blocked(self._refused[host])
        if host in self._last:
            wait = max(random.uniform(*self.delay), crawl_delay)
            self._sleep(max(0.0, self._last[host] + wait - time.monotonic()))
        try:
            r = self._client.request(method, url, **kw)
        finally:
            self._last[host] = time.monotonic()
        if r.status_code in (401, 403, 429, 503) or "captcha" in str(r.url).lower():
            self._refused[host] = f"{host} refused automated access (HTTP {r.status_code})"
            raise Blocked(self._refused[host])
        if r.status_code not in ok:
            r.raise_for_status()
        return r
