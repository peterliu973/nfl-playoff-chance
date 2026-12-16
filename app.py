"""Web app: NFL playoff odds simulator.

Run:  .venv/Scripts/python app.py   then open http://localhost:5000
Production (Render): gunicorn app:app -c gunicorn.conf.py   (one worker: caches and jobs are in-process)
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from nfl_odds import espn, simulate, weather
from nfl_odds.teams import TEAMS

app = Flask(__name__, static_folder="static", static_url_path="/static")
logging.basicConfig(level=logging.INFO, stream=sys.stdout,                # Render shows stdout in its log
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
FORECAST_RETRY_SECONDS = 300            # while forecasts are failing
FORECAST_REFRESH_SECONDS = 3600         # otherwise (forecast files are cached for 3 h)

_data_lock = threading.Lock()
_current: int | None = None
_seasons: dict[int, simulate.SeasonData] = {}                  # real season, by year
_views: OrderedDict[tuple[int, int], simulate.SeasonData] = OrderedDict()   # replay views, LRU by (year, week)
MAX_VIEWS = int(os.environ.get("MAX_VIEWS", "40"))              # ~2 seasons of weekly views
PRELOAD_SEASONS = os.environ.get("PRELOAD_SEASONS", "all")      # "all" seasons at startup, or only the "current" one


def current_season() -> int:
    global _current
    if _current is None:
        _current = espn.current_season_year()
    return _current


def get_season(year: int | None = None, refresh: bool = False) -> simulate.SeasonData:
    cur = current_season()
    year = year or cur
    with _data_lock:
        if year in _seasons and not (refresh and year == cur):
            return _seasons[year]
    data = simulate.load_season(year, refresh=refresh, current=cur)     # slow: outside the lock
    with _data_lock:
        _seasons[year] = data
        for key in [k for k in _views if k[0] == year]:
            del _views[key]
    return data


def _background_prefetch() -> None:
    """Download weather archives (rate-limited, minutes) and preload every season,
    so replays are instant during a demo. Cached views are rebuilt once weather lands."""
    cur = current_season()
    live = get_season(cur)
    first = {g.home for g in live.games if not g.completed}
    order = sorted(weather.outdoor_teams(), key=lambda a: (a not in first, a))
    fetched = False
    for abbr in order:
        if not weather.has_archive(abbr, cur):
            fetched |= weather.fetch_archive(TEAMS[abbr], cur)
    if fetched:
        with _data_lock:
            _views.clear()
            if cur in _seasons:
                d = _seasons[cur]
                d.weather = weather.game_weather(d.games, cur, current_season=cur)
    years = list(reversed(espn.available_seasons(cur))) if PRELOAD_SEASONS == "all" else []
    for year in years:
        try:
            get_season(year)
        except Exception as exc:                      # keep going; the season loads on demand later
            print(f"prefetch {year} failed: {exc}")


def get_data(year: int | None = None, as_of_week: int | None = None) -> simulate.SeasonData:
    """Live view (as_of_week None) or the replay view at the start of a week."""
    data = get_season(year)
    if as_of_week is None:
        return data
    live = data.live_week
    if live is not None and as_of_week >= live and data.year == current_season():
        return data                                    # nothing hidden yet: same as live
    key = (data.year, as_of_week)
    with _data_lock:
        if key in _views:
            _views.move_to_end(key)
            return _views[key]
    view = simulate.make_view(data, as_of_week)                 # ~1 s: outside the lock
    with _data_lock:
        _views[key] = view
        while len(_views) > MAX_VIEWS:
            _views.popitem(last=False)
    return view


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _int_or_none(v, lo, hi):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def _settings(body: dict) -> simulate.Settings:
    forced = {str(k): v for k, v in (body.get("forced") or {}).items() if v in ("home", "away")}
    return simulate.Settings(
        sims=int(_clamp(body.get("sims"), 100, 50_000, 10_000)),
        use_weather_model=bool(body.get("use_weather_model", True)),
        use_spreads=bool(body.get("use_spreads", True)),
        hfa_pts=_clamp(body.get("hfa_pts"), 0.0, 4.0, simulate.DEFAULT_HFA),
        noise_sd=_clamp(body.get("noise_sd"), 0.0, 4.0, simulate.DEFAULT_NOISE),
        forced=forced,
        season=_int_or_none(body.get("season"), espn.FIRST_SEASON, current_season()),
        as_of_week=_int_or_none(body.get("as_of_week"), 1, espn.REGULAR_SEASON_WEEKS),
    )


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/odds")
def odds():
    s = _settings(dict(request.args))
    return jsonify(simulate.run(get_data(s.season, s.as_of_week), s))


@app.post("/api/simulate")
def simulate_route():
    s = _settings(request.get_json(silent=True) or {})
    return jsonify(simulate.run(get_data(s.season, s.as_of_week), s))


# ---------------------------------------------------------------- week-by-week trajectories
_traj: dict[tuple, dict] = {}            # (season, model settings) -> job state, polled by the client


def _traj_job(job: dict, s: simulate.Settings) -> None:
    """Replay the start of every week of a season and record each team's odds."""
    try:
        data = get_season(job["season"])
        weeks = simulate.trajectory_weeks(data)
        job["total"] = len(weeks)
        for w in weeks:
            job["points"].append(simulate.trajectory_point(get_data(job["season"], w), w, s))
        job["final"] = simulate.final_outcome(data.actual_games or data.games)
        job["status"] = "done"
    except Exception as exc:                             # surface to the client instead of hanging
        job["status"] = "error"
        job["error"] = str(exc)


@app.get("/api/trajectory")
def trajectory():
    args = request.args
    body = {"season": args.get("season"), "use_weather_model": args.get("use_weather_model", "1") == "1",
            "use_spreads": args.get("use_spreads", "1") == "1", "hfa_pts": args.get("hfa_pts"),
            "noise_sd": args.get("noise_sd")}
    s = _settings(body)
    season = s.season or current_season()
    s = simulate.Settings(sims=simulate.TRAJECTORY_SIMS, use_weather_model=s.use_weather_model,
                          use_spreads=s.use_spreads, hfa_pts=s.hfa_pts, noise_sd=s.noise_sd)
    key = (season, s.use_weather_model, s.use_spreads, round(s.hfa_pts, 2), round(s.noise_sd, 2))
    with _data_lock:
        job = _traj.get(key)
        if job is None or job["status"] == "error":
            job = _traj[key] = {"status": "running", "total": None, "points": [], "final": None,
                                "season": season, "sims": s.sims}
            threading.Thread(target=_traj_job, args=(job, s), daemon=True).start()
        return jsonify({**job, "points": list(job["points"])})


@app.get("/api/seasons")
def seasons():
    cur = current_season()
    live = get_season(cur).live_week
    return jsonify({"current": cur, "live_week": live,
                    "seasons": espn.available_seasons(cur)})


def _constants(module) -> dict:
    """Upper-case numeric/string constants of a module, for the About dialog."""
    def plain(v):
        return isinstance(v, (int, float, str)) or (isinstance(v, tuple) and all(isinstance(x, (int, float)) for x in v))
    return {k: v for k, v in vars(module).items() if k.isupper() and plain(v) and not k.endswith("_URL")}


@app.get("/api/config")
def config():
    from nfl_odds import ratings, weather
    return jsonify({
        "ratings": _constants(ratings),
        "simulate": _constants(simulate),
        "weather": _constants(weather),
        "espn": {"CACHE_TTL_MIN": espn.CACHE_TTL // 60, "REGULAR_SEASON_WEEKS": espn.REGULAR_SEASON_WEEKS,
                 "FIRST_SEASON": espn.FIRST_SEASON},
        "build": _build_info(),
    })


def _build_info() -> dict | None:
    """How this version was built (written by tools/build_stats.py), for the About dialog."""
    f = Path(__file__).with_name("build_info.json")
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return None


@app.get("/logo/<abbr>.png")
def logo(abbr: str):
    path = espn.logo_path(abbr.upper(), dark=request.args.get("dark") == "1")
    if path is None:
        abort(404)
    resp = send_file(path, mimetype="image/png", max_age=7 * 24 * 3600)
    return resp


@app.post("/api/refresh")
def refresh():
    d = get_season(refresh=True)
    with _data_lock:
        for k in [k for k in _traj if k[0] == d.year]:
            del _traj[k]
    return jsonify({"data_loaded": d.loaded_at, "season": d.year})


def _live_weather_loop() -> None:
    """Keep the live season's weather current: retry soon after a failed forecast fetch,
    otherwise refresh hourly. Replays are unaffected (they use archived weather)."""
    while True:
        ok = weather.forecast_status["ok"]
        time.sleep(FORECAST_REFRESH_SECONDS if ok else FORECAST_RETRY_SECONDS)
        try:
            cur = current_season()
            with _data_lock:
                d = _seasons.get(cur)
            if d is None or d.live_week is None:
                continue
            wx = weather.game_weather(d.games, cur, current_season=cur)
            with _data_lock:
                d.weather = wx
            fails = sum(1 for w in wx.values() if w.get("forecast_failed"))
            log.info("live weather refreshed: %d games, %d without a forecast", len(wx), fails)
        except Exception:                                  # never let the loop die
            log.exception("live weather refresh failed")


_bg_started = False


def start_background() -> None:
    """Start the prefetch thread once per process (gunicorn calls this from post_worker_init)."""
    global _bg_started
    with _data_lock:
        if _bg_started:
            return
        _bg_started = True
    threading.Thread(target=_background_prefetch, daemon=True, name="prefetch").start()
    threading.Thread(target=_live_weather_loop, daemon=True, name="live-weather").start()


@app.get("/healthz")
def healthz():
    return "ok"                      # liveness only: must not touch ESPN or the caches


@app.get("/api/status")
def status():
    """Diagnostics: forecast fetch state and what is cached (does not load anything)."""
    with _data_lock:
        loaded = {y: {"loaded_at": d.loaded_at,
                      "forecast_failed": sum(1 for w in d.weather.values() if w.get("forecast_failed"))}
                  for y, d in _seasons.items()}
        views = len(_views)
    return jsonify({"forecast": dict(weather.forecast_status), "seasons": loaded, "views": views,
                    "trajectory_jobs": [{"season": k[0], "status": v["status"], "weeks_done": len(v["points"])}
                                        for k, v in list(_traj.items())]})


if __name__ == "__main__":
    start_background()
    port = os.environ.get("PORT")
    app.run(host="0.0.0.0" if port else "127.0.0.1", port=int(port or 5000), debug=False, threaded=True)
