"""Fetch NFL schedule, results, betting lines and team pass rates from ESPN's public API.

Responses are cached as JSON in data/. A finished season is cached for good; the
current season and team stats expire after CACHE_TTL seconds or on refresh=True.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import requests

from .teams import TEAMS

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
ODDS = ("https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/"
        "events/{id}/competitions/{id}/odds")
FIRST_SEASON = 2021                 # first 17-game / 18-week season
TEAM_STATS = ("https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/"
              "seasons/{year}/types/2/teams/{team_id}/statistics")
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CACHE_TTL = 30 * 60
REGULAR_SEASON_WEEKS = 18
HEADERS = {"User-Agent": "nfl-playoff-odds/1.0"}


@dataclass
class Game:
    id: str
    week: int
    date: str                    # ISO-8601 UTC kickoff
    time_valid: bool             # False while the NFL hasn't set the kickoff time
    home: str
    away: str
    completed: bool
    home_score: int | None
    away_score: int | None
    neutral: bool
    indoor: bool | None          # ESPN venue flag
    venue: str
    spread_home: float | None    # home team's line; negative = home favored
    over_under: float | None
    spread_text: str | None      # e.g. "KC -3.5"


def get_json(url: str, params: dict | None = None, timeout: float = 20, tries: int = 3) -> dict:
    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if attempt == tries - 1:
                raise
            time.sleep(1 + attempt)


def _cached(path: Path, ttl: float | None, refresh: bool, fetch):
    if path.exists() and not refresh:
        if ttl is None or time.time() - path.stat().st_mtime < ttl:
            return json.loads(path.read_text(encoding="utf-8"))
    data = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def _parse_event(ev: dict, week: int) -> Game | None:
    comp = ev["competitions"][0]
    sides = {c["homeAway"]: c for c in comp["competitors"]}
    home, away = sides["home"]["team"]["abbreviation"], sides["away"]["team"]["abbreviation"]
    if home not in TEAMS or away not in TEAMS:
        return None
    completed = bool(comp["status"]["type"].get("completed"))
    spread = ou = text = None
    odds = comp.get("odds") or []
    if odds and not completed:
        o = odds[0]
        text = o.get("details")
        ou = o.get("overUnder")
        spread = o.get("spread")
        if spread is None and text:
            spread = _spread_from_details(text, home)
        if spread is not None:
            spread = float(spread)
    venue = comp.get("venue") or {}
    return Game(
        id=str(ev["id"]),
        week=week,
        date=comp.get("date") or ev["date"],
        time_valid=bool(comp.get("timeValid", True)),
        home=home,
        away=away,
        completed=completed,
        home_score=int(sides["home"]["score"]) if completed else None,
        away_score=int(sides["away"]["score"]) if completed else None,
        neutral=bool(comp.get("neutralSite")),
        indoor=venue.get("indoor"),
        venue=venue.get("fullName", ""),
        spread_home=spread,
        over_under=float(ou) if ou is not None else None,
        spread_text=text,
    )


def _spread_from_details(text: str, home: str) -> float | None:
    """'KC -3.5' -> home line. 'EVEN'/'PK' -> 0."""
    parts = text.split()
    if len(parts) != 2:
        return 0.0 if text.upper() in ("EVEN", "PK", "PICK") else None
    fav, line = parts
    try:
        line = float(line)
    except ValueError:
        return None
    return line if fav == home else -line


def _fetch_week(year: int, week: int) -> dict:
    return get_json(SCOREBOARD, {"dates": year, "seasontype": 2, "week": week})


def fetch_season(year: int, refresh: bool = False, final: bool = False) -> list[Game]:
    """All regular-season games for a season (year = the season's starting year)."""
    ttl = None if final else CACHE_TTL

    def fetch():
        with ThreadPoolExecutor(max_workers=6) as pool:
            weeks = list(pool.map(lambda w: _fetch_week(year, w), range(1, REGULAR_SEASON_WEEKS + 1)))
        return {"weeks": weeks}

    raw = _cached(DATA_DIR / f"season_{year}.json", ttl, refresh, fetch)
    games = []
    for week, data in enumerate(raw["weeks"], start=1):
        for ev in data.get("events", []):
            g = _parse_event(ev, week)
            if g:
                games.append(g)
    games.sort(key=lambda g: (g.date, g.id))
    return games


def current_season_year() -> int:
    data = get_json(SCOREBOARD)
    return int(data["season"]["year"])


def available_seasons(current: int) -> list[int]:
    return list(range(FIRST_SEASON, current + 1))


def _american(x) -> float | None:
    try:
        return float(str(x).replace("+", ""))
    except (TypeError, ValueError):
        return None


def parse_line(item: dict) -> dict:
    """Opening/closing home spread and total from one core-API odds item."""
    home = item.get("homeTeamOdds") or {}
    out = {}
    for when in ("open", "close"):
        ps = ((home.get(when) or {}).get("pointSpread") or {})
        total = (((item.get(when) or {}).get("total")) or {})
        out[f"{when}_spread"] = _american(ps.get("american") or ps.get("alternateDisplayValue"))
        out[f"{when}_total"] = _american(total.get("american") or total.get("alternateDisplayValue"))
    if out["close_spread"] is None and item.get("spread") is not None:
        out["close_spread"] = float(item["spread"])
    if out["open_spread"] is None:
        out["open_spread"] = out["close_spread"]
    out["provider"] = (item.get("provider") or {}).get("name")
    return out


def fetch_lines(year: int, games: list[Game]) -> dict[str, dict]:
    """Opening and closing lines for completed games (ESPN core API, one call per game).
    Cached in data/lines_{year}.json and extended as more games finish."""
    path = DATA_DIR / f"lines_{year}.json"
    have = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = [g.id for g in games if g.completed and g.id not in have]

    def one(gid):
        try:
            d = get_json(ODDS.format(id=gid))
        except requests.RequestException:
            return gid, None
        items = d.get("items") or []
        return gid, parse_line(items[0]) if items else {}

    if todo:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for gid, line in pool.map(one, todo):
                if line is not None:          # {} = ESPN has no line; cache that too
                    have[gid] = line
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(have), encoding="utf-8")
    return have


def team_ids(year: int, refresh: bool = False) -> dict[str, str]:
    """ESPN numeric team id by abbreviation, read from the cached season."""
    raw = json.loads((DATA_DIR / f"season_{year}.json").read_text(encoding="utf-8"))
    ids = {}
    for data in raw["weeks"]:
        for ev in data.get("events", []):
            for c in ev["competitions"][0]["competitors"]:
                ids[c["team"]["abbreviation"]] = str(c["team"]["id"])
    return ids


def parse_team_meta(raw: dict) -> dict[str, dict]:
    """Short name, colors and logo URLs per team from raw scoreboard weeks."""
    meta: dict[str, dict] = {}
    for data in raw["weeks"]:
        for ev in data.get("events", []):
            for c in ev["competitions"][0]["competitors"]:
                t = c["team"]
                a = t.get("abbreviation")
                if a not in TEAMS or a in meta:
                    continue
                meta[a] = {
                    "short": t.get("shortDisplayName") or t.get("name") or a,
                    "color": "#" + (t.get("color") or "666666"),
                    "alt_color": "#" + (t.get("alternateColor") or "999999"),
                    "logo": t.get("logo"),
                    "logo_dark": t.get("logoDark"),
                }
    return meta


def team_meta(year: int) -> dict[str, dict]:
    raw = json.loads((DATA_DIR / f"season_{year}.json").read_text(encoding="utf-8"))
    return parse_team_meta(raw)


LOGO_URL = "https://a.espncdn.com/combiner/i?img=/i/teamlogos/nfl/{variant}/{abbr}.png&h=96&w=96"


def logo_path(abbr: str, dark: bool = False) -> Path | None:
    """Local 96 px logo, downloaded from ESPN on first use. None if unavailable."""
    if abbr not in TEAMS:
        return None
    path = DATA_DIR / "logos" / f"{abbr}{'-dark' if dark else ''}.png"
    if path.exists() and path.stat().st_size > 0:
        return path
    try:
        url = LOGO_URL.format(variant="500-dark" if dark else "500", abbr=abbr.lower())
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        if not r.headers.get("Content-Type", "").startswith("image/"):
            return None
    except requests.RequestException:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(r.content)
    return path


def prefetch_logos() -> None:
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda args: logo_path(*args), [(a, d) for a in TEAMS for d in (False, True)]))


def fetch_pass_rates(year: int, refresh: bool = False) -> dict[str, float]:
    """Pass attempts / (pass + rush attempts) per team. Missing teams are omitted."""
    ids = team_ids(year)

    def one(abbr):
        try:
            d = get_json(TEAM_STATS.format(year=year, team_id=ids[abbr]))
        except (requests.RequestException, KeyError):
            return abbr, None
        stats = {}
        for cat in d.get("splits", {}).get("categories", []):
            for s in cat.get("stats", []):
                stats.setdefault((cat["name"], s["name"]), s.get("value"))
        pa = stats.get(("passing", "passingAttempts"))
        ra = stats.get(("rushing", "rushingAttempts"))
        if not pa or not ra:
            return abbr, None
        return abbr, pa / (pa + ra)

    def fetch():
        with ThreadPoolExecutor(max_workers=8) as pool:
            return {a: r for a, r in pool.map(one, [a for a in TEAMS if a in ids]) if r is not None}

    return _cached(DATA_DIR / f"pass_rates_{year}.json", 12 * 3600, refresh, fetch)


def games_to_dicts(games: list[Game]) -> list[dict]:
    return [asdict(g) for g in games]
