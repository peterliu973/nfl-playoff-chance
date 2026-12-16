"""Web app: NFL playoff odds simulator.

Run:  .venv/Scripts/python app.py   then open http://localhost:5000
"""

from __future__ import annotations

import threading

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from nfl_odds import espn, simulate, weather
from nfl_odds.teams import TEAMS

app = Flask(__name__, static_folder="static", static_url_path="/static")

_data_lock = threading.Lock()
_current: int | None = None
_seasons: dict[int, simulate.SeasonData] = {}                  # real season, by year
_views: dict[tuple[int, int], simulate.SeasonData] = {}        # replay views, by (year, week)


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
    for year in reversed(espn.available_seasons(cur)):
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
        if key not in _views:
            _views[key] = simulate.make_view(data, as_of_week)
        return _views[key]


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


@app.get("/api/seasons")
def seasons():
    cur = current_season()
    live = get_season(cur).live_week
    return jsonify({"current": cur, "live_week": live,
                    "seasons": espn.available_seasons(cur)})


def _constants(module) -> dict:
    """Upper-case numeric/string constants of a module, for the About dialog."""
    return {k: v for k, v in vars(module).items()
            if k.isupper() and isinstance(v, (int, float, str)) and not k.endswith("_URL")}


@app.get("/api/config")
def config():
    from nfl_odds import ratings, weather
    return jsonify({
        "ratings": _constants(ratings),
        "simulate": _constants(simulate),
        "weather": _constants(weather),
        "espn": {"CACHE_TTL_MIN": espn.CACHE_TTL // 60, "REGULAR_SEASON_WEEKS": espn.REGULAR_SEASON_WEEKS,
                 "FIRST_SEASON": espn.FIRST_SEASON},
    })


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
    return jsonify({"data_loaded": d.loaded_at, "season": d.year})


if __name__ == "__main__":
    threading.Thread(target=_background_prefetch, daemon=True).start()
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
