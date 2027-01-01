"""The phone site: each candidate's jobs page, encrypted, pushed to the gh-pages branch of the public repo.

GitHub Pages sites are public, so nothing is published in clear text. Each page is encrypted with
its own random key (AES-256-GCM). That key is then locked once per PIN that may open it, with a
key made from the PIN by PBKDF2-SHA256 (600,000 rounds, so every guess is slow). The admin PIN
opens every page; a candidate's own PIN opens only theirs. PINs live outside the project in
%LOCALAPPDATA%\\MasterSearch\\publish_pins.env and are never uploaded:

    ADMIN_PIN=<pin>
    PIN_PR-MS=...          (optional, one line per candidate)

The browser decrypts with its built-in Web Crypto; nothing is sent anywhere. The published copy
uses the candidate id, not the full name, and has no apply buttons (applying stays on the laptop).
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from . import report
from .config import Candidate, ConfigError, Settings

ROUNDS = 600_000
REPO = "git@github-personal:kvector0001/master-search.git"
BRANCH = "gh-pages"     # the site has its own branch; the code is on main


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _pin_key(pin: str, salt: bytes) -> bytes:
    return PBKDF2HMAC(SHA256(), 32, salt, ROUNDS).derive(pin.encode())


def seal(html: str, pins: dict[str, str], salts: dict[str, bytes] | None = None) -> dict:
    """{'data': AES-GCM of the page, 'locks': the page key locked once per PIN}.

    `salts` keeps each PIN's salt the same from day to day, so a phone that remembers the
    PIN-made key still opens tomorrow's page without asking again."""
    page_key, iv = AESGCM.generate_key(256), os.urandom(12)
    data = AESGCM(page_key).encrypt(iv, html.encode("utf-8"), None)
    locks = []
    for who, pin in pins.items():
        salt, liv = (salts or {}).get(who) or os.urandom(16), os.urandom(12)
        locks.append({"who": who, "salt": _b64(salt), "iv": _b64(liv),
                      "key": _b64(AESGCM(_pin_key(pin, salt)).encrypt(liv, page_key, None))})
    return {"rounds": ROUNDS, "iv": _b64(iv), "data": _b64(data), "locks": locks}


def unseal(box: dict, pin: str) -> str:
    """The page, for tests (the browser does the same with Web Crypto)."""
    for lock in box["locks"]:
        try:
            key = AESGCM(_pin_key(pin, base64.b64decode(lock["salt"]))).decrypt(
                base64.b64decode(lock["iv"]), base64.b64decode(lock["key"]), None)
        except Exception:
            continue
        return AESGCM(key).decrypt(base64.b64decode(box["iv"]), base64.b64decode(box["data"]), None).decode()
    raise ValueError("wrong PIN")


def read_pins(settings: Settings) -> dict[str, str]:
    path = settings.runtime_dir / "publish_pins.env"
    if not path.is_file():
        raise ConfigError(f"{path} is missing. Create it with a line ADMIN_PIN=<pin>.")
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            if v.strip():
                pins[k.strip()] = v.strip()
    if "ADMIN_PIN" not in pins:
        raise ConfigError(f"{path}: needs ADMIN_PIN=<pin>")
    return pins


def build_site(settings: Settings, candidates: list[Candidate], folder: Path) -> list[str]:
    """Write index.html and one locked <id>.html per candidate into `folder`. Returns the ids."""
    pins = read_pins(settings)
    folder.mkdir(parents=True, exist_ok=True)
    salt_file = settings.runtime_dir / "publish_salts.json"
    saved = json.loads(salt_file.read_text(encoding="utf-8")) if salt_file.is_file() else {}
    ids = []
    for c in candidates:
        allowed = {"admin": pins["ADMIN_PIN"]}
        if own := pins.get(f"PIN_{c.id}"):
            allowed[c.id] = own
        salts = {who: base64.b64decode(saved[f"{c.id}:{who}"]) if f"{c.id}:{who}" in saved
                 else os.urandom(16) for who in allowed}
        saved.update({f"{c.id}:{who}": _b64(v) for who, v in salts.items()})
        box = seal(report.build(settings, c, public=True), allowed, salts)
        blob = json.dumps(box).replace("<", "\\u003c")
        (folder / f"{c.id}.html").write_text(
            LOCKED.replace("__APP__", APP_HEAD).replace("__ID__", c.id).replace("__BOX__", blob), encoding="utf-8")
        ids.append(c.id)
    salt_file.write_text(json.dumps(saved, indent=1), encoding="utf-8")
    links = "\n".join(f'<a class="who" href="{i}.html">{i.split("-")[0]}<span>{i}</span></a>' for i in ids)
    (folder / "index.html").write_text(
        INDEX.replace("__APP__", APP_HEAD).replace("__LINKS__", links).replace("__BUILT__", datetime.now().strftime("%d %b %Y, %H:%M")),
        encoding="utf-8")
    (folder / ".nojekyll").write_text("", encoding="utf-8")
    write_app_files(folder)
    return ids


# ---------- install as an app (1 Jan 2027: the phone offered only a shortcut) ----------
# A web-app manifest, icons and a small service worker let Chrome offer "Install app" and iPhone
# "Open as Web App". An installed app also keeps its stored PIN key: browsers clear a plain
# site's storage more readily. The service worker only keeps a copy of the (encrypted) pages,
# so the last copy opens without a network; it never sees a PIN or the page key.

MANIFEST = {
    "name": "Job shortlists", "short_name": "Jobs", "start_url": "./", "scope": "./",
    "display": "standalone", "background_color": "#f5f6f8", "theme_color": "#2456c9",
    "icons": [{"src": f"icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any maskable"}
              for n in (192, 512)],
}

SERVICE_WORKER = """// Master Search phone site: network first, the last copy when offline (pages are encrypted).
const CACHE = 'ms-pages-v1';
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET' || new URL(e.request.url).origin !== location.origin) return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); }
    return r;
  }).catch(() => caches.match(e.request)));
});
"""

APP_HEAD = ('<link rel="manifest" href="manifest.webmanifest"><meta name="theme-color" content="#2456c9">'
            '<link rel="apple-touch-icon" href="icon-192.png"><meta name="mobile-web-app-capable" content="yes">'
            '<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Jobs">'
            "<script>if('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');</script>")


def _png(n: int) -> bytes:
    """The app icon: a white job card with two lines on the site's blue, inside the safe zone."""
    import struct
    import zlib
    blue, white, pale = (36, 86, 201), (255, 255, 255), (190, 205, 240)
    rows = []
    for y in range(n):
        row = bytearray([0])
        for x in range(n):
            fx, fy = x / n, y / n
            c = blue
            if 0.27 <= fx <= 0.73 and 0.31 <= fy <= 0.69:
                c = white
                if 0.34 <= fx <= 0.66 and (0.41 <= fy <= 0.46 or 0.53 <= fy <= 0.58 and fx <= 0.56):
                    c = pale
            elif 0.42 <= fx <= 0.58 and 0.25 <= fy < 0.31 and not (0.46 <= fx <= 0.54 and fy >= 0.27):
                c = white                           # the card's handle: a small job bag
            row += bytes(c)
        rows.append(bytes(row))
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


def write_app_files(folder: Path) -> None:
    (folder / "manifest.webmanifest").write_text(json.dumps(MANIFEST, indent=1), encoding="utf-8")
    (folder / "sw.js").write_text(SERVICE_WORKER, encoding="utf-8")
    for n in (192, 512):
        (folder / f"icon-{n}.png").write_bytes(_png(n))


def _git(folder: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)
    if out.returncode:
        raise ConfigError(f"git {' '.join(args)} failed: {(out.stderr or out.stdout).strip()[:300]}")
    return out.stdout


def publish(settings: Settings, candidates: list[Candidate]) -> str:
    """Rebuild the locked site and push it. The site repo keeps only the latest version."""
    folder = settings.runtime_dir / "publish"
    if not (folder / ".git").is_dir():
        folder.mkdir(parents=True, exist_ok=True)
        _git(folder, "init", "-q", "-b", BRANCH)
        _git(folder, "config", "user.name", "kvector0001")
        _git(folder, "config", "user.email", "kvector0001@users.noreply.github.com")
        _git(folder, "remote", "add", "origin", REPO)
    for old in folder.glob("*.html"):
        old.unlink()
    ids = build_site(settings, candidates, folder)
    _git(folder, "add", "-A")
    # One commit, replaced each time: old encrypted versions are not kept in the history.
    _git(folder, "commit", "-q", "--allow-empty", "--amend", "-m", "Job pages (encrypted)") \
        if _has_commit(folder) else _git(folder, "commit", "-q", "-m", "Job pages (encrypted)")
    _git(folder, "push", "-q", "--force", "origin", BRANCH)
    return f"published {', '.join(ids)}"


def _has_commit(folder: Path) -> bool:
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "-q", "--verify", "HEAD"],
                          capture_output=True).returncode == 0


INDEX = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">__APP__<title>Job shortlists</title>
<style>body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f5f6f8;color:#1b1f24}
main{max-width:480px;margin:0 auto;padding:32px 20px}h1{font-size:22px;margin:0 0 4px}p{color:#5b6573;margin:0 0 24px}
.who{display:flex;justify-content:space-between;align-items:center;background:#fff;border:1px solid #d9dee5;
border-radius:12px;padding:18px 20px;margin-bottom:12px;font-size:20px;font-weight:600;color:#1b1f24;text-decoration:none}
.who span{font-size:13px;font-weight:400;color:#5b6573}.who:active{background:#eef2f7}</style></head>
<body><main><h1>Job shortlists</h1><p>Pick a person, then enter the PIN. Updated __BUILT__.</p>
__LINKS__
</main></body></html>
"""

LOCKED = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">__APP__<title>Jobs - __ID__</title>
<style>body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f5f6f8;color:#1b1f24}
main{max-width:360px;margin:0 auto;padding:48px 20px;text-align:center}h1{font-size:22px;margin:0 0 20px}
input{font-size:24px;letter-spacing:6px;text-align:center;width:100%;box-sizing:border-box;padding:12px;
border:1px solid #c3cad3;border-radius:10px}button{margin-top:14px;width:100%;padding:12px;font-size:17px;border:0;
border-radius:10px;background:#2456c9;color:#fff}#msg{color:#b42318;min-height:24px;margin-top:12px}
label{display:block;margin-top:14px;color:#5b6573;font-size:14px}a{color:#2456c9}</style></head>
<body><main><h1>__ID__</h1>
<form id="f"><input id="pin" type="password" inputmode="numeric" autocomplete="current-password" placeholder="PIN" autofocus>
<label><input id="keep" type="checkbox" checked style="width:auto"> Remember on this phone</label>
<button>Open</button></form><div id="msg"></div><p><a href="./">All people</a></p></main>
<script>
const BOX = __BOX__, ID = '__ID__', STORE = 'ms-key:' + ID;
const b = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
// The page replaces this one only once, and only after this lock page has fully loaded: writing it
// twice, or while this page is still being read, mixes the two pages (lock-page styles, "D already declared").
let opening = false;
async function openWith(raw) {
  if (opening) return;
  opening = true;
  try {
    const k = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
    const html = new TextDecoder().decode(await crypto.subtle.decrypt({name: 'AES-GCM', iv: b(BOX.iv)}, k, b(BOX.data)));
    if (document.readyState !== 'complete') await new Promise(r => addEventListener('load', r, {once: true}));
    await new Promise(r => setTimeout(r, 0));
    document.open(); document.write(html); document.close();
  } catch (e) { opening = false; throw e; }
}
// Try a PIN-made key on every lock; returns the page key or null.
async function tryLockKey(raw) {
  const k = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
  for (const l of BOX.locks) {
    try { return new Uint8Array(await crypto.subtle.decrypt({name: 'AES-GCM', iv: b(l.iv)}, k, b(l.key))); } catch (e) {}
  }
  return null;
}
async function unlock(pin) {
  const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveBits']);
  for (const l of BOX.locks) {
    const raw = new Uint8Array(await crypto.subtle.deriveBits(
      {name: 'PBKDF2', salt: b(l.salt), iterations: BOX.rounds, hash: 'SHA-256'}, base, 256));
    const page = await tryLockKey(raw);
    if (page) return {raw, page};
  }
  return null;
}
document.getElementById('f').onsubmit = async e => {
  e.preventDefault(); if (opening) return; const msg = document.getElementById('msg'); msg.style.color = '#5b6573'; msg.textContent = 'Opening…';
  const got = await unlock(document.getElementById('pin').value);
  if (!got) { msg.style.color = '#b42318'; msg.textContent = 'Wrong PIN'; return; }
  if (document.getElementById('keep').checked) await remember(btoa(String.fromCharCode(...got.raw)));
  await openWith(got.page);
};
// The PIN-made key is kept twice (localStorage and IndexedDB) and the browser is asked to keep this
// site's storage, so a cleared or evicted copy does not mean typing the PIN again (1 Jan 2027).
function db() {
  return new Promise((ok, no) => { const r = indexedDB.open('ms-keys', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('k'); r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
}
async function dbDo(mode, fn) {
  try { const d = await db(); return await new Promise(ok => { const q = fn(d.transaction('k', mode).objectStore('k'));
    q.onsuccess = () => ok(q.result || null); q.onerror = () => ok(null); }); } catch (e) { return null; }
}
async function remember(v) {
  try { localStorage.setItem(STORE, v); } catch (e) {}
  await dbDo('readwrite', s => s.put(v, STORE));
  try { if (navigator.storage && navigator.storage.persist) await navigator.storage.persist(); } catch (e) {}
}
async function forget() {
  try { localStorage.removeItem(STORE); } catch (e) {}
  await dbDo('readwrite', s => s.delete(STORE));
}
// Remembered on this phone: opens at once, also after daily updates (the PIN's salt stays the same).
(async () => {
  let saved = null;
  try { saved = localStorage.getItem(STORE); } catch (e) {}
  saved = saved || await dbDo('readonly', s => s.get(STORE));
  if (!saved) return;
  const p = await tryLockKey(b(saved));
  if (p) { await remember(saved); await openWith(p); } else await forget();
})();
</script></body></html>
"""
