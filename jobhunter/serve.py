"""The jobs pages on http://127.0.0.1:8000 (this laptop only), read fresh on every visit (25 Dec 2026).

The laptop page sends its "Mark applied" and "Skip" marks here (POST /marks/<id>), so they are kept
on the laptop, not only in one browser: applied jobs go to applied.csv as "applied by you" (the page,
the phone site, the bot and the Applied-jobs sheet all see them), skips to output/skipped.json.
Only this laptop can reach the server, and only pages it served itself may send marks.
"""
from __future__ import annotations

import http.server
import json
import threading
from datetime import date

from .config import load_candidate, load_settings

PORT = 8000
ORIGIN = f"http://127.0.0.1:{PORT}"
PAGES = {"pr": "PR-MS", "vector": "Vector-MS"}
_lock = threading.Lock()


def skipped_path(settings, candidate_id: str):
    return settings.output(candidate_id) / "skipped.json"


def load_skipped(settings, candidate_id: str) -> dict[str, str]:
    p = skipped_path(settings, candidate_id)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except ValueError:
        return {}


def save_marks(candidate_id: str, applied: list[str], skipped: list[str], unskipped: list[str]) -> str:
    from . import report
    from .__main__ import _sync_sheets, record_applied
    settings = load_settings()
    c = load_candidate(candidate_id, settings)
    with _lock:
        n = record_applied(settings, c, [u for u in applied if u.startswith("http")])
        skips = load_skipped(settings, c.id)
        before = dict(skips)
        for u in skipped:
            if u.startswith("http"):
                skips.setdefault(u, date.today().isoformat())
        for u in unskipped:
            skips.pop(u, None)
        if skips != before:
            p = skipped_path(settings, c.id)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(skips, indent=0), encoding="utf-8")
        if n or skips != before:
            report.write(settings, c)
        if n:
            _sync_sheets(settings, [c])
    return f"{n} applied, {len(skips) - len(before)} skips"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0].strip("/").lower()
        settings = load_settings()
        if path == "":
            body = b'<h2>Master Search</h2><p><a href="/pr">PR jobs</a></p><p><a href="/vector">Vector jobs</a></p>'
        elif path in PAGES and (f := settings.output(PAGES[path]) / "jobs.html").is_file():
            body = f.read_bytes()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) != 2 or parts[0] != "marks" or parts[1] not in PAGES.values() \
                or self.headers.get("Origin") != ORIGIN:
            self.send_error(403)
            return
        try:
            data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 2_000_000)))
            msg = save_marks(parts[1], list(data.get("applied") or []), list(data.get("skipped") or []),
                             list(data.get("unskipped") or []))
        except Exception as e:
            self.send_error(500, f"{type(e).__name__}")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True, "saved": msg}).encode())

    def log_message(self, *a):
        pass


def main() -> None:
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
