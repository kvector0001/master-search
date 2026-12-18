"""How far a Bengaluru (or other home-city) job is from the candidate's home, in road km.

No API key and nothing called during a run:
  config/city_places.csv     areas and tech parks with their map positions (public, shared)
  config/company_offices.csv each company's offices in the city, the main one marked (public)
  DATA/<id>/distances.csv    road km from home to each place, worked out once by the `distances`
                             command with OpenStreetMap's free route service (personal, never in git)
The office used: a place the job's location or ad names, else the company's main office.
"""
from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLACES = ROOT / "config" / "city_places.csv"
OFFICES = ROOT / "config" / "company_offices.csv"
DISTANCES = "distances.csv"
ROUTER = "https://router.project-osrm.org/table/v1/driving/"   # OpenStreetMap routing (OSRM), keyless
ROAD_FACTOR = 1.4        # straight line -> rough road km, used only until the road km is worked out


@dataclass(frozen=True)
class Place:
    name: str
    city: str
    names: tuple[str, ...]
    lat: float
    lon: float


@lru_cache(maxsize=None)
def places(path: str = str(PLACES)) -> tuple[Place, ...]:
    if not Path(path).is_file():
        return ()
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            names = tuple(n.strip() for n in [r["place"], *(r.get("also") or "").split("|")] if n.strip())
            out.append(Place(r["place"].strip(), r["city"].strip().casefold(), names,
                             float(r["lat"]), float(r["lon"])))
    # Longest names first, so "Bagmane Tech Park" wins over a shorter place inside the same text.
    return tuple(sorted(out, key=lambda p: -max(len(n) for n in p.names)))


@lru_cache(maxsize=None)
def offices(path: str = str(OFFICES)) -> dict[str, list[tuple[str, bool]]]:
    """company key -> [(place, main)], main office first."""
    out: dict[str, list[tuple[str, bool]]] = {}
    if not Path(path).is_file():
        return out
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            main = (r.get("main") or "").strip().lower() in ("yes", "y", "1", "true")
            out.setdefault(company_key(r["company"]), []).append((r["place"].strip(), main))
    for k in out:
        out[k].sort(key=lambda o: not o[1])
    return out


LEGAL = {"ltd", "limited", "pvt", "private", "llc", "inc", "pjsc", "psc", "plc", "co", "company",
         "group", "india", "corp", "corporation", "the", "technologies", "technology", "solutions",
         "services", "software", "systems", "global", "bank", "&"}


def company_key(name: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9&]+", (name or "").casefold().replace(".", "")) if w not in LEGAL]
    return " ".join(words)


def find_place(text: str, city: str) -> Place | None:
    """The first known place of the city that the text names (whole words)."""
    for p in places():
        if p.city != city:
            continue
        if any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text or "", re.I) for n in p.names):
            return p
    return None


def read_distances(folder: Path) -> dict[str, float]:
    path = folder / DISTANCES
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        return {r["place"]: float(r["road_km"]) for r in csv.DictReader(f) if r.get("road_km")}


def straight_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def for_job(job, candidate, bucket: str) -> str:
    """'6 km (Whitefield)', '9 km (main office, Bagmane Tech Park; 3 offices)', or '' when the job is
    not in a home city or no office is known."""
    for area in candidate.prefs.location.near_home:
        if area.home_lat is None or area.home_lon is None:
            continue
        city = area.city.casefold()
        from .rules import CITY_NAMES
        names = CITY_NAMES.get(city, [city])
        if bucket == "remote" or not any(re.search(rf"\b{n}\b", job.location or "", re.I) for n in names):
            continue
        road = read_distances(candidate.folder)
        named = find_place(job.location, city) or _only_place(job.description, city)
        if named:
            return _km(named, area, road) + f" ({named.name})"
        known = offices().get(company_key(job.company), [])
        here = sorted(((name, main) for name, main in known if _place(name, city)), key=lambda x: not x[1])
        if here:
            place = _place(here[0][0], city)
            extra = f"; {len(here)} offices" if len(here) > 1 else ""
            return _km(place, area, road) + f" ({'main office, ' if len(here) > 1 else ''}{place.name}{extra})"
    return ""


def _only_place(text: str, city: str) -> Place | None:
    """A place the ad names, when it names exactly one."""
    found = {p.name for p in places() if p.city == city
             and any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text or "", re.I) for n in p.names)}
    return _place(found.pop(), city) if len(found) == 1 else None


def _place(name: str, city: str) -> Place | None:
    return next((p for p in places() if p.city == city and p.name.casefold() == name.casefold()), None)


def _km(place: Place | None, area, road: dict[str, float]) -> str:
    if place is None:
        return ""
    if place.name in road:
        return f"{road[place.name]:.0f} km"
    return f"~{straight_km(area.home_lat, area.home_lon, place.lat, place.lon) * ROAD_FACTOR:.0f} km"


def work_out(candidate, fetch) -> int:
    """Road km from home to every place of the home cities, by OpenStreetMap routing; saved to
    DATA/<id>/distances.csv. `fetch(url) -> json`. Returns how many places were worked out."""
    rows = read_distances(candidate.folder)
    done = 0
    for area in candidate.prefs.location.near_home:
        if area.home_lat is None:
            continue
        todo = [p for p in places() if p.city == area.city.casefold() and p.name not in rows]
        for i in range(0, len(todo), 90):          # the public router takes up to 100 points a call
            batch = todo[i:i + 90]
            coords = ";".join([f"{area.home_lon},{area.home_lat}"] + [f"{p.lon},{p.lat}" for p in batch])
            data = fetch(f"{ROUTER}{coords}?sources=0&annotations=distance")
            for p, metres in zip(batch, data["distances"][0][1:]):
                if metres is not None:
                    rows[p.name] = round(metres / 1000, 1)
                    done += 1
    with (candidate.folder / DISTANCES).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["place", "road_km"])
        w.writerows(sorted(rows.items()))
    return done
