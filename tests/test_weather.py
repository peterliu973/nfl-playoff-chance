import json
import pytest

from nfl_odds import weather as W


def wx(**kw):
    base = {"kind": "forecast", "temp_f": 50, "wind_mph": 5, "precip_mm_h": 0, "p_snow": 0,
            "wind_excess": 0.0, "cold_deg": 0.0, "p_cold40": 0.0, "p_precip": 0.0}
    base.update(kw)
    return base


def test_dome_has_no_effect():
    assert W.offense_penalty("BUF", {"kind": "dome"}, 0.65, 0.55) == 0
    assert W.margin_sd({"kind": "dome"}) == W.BASE_SD


def test_wind_hurts_pass_heavy_offense_more():
    w = W._summarize([(45.0, 25.0, 0.0, 0.0)] * 3, "forecast")
    assert w["wind_excess"] == pytest.approx(10.0)
    pass_heavy = W.offense_penalty("KC", w, 0.65, 0.55)
    run_heavy = W.offense_penalty("BAL", w, 0.45, 0.55)
    assert pass_heavy > run_heavy > 0


def test_cold_penalizes_warm_teams_extra():
    w = wx(cold_deg=12.0, p_cold40=1.0, temp_f=20)
    assert W.offense_penalty("MIA", w, 0.55, 0.55) == pytest.approx(
        W.offense_penalty("BUF", w, 0.55, 0.55) + W.WARM_TEAM_COLD_PTS)


def test_precipitation_raises_sd_and_lowers_scoring():
    w = W._summarize([(33.0, 5.0, 0.0, 0.5)] * 3, "forecast")    # snowing every hour
    assert w["p_precip"] == 1.0
    assert W.margin_sd(w) == pytest.approx(W.PRECIP_SD)
    assert W.offense_penalty("GB", w, 0.55, 0.55) >= W.PRECIP_PTS


def test_climatology_gives_expected_penalties():
    """Half the sampled hours windy: half the wind penalty of an always-windy day."""
    windy = W._summarize([(50.0, 25.0, 0.0, 0.0)] * 4, "climate")
    mixed = W._summarize([(50.0, 25.0, 0.0, 0.0)] * 2 + [(50.0, 5.0, 0.0, 0.0)] * 2, "climate")
    assert W.offense_penalty("KC", mixed, 0.55, 0.55) == pytest.approx(
        W.offense_penalty("KC", windy, 0.55, 0.55) / 2)


def test_hourly_table_matches_dict():
    import random
    from datetime import datetime, timedelta, timezone
    from nfl_odds import weather as W
    rnd = random.Random(1)
    base = datetime(2019, 9, 1)
    rows = {}
    for h in range(0, 24 * 400, 1):
        if rnd.random() < 0.8:                       # gaps, like the Sep-Jan-only archive
            k = (base + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00")
            rows[k] = [round(rnd.uniform(-10, 90), 1), round(rnd.uniform(0, 30), 1),
                       round(rnd.uniform(0, 3), 1), round(rnd.uniform(0, 1), 2)]
    table = W.HourlyTable(rows)
    assert len(table) == len(rows)
    assert "2019-08-31T23:00" not in table and "2030-01-01T00:00" not in table
    for k in list(rows)[::37]:
        assert k in table and table[k] == pytest.approx(rows[k], abs=1e-4)
    ko = datetime(2020, 9, 13, 17, tzinfo=timezone.utc)
    a, b = W._climate_samples(rows, ko), W._climate_samples(table, ko)
    assert len(a) == len(b) > 0
    assert W._summarize(a, "climate")["temp_f"] == pytest.approx(W._summarize(b, "climate")["temp_f"], abs=0.05)
    empty = W.HourlyTable({})
    assert len(empty) == 0 and "2020-01-01T00:00" not in empty and not W._climate_samples(empty, ko)


# ---------------------------------------------------------------- forecast fetching (no network)
class _Resp:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.ok = status < 400
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _loc(temp):
    return {"hourly": {"time": ["2026-12-20T18:00"], "temperature_2m": [temp], "wind_speed_10m": [5.0],
                       "precipitation": [0.0], "snowfall": [0.0]}}


@pytest.fixture
def fc_env(monkeypatch, tmp_path):
    from nfl_odds import weather as W
    monkeypatch.setattr(W, "DATA_DIR", tmp_path)
    monkeypatch.setattr(W, "_om_blocked_until", None)
    monkeypatch.setattr(W, "forecast_status", {**W.forecast_status, "sources": {}, "open_meteo_blocked_until": None})
    monkeypatch.setattr(W, "_fetch_nws", lambda teams: ({}, {t.abbr: "down" for t in teams}))   # default: NWS down
    sleeps = []
    monkeypatch.setattr(W.time, "sleep", sleeps.append)
    return W, tmp_path, sleeps


def test_forecasts_retry_429_then_batch(fc_env, monkeypatch):
    W, tmp, sleeps = fc_env
    calls = []
    replies = [_Resp(429, {"error": True, "reason": "Minutely API request limit exceeded"}, {"Retry-After": "9"}),
               _Resp(200, [_loc(30.0), _loc(40.0)])]
    def fake_get(url, params, headers, timeout):
        calls.append(params)
        return replies.pop(0)
    monkeypatch.setattr(W.requests, "get", fake_get)
    src = {}
    out = W.forecasts(["GB", "BUF"], sources=src)
    assert len(calls) == 2 and calls[0]["latitude"].count(",") == 1        # one batched call per attempt
    assert sleeps == [9.0]                                                   # honoured Retry-After
    assert out["BUF"]["2026-12-20T18:00"][0] == 30.0 and out["GB"]["2026-12-20T18:00"][0] == 40.0   # sorted order
    assert src == {"BUF": "Open-Meteo", "GB": "Open-Meteo"} and W.forecast_status["ok"] is True
    src2 = {}
    again = W.forecasts(["GB"], sources=src2)                               # fresh: from disk, no call
    assert len(calls) == 2 and again["GB"]["2026-12-20T18:00"][0] == 40.0 and src2 == {"GB": "Open-Meteo"}


def test_forecasts_fail_uses_old_file_and_reports(fc_env, monkeypatch):
    W, tmp, sleeps = fc_env
    old = {"2026-12-20T18:00": [20.0, 3.0, 0.0, 0.0]}
    (tmp / "forecast_GB.json").write_text(json.dumps(old))                  # legacy format: rows only
    import os
    os.utime(tmp / "forecast_GB.json", (0, 0))                              # stale
    monkeypatch.setattr(W.requests, "get", lambda *a, **k: _Resp(503, {"reason": "down"}))
    src = {}
    out = W.forecasts(["GB", "CHI"], sources=src)
    assert out == {"GB": old} and src == {"GB": "Open-Meteo"}               # stale beats nothing
    assert len(sleeps) == len(W.FORECAST_RETRY_WAITS)
    st = W.forecast_status
    assert st["ok"] is False and "503" in st["error"] and "NWS" in st["error"] and st["missing"] == ["CHI"]


def test_forecasts_bad_request_not_retried(fc_env, monkeypatch):
    W, tmp, sleeps = fc_env
    monkeypatch.setattr(W.requests, "get", lambda *a, **k: _Resp(400, {"reason": "bad"}))
    assert W.forecasts(["GB"]) == {} and sleeps == []


def test_daily_quota_blocks_open_meteo_and_uses_nws(fc_env, monkeypatch):
    W, tmp, sleeps = fc_env
    calls = []
    def fake_get(*a, **k):
        calls.append(1)
        return _Resp(429, {"error": True, "reason": "Daily API request limit exceeded. Please try again tomorrow."})
    monkeypatch.setattr(W.requests, "get", fake_get)
    nws_rows = {"2026-12-20T18:00": [25.0, 12.0, 0.5, 0.1]}
    monkeypatch.setattr(W, "_fetch_nws", lambda teams: ({t.abbr: nws_rows for t in teams}, {}))
    src = {}
    out = W.forecasts(["GB"], sources=src)
    assert len(calls) == 1 and sleeps == []                                 # no retries against a daily quota
    assert out == {"GB": nws_rows} and src == {"GB": "NWS"}
    assert W.forecast_status["open_meteo_blocked_until"] is not None
    assert json.loads((tmp / "forecast_GB.json").read_text())["source"] == "NWS"
    W.forecasts(["CHI"])                                                    # still blocked: Open-Meteo not asked
    assert len(calls) == 1


def test_nws_series_expands_periods_and_converts_units():
    from nfl_odds import weather as W
    assert W._iso_hours("PT1H") == 1 and W._iso_hours("PT6H") == 6 and W._iso_hours("P1D") == 24 and W._iso_hours("P1DT6H") == 30
    temp = {"uom": "wmoUnit:degC", "values": [{"validTime": "2026-12-20T17:00:00+00:00/PT2H", "value": 0.0}]}
    wind = {"uom": "wmoUnit:km_h-1", "values": [{"validTime": "2026-12-20T12:00:00-05:00/PT1H", "value": 16.09344}]}
    rain = {"uom": "wmoUnit:mm", "values": [{"validTime": "2026-12-20T15:00:00+00:00/PT6H", "value": 6.0},
                                           {"validTime": "2026-12-21T00:00:00+00:00/PT6H", "value": None}]}
    t = W._nws_series(temp, per_hour=False)
    assert t == {"2026-12-20T17:00": 32.0, "2026-12-20T18:00": 32.0}
    assert W._nws_series(wind, per_hour=False) == {"2026-12-20T17:00": pytest.approx(10.0)}   # -05:00 -> UTC
    r = W._nws_series(rain, per_hour=True)
    assert len(r) == 6 and r["2026-12-20T18:00"] == 1.0                    # 6 mm over 6 h


def test_nws_rows_shape(monkeypatch, tmp_path):
    from nfl_odds import weather as W
    from nfl_odds.teams import TEAMS
    monkeypatch.setattr(W, "DATA_DIR", tmp_path)
    grid = {"properties": {
        "temperature": {"uom": "wmoUnit:degC", "values": [{"validTime": "2026-12-20T18:00:00+00:00/PT3H", "value": -5.0}]},
        "windSpeed": {"uom": "wmoUnit:km_h-1", "values": [{"validTime": "2026-12-20T18:00:00+00:00/PT3H", "value": 32.18688}]},
        "quantitativePrecipitation": {"uom": "wmoUnit:mm", "values": [{"validTime": "2026-12-20T18:00:00+00:00/PT3H", "value": 3.0}]},
        "snowfallAmount": {"uom": "wmoUnit:mm", "values": [{"validTime": "2026-12-20T18:00:00+00:00/PT3H", "value": 30.0}]}}}
    urls = []
    def fake_get_json(url, params=None, timeout=20, tries=3):
        urls.append(url)
        if "/points/" in url:
            return {"properties": {"forecastGridData": "https://api.weather.gov/gridpoints/GRB/1,1"}}
        return grid
    monkeypatch.setattr(W, "get_json", fake_get_json)
    rows = W._nws_rows(TEAMS["GB"])
    assert rows["2026-12-20T19:00"] == [23.0, 20.0, 1.0, 1.0]             # degF, mph, mm/h, cm/h
    W._nws_rows(TEAMS["GB"])
    assert sum("/points/" in u for u in urls) == 1                          # grid URL cached on disk
