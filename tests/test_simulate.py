import math
from dataclasses import replace

import numpy as np
import pytest

from nfl_odds import simulate as S
from nfl_odds.teams import CONFERENCES
from nfl_odds.tiebreakers import Season

from .conftest import make_season


def by_team(result):
    return {t["abbr"]: t for t in result["teams"]}


def test_probabilities_sum_to_slots(season_data):
    r = S.run(season_data, S.Settings(sims=400, seed=1))
    for conf in CONFERENCES:
        teams = [t for t in r["teams"] if t["conf"] == conf]
        assert sum(t["playoff"] for t in teams) == pytest.approx(7.0)
        assert sum(t["division_win"] for t in teams) == pytest.approx(4.0)
        assert sum(t["bye"] for t in teams) == pytest.approx(1.0)
        for t in teams:
            assert sum(t["seeds"]) == pytest.approx(t["playoff"])


def test_projected_record(season_data):
    """Projected W-L-T covers every game, starts from the current record, and simulated ties are rare."""
    r = S.run(season_data, S.Settings(sims=400, seed=1))
    for t in r["teams"]:
        w, l, tie = t["proj_wlt"]
        games = len([g for g in season_data.games if t["abbr"] in (g.home, g.away)])
        assert w + l + tie == pytest.approx(games, abs=0.02)
        assert w >= t["w"] - 1e-9 and l >= t["l"] - 1e-9
        assert t["t"] - 1e-9 <= tie <= t["t"] + 0.01 * games
        assert w + tie / 2 == pytest.approx(t["avg_wins"], abs=0.01)


def test_finished_season_is_deterministic():
    """With no games left every team is either in (100%) or out (0%), matching direct seeding."""
    data = make_season(weeks=17, completed_weeks=17)
    r = by_team(S.run(data, S.Settings(sims=50, seed=1)))
    s = Season.from_games([(g.home, g.away, g.home_score - g.away_score) for g in data.games])
    seeds = s.all_seeds()
    for conf, order in seeds.items():
        for k, t in enumerate(order):
            assert r[t]["playoff"] == 1.0
            assert r[t]["seeds"][k] == 1.0
    in_playoffs = {t for order in seeds.values() for t in order}
    assert all(r[t]["playoff"] == 0.0 for t in r if t not in in_playoffs)


def test_forcing_wins_helps(season_data):
    team = "NYJ"
    games = [g for g in season_data.games if not g.completed and team in (g.home, g.away)]
    win = {g.id: ("home" if g.home == team else "away") for g in games}
    lose = {g.id: ("away" if g.home == team else "home") for g in games}
    p_win = by_team(S.run(season_data, S.Settings(sims=300, seed=2, forced=win)))[team]["playoff"]
    p_lose = by_team(S.run(season_data, S.Settings(sims=300, seed=2, forced=lose)))[team]["playoff"]
    assert p_win > p_lose


def _home_win_rate(mean, noise_sd, n=200_000):
    exp = [{"id": "g", "home": "BUF", "away": "MIA", "mean": mean, "sd": 13.5}]
    m = S._draw_margins(exp, S.Settings(sims=n, noise_sd=noise_sd), np.random.default_rng(3))
    return float((m[:, 0] > 0).mean())


def test_noise_zero_matches_plain_normal():
    p = _home_win_rate(7.0, 0.0)
    assert p == pytest.approx(S._phi(7.0 / 13.5), abs=0.005)


def test_noise_pulls_favorites_toward_even():
    p0 = _home_win_rate(7.0, 0.0)
    p4 = _home_win_rate(7.0, 4.0)
    assert p4 < p0 - 0.01
    # theory: two independent N(0, 4) team shifts add variance 2 * 16
    assert p4 == pytest.approx(S._phi(7.0 / math.sqrt(13.5 ** 2 + 32)), abs=0.006)


def test_ties_are_rare():
    exp = [{"id": "g", "home": "BUF", "away": "MIA", "mean": 0.0, "sd": 13.5}]
    m = S._draw_margins(exp, S.Settings(sims=200_000, noise_sd=0), np.random.default_rng(4))
    assert 0.001 < float((m == 0).mean()) < 0.006


def _expectations(data, **kw):
    return {e["id"]: e for e in S.game_expectations(data, S.Settings(**kw))}


def test_home_field_raises_home_win_chance(season_data):
    for model in (True, False):
        lo = _expectations(season_data, hfa_pts=0.0, use_weather_model=model)
        hi = _expectations(season_data, hfa_pts=3.0, use_weather_model=model)
        diffs = [hi[k]["p_home"] - lo[k]["p_home"] for k in lo]
        assert min(diffs) > 0


def test_equal_teams_no_hfa_is_even():
    data = make_season(completed_weeks=0)                 # no results: all ratings equal
    for model in (True, False):
        e = _expectations(data, hfa_pts=0.0, use_weather_model=model)
        assert all(g["p_home"] == pytest.approx(0.5) for g in e.values())


def test_neutral_site_and_spread_ignore_home_field():
    data = make_season(completed_weeks=0)
    g0, g1 = [g for g in data.games if not g.completed][:2]
    games = [replace(g0, neutral=True), replace(g1, spread_home=-3.0, spread_text="X -3")] + \
            [g for g in data.games if g.id not in (g0.id, g1.id)]
    data = replace(data, games=games)
    for hfa in (0.0, 4.0):
        e = _expectations(data, hfa_pts=hfa)
        assert e[g0.id]["p_home"] == pytest.approx(0.5)
        assert e[g1.id]["source"] == "spread"
        assert e[g1.id]["p_home"] == pytest.approx(S._phi(3.0 / 13.5))
