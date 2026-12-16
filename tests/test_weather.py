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
    out = W.forecasts(["GB", "BUF"])
    assert len(calls) == 2 and calls[0]["latitude"].count(",") == 1        # one batched call per attempt
    assert sleeps == [9.0]                                                   # honoured Retry-After
    assert out["BUF"]["2026-12-20T18:00"][0] == 30.0 and out["GB"]["2026-12-20T18:00"][0] == 40.0   # sorted order
    assert W.forecast_status["ok"] is True and (tmp / "forecast_GB.json").exists()
    assert W.forecasts(["GB"]) == {"GB": json.loads((tmp / "forecast_GB.json").read_text())}   # fresh: from disk


def test_forecasts_fail_uses_old_file_and_reports(fc_env, monkeypatch):
    W, tmp, sleeps = fc_env
    old = {"2026-12-20T18:00": [20.0, 3.0, 0.0, 0.0]}
    (tmp / "forecast_GB.json").write_text(json.dumps(old))
    import os
    os.utime(tmp / "forecast_GB.json", (0, 0))                              # stale
    monkeypatch.setattr(W.requests, "get", lambda *a, **k: _Resp(503, {"reason": "down"}))
    out = W.forecasts(["GB", "CHI"])
    assert out == {"GB": old}                                                # stale beats nothing
    assert len(sleeps) == len(W.FORECAST_RETRY_WAITS)
    st = W.forecast_status
    assert st["ok"] is False and "503" in st["error"] and st["missing"] == ["CHI"]


def test_forecasts_bad_request_not_retried(fc_env, monkeypatch):
    W, tmp, sleeps = fc_env
    monkeypatch.setattr(W.requests, "get", lambda *a, **k: _Resp(400, {"reason": "bad"}))
    assert W.forecasts(["GB"]) == {} and sleeps == []
