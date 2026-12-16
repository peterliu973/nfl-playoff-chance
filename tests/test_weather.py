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
