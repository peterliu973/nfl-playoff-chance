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
