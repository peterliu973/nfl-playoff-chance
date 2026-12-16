"""Game-day weather from Open-Meteo, and its effect on each offense.

Games within FORECAST_DAYS use the hourly forecast for the kickoff window (or, when
replaying a past week, the observed weather from the ERA5 archive as a stand-in for
the forecast). Later games use climatology: the same calendar window and kickoff hours
over the CLIMATE_YEARS seasons before. Either way we average the *effects* over the sampled hours,
so climatology yields expected penalties (e.g. 30% chance of heavy snow -> 30% of
the precipitation penalty) rather than the penalty of an average day.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import numpy as np
import requests

from .espn import DATA_DIR, HEADERS, Game, get_json
from .teams import TEAMS, Team

log = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
HOURLY = "temperature_2m,wind_speed_10m,precipitation,snowfall"
FORECAST_DAYS = 10
CLIMATE_YEARS = 5
ARCHIVE_START = "2016-09-01"   # earliest replayable season (2021) minus CLIMATE_YEARS
SEASON_MONTHS = ("09", "10", "11", "12", "01")
CLIMATE_WINDOW_DAYS = 10       # +/- days around the game's calendar date
GAME_HOURS = 3                 # hours sampled from kickoff

# --- Effect sizes (points per offense) -------------------------------------------
WIND_THRESHOLD_MPH = 15.0
WIND_PTS_PER_MPH = 0.25        # per mph over threshold, scaled by pass rate / league pass rate
COLD_THRESHOLD_F = 32.0
COLD_PTS_PER_DEG = 0.05        # per degree F below threshold, both teams
WARM_TEAM_COLD_F = 40.0
WARM_TEAM_COLD_PTS = 0.75      # extra penalty for dome / warm-climate teams playing in the cold
HEAVY_PRECIP_MM_H = 2.0
HEAVY_SNOW_CM_H = 0.1
PRECIP_PTS = 1.5               # each team
BASE_SD = 13.5
PRECIP_SD = 14.5


def _params(team: Team) -> dict:
    return {"latitude": team.lat, "longitude": team.lon, "hourly": HOURLY,
            "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "timezone": "UTC"}


def _hourly_rows(data: dict) -> dict[str, tuple]:
    h = data["hourly"]
    return {t: (h["temperature_2m"][i], h["wind_speed_10m"][i], h["precipitation"][i], h["snowfall"][i])
            for i, t in enumerate(h["time"])}


def _load(name: str, ttl: float | None, refresh: bool, fetch):
    path = DATA_DIR / name
    if path.exists() and not refresh and (ttl is None or time.time() - path.stat().st_mtime < ttl):
        return json.loads(path.read_text(encoding="utf-8"))
    data = fetch()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


# --- Forecasts ---------------------------------------------------------------------
FORECAST_TTL = 3 * 3600
FORECAST_RETRY_WAITS = (2, 6, 15)       # seconds between attempts within one request
FORECAST_MAX_WAIT = 30                  # cap on a server-sent Retry-After

_status_lock = threading.Lock()
forecast_status: dict = {"ok": None, "error": None, "checked_at": None, "missing": [], "attempts": 0}


class ForecastError(Exception):
    pass


def _reason(r: requests.Response) -> str:
    try:
        return str(r.json().get("reason") or r.text[:200])
    except ValueError:
        return r.text[:200]


def _fetch_forecasts(teams: list[Team]) -> dict[str, dict]:
    """All stadiums in one Open-Meteo call (it accepts comma-separated coordinates and
    answers with a list), retried on rate limits (429), server errors and network errors."""
    params = {**_params(teams[0]), "forecast_days": 16,
              "latitude": ",".join(str(t.lat) for t in teams),
              "longitude": ",".join(str(t.lon) for t in teams)}
    waits = (*FORECAST_RETRY_WAITS, None)
    last = "no attempt"
    for attempt, wait in enumerate(waits, 1):
        retry_after = None
        try:
            r = requests.get(FORECAST_URL, params=params, headers=HEADERS, timeout=30)
            if r.ok:
                data = r.json()
                data = data if isinstance(data, list) else [data]
                if len(data) != len(teams):
                    raise ForecastError(f"expected {len(teams)} locations, got {len(data)}")
                with _status_lock:
                    forecast_status["attempts"] = attempt
                return {t.abbr: _hourly_rows(d) for t, d in zip(teams, data)}
            last = f"HTTP {r.status_code}: {_reason(r)}"
            if r.status_code != 429 and r.status_code < 500:
                raise ForecastError(last)                       # a bad request will not improve
            retry_after = r.headers.get("Retry-After")
        except requests.RequestException as exc:
            last = f"{type(exc).__name__}: {exc}"
        log.warning("weather forecast attempt %d/%d failed: %s", attempt, len(waits), last)
        if wait is None:
            break
        try:
            wait = min(FORECAST_MAX_WAIT, max(wait, float(retry_after))) if retry_after else wait
        except ValueError:
            pass
        time.sleep(wait)
    with _status_lock:
        forecast_status["attempts"] = len(waits)
    raise ForecastError(last)


def forecasts(abbrs, refresh: bool = False) -> dict[str, dict]:
    """Hourly forecast rows per home team. Fresh files (< FORECAST_TTL) come from disk; the
    rest are fetched together. If the fetch fails, an older forecast on disk is used when
    there is one; teams with none are left out (the caller falls back to typical weather)."""
    out, stale = {}, []
    for a in sorted(set(abbrs)):
        path = DATA_DIR / f"forecast_{a}.json"
        if path.exists() and not refresh and time.time() - path.stat().st_mtime < FORECAST_TTL:
            out[a] = json.loads(path.read_text(encoding="utf-8"))
        else:
            stale.append(a)
    if not stale:
        return out
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        fresh = _fetch_forecasts([TEAMS[a] for a in stale])
    except ForecastError as exc:
        log.error("weather forecast unavailable for %s: %s", ",".join(stale), exc)
        for a in stale:                                      # an older forecast beats none
            path = DATA_DIR / f"forecast_{a}.json"
            if path.exists():
                out[a] = json.loads(path.read_text(encoding="utf-8"))
        with _status_lock:
            forecast_status.update(ok=False, error=str(exc), checked_at=now,
                                   missing=[a for a in stale if a not in out])
        return out
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for a, rows in fresh.items():
        (DATA_DIR / f"forecast_{a}.json").write_text(json.dumps(rows), encoding="utf-8")
        out[a] = rows
    with _status_lock:
        forecast_status.update(ok=True, error=None, checked_at=now, missing=[])
    log.info("weather forecast fetched for %d stadiums", len(fresh))
    return out


def _archive_path(abbr: str, through_season: int):
    return DATA_DIR / f"archive_{abbr}_{through_season}.json"


_EPOCH = datetime(2000, 1, 1)


def _hour_index(key: str) -> int:
    """Hours since 2000-01-01 for an Open-Meteo time key "YYYY-MM-DDTHH:00"."""
    dt = datetime(int(key[0:4]), int(key[5:7]), int(key[8:10]), int(key[11:13]))
    return int((dt - _EPOCH).total_seconds()) // 3600


class HourlyTable:
    """Hourly weather rows keyed like Open-Meteo ("YYYY-MM-DDTHH:00"), stored as one
    contiguous float32 array (NaN = no data). Same `in` / `[]` interface as the dict it
    replaces, at about a tenth of the memory: ten seasons of a stadium is ~1.3 MB
    instead of ~10 MB of Python strings, lists and floats."""
    __slots__ = ("start", "values")

    def __init__(self, rows: dict[str, list]):
        if not rows:
            self.start, self.values = 0, np.empty((0, 4), np.float32)
            return
        idx = np.fromiter((_hour_index(k) for k in rows), dtype=np.int64, count=len(rows))
        self.start = int(idx.min())
        self.values = np.full((int(idx.max()) - self.start + 1, 4), np.nan, np.float32)
        self.values[idx - self.start] = np.asarray(list(rows.values()), dtype=np.float32)

    def _row(self, key: str) -> int:
        i = _hour_index(key) - self.start
        return i if 0 <= i < len(self.values) and not np.isnan(self.values[i, 0]) else -1

    def __contains__(self, key: str) -> bool:
        return self._row(key) >= 0

    def __getitem__(self, key: str) -> tuple:
        i = self._row(key)
        if i < 0:
            raise KeyError(key)
        return tuple(float(v) for v in self.values[i])

    def __len__(self) -> int:
        return int(np.count_nonzero(~np.isnan(self.values[:, 0])))


@lru_cache(maxsize=64)
def _archive(team: Team, through_season: int) -> HourlyTable:
    """Hourly Sep-Jan weather from ARCHIVE_START to the end of the season before
    `through_season` (ERA5 reanalysis). Serves both climatology and observed weather for
    past seasons. Read from disk only: `fetch_archive` (run in the background) downloads it.
    Raises FileNotFoundError until then."""
    return HourlyTable(json.loads(_archive_path(team.abbr, through_season).read_text(encoding="utf-8")))


def has_archive(abbr: str, through_season: int) -> bool:
    return _archive_path(abbr, through_season).exists()


def fetch_archive(team: Team, through_season: int, max_waits: int = 10) -> bool:
    """Download one stadium's archive. Open-Meteo weights long ranges as many calls, so a
    429 (rate limit) is expected: wait a minute and retry."""
    if has_archive(team.abbr, through_season):
        return True
    params = {**_params(team), "start_date": ARCHIVE_START, "end_date": f"{through_season}-01-31"}
    for _ in range(max_waits):
        try:
            r = requests.get(ARCHIVE_URL, params=params, timeout=180)
        except requests.RequestException:
            time.sleep(10)
            continue
        if r.status_code == 429:
            time.sleep(65)
            continue
        if not r.ok:
            return False
        rows = _hourly_rows(r.json())
        data = {t: v for t, v in rows.items() if t[5:7] in SEASON_MONTHS and None not in v}
        path = _archive_path(team.abbr, through_season)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
        return True
    return False


def outdoor_teams() -> list[str]:
    return [a for a, t in TEAMS.items() if t.roof == "open"]


def _season_observed(team: Team, season_year: int, refresh: bool) -> dict:
    """Observed hourly weather so far this season (the archive lags a few days)."""
    def fetch():
        end = min(datetime.now(timezone.utc).date() - timedelta(days=1),
                  datetime(season_year + 1, 1, 31).date())
        start = f"{season_year}-09-01"
        if end.isoformat() < start:
            return {}
        rows = _hourly_rows(get_json(ARCHIVE_URL, {**_params(team), "start_date": start,
                                                   "end_date": end.isoformat()}, timeout=60))
        return {t: v for t, v in rows.items() if None not in v}
    return _load(f"observed_{team.abbr}_{season_year}.json", 24 * 3600, refresh, fetch)


def _summarize(samples: list[tuple], kind: str) -> dict:
    n = len(samples)
    if n == 0:
        return {"kind": "unknown"}
    temp = [s[0] for s in samples]
    wind = [s[1] for s in samples]
    precip = [s[2] for s in samples]
    snow = [s[3] for s in samples]
    heavy = [p > HEAVY_PRECIP_MM_H or s > HEAVY_SNOW_CM_H for p, s in zip(precip, snow)]
    return {
        "kind": kind,
        "temp_f": round(sum(temp) / n, 1),
        "wind_mph": round(sum(wind) / n, 1),
        "precip_mm_h": round(sum(precip) / n, 2),
        "p_snow": round(sum(s > 0 for s in snow) / n, 2),     # share of sampled hours with snow
        "wind_excess": sum(max(0.0, w - WIND_THRESHOLD_MPH) for w in wind) / n,
        "cold_deg": sum(max(0.0, COLD_THRESHOLD_F - t) for t in temp) / n,
        "p_cold40": sum(t < WARM_TEAM_COLD_F for t in temp) / n,
        "p_precip": sum(heavy) / n,
    }


def is_indoor(game: Game) -> bool:
    if game.neutral:
        return bool(game.indoor)
    if TEAMS[game.home].roof in ("dome", "retractable"):
        return True
    return bool(game.indoor)


def game_weather(games: list[Game], season_year: int, now: datetime | None = None,
                 refresh: bool = False, current_season: int | None = None) -> dict[str, dict]:
    """Weather summary per not-yet-played game id.

    `now` is the moment the odds are computed for: the real time in live mode, or the
    replay point. If it lies in the past (a replay), games within FORECAST_DAYS use the
    observed weather instead of a forecast.
    """
    real_now = datetime.now(timezone.utc)
    now = now or real_now
    historical = real_now - now > timedelta(days=1)
    current_season = current_season or season_year
    todo = [g for g in games if not g.completed]
    out: dict[str, dict] = {}
    near: set[str] = set()                         # game ids within the forecast horizon
    homes: set[str] = set()
    for g in todo:
        if is_indoor(g):
            out[g.id] = {"kind": "dome"}
        elif g.neutral:
            out[g.id] = {"kind": "unknown"}          # no coordinates for neutral venues
        else:
            homes.add(g.home)
            if kickoff(g) - now <= timedelta(days=FORECAST_DAYS):
                near.add(g.id)

    def safe(fn, abbr):
        try:
            return abbr, fn(TEAMS[abbr])
        except (requests.RequestException, FileNotFoundError):
            return abbr, None

    need_fc = {g.home for g in todo if g.id in near} if not historical else set()
    fc = forecasts(need_fc, refresh) if need_fc else {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        arch = dict(pool.map(lambda a: safe(lambda t: _archive(t, current_season), a), homes))
        obs = {}
        if historical and season_year == current_season:
            obs = dict(pool.map(lambda a: safe(lambda t: _season_observed(t, season_year, refresh), a),
                                {g.home for g in todo if g.id in near}))

    for g in todo:
        if g.id in out:
            continue
        ko = kickoff(g)
        hist = arch.get(g.home) or {}
        if g.id in near:
            if historical:                         # this season's observations win over the archive
                sources, kind = (obs.get(g.home) or {}, hist), "observed"
            else:
                sources, kind = (fc.get(g.home) or {},), "forecast"
            samples = [v for k in _hour_keys(ko)
                       if (v := _first_row(sources, k)) is not None and None not in v]
            if samples:
                out[g.id] = _summarize(samples, kind)
                continue
        samples = _climate_samples(hist, ko)
        if samples:
            out[g.id] = _summarize(samples, "climate")
            if g.id in near and not historical:
                out[g.id]["forecast_failed"] = True     # in forecast range, but the forecast is unavailable
        else:
            out[g.id] = {"kind": "unknown", "pending": not has_archive(g.home, current_season)}
    return out


def kickoff(g: Game) -> datetime:
    """Kickoff in UTC. Unscheduled kickoffs (ESPN shows midnight ET) default to 1 pm ET."""
    ko = datetime.fromisoformat(g.date.replace("Z", "+00:00"))
    if not g.time_valid:
        local_day = (ko - timedelta(hours=5)).date()
        ko = datetime(local_day.year, local_day.month, local_day.day, 18, tzinfo=timezone.utc)
    return ko


def _first_row(sources, key: str) -> tuple | None:
    for rows in sources:
        if key in rows:
            return tuple(rows[key])
    return None


def _hour_keys(ko: datetime) -> list[str]:
    start = ko.replace(minute=0, second=0, microsecond=0)
    return [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(GAME_HOURS)]


def _climate_samples(rows: dict, ko: datetime) -> list[tuple]:
    samples = []
    for back in range(1, CLIMATE_YEARS + 1):
        try:
            center = ko.replace(year=ko.year - back)
        except ValueError:                          # Feb 29 (not in season, but be safe)
            center = ko.replace(year=ko.year - back, day=28)
        for d in range(-CLIMATE_WINDOW_DAYS, CLIMATE_WINDOW_DAYS + 1):
            for k in _hour_keys(center + timedelta(days=d)):
                if k in rows:
                    samples.append(tuple(rows[k]))
    return samples


# --- Effects -----------------------------------------------------------------------

def offense_penalty(team: str, wx: dict, pass_rate: float, league_pass_rate: float) -> float:
    """Expected points this team's offense loses to the weather (>= 0)."""
    if wx.get("kind") in ("dome", "unknown", None):
        return 0.0
    pen = WIND_PTS_PER_MPH * wx["wind_excess"] * (pass_rate / league_pass_rate)
    pen += COLD_PTS_PER_DEG * wx["cold_deg"]
    if TEAMS[team].warm:
        pen += WARM_TEAM_COLD_PTS * wx["p_cold40"]
    pen += PRECIP_PTS * wx["p_precip"]
    return pen


def margin_sd(wx: dict) -> float:
    if wx.get("kind") in ("dome", "unknown", None):
        return BASE_SD
    return BASE_SD + (PRECIP_SD - BASE_SD) * wx["p_precip"]
