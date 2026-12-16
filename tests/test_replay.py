import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from nfl_odds import ratings, simulate as S, weather as W
from nfl_odds.espn import Game
from nfl_odds.teams import ABBRS, TEAMS

from .conftest import make_season


@pytest.fixture
def no_weather(monkeypatch):
    monkeypatch.setattr(W, "game_weather", lambda *a, **k: {})


def full_season():
    data = make_season(weeks=17, completed_weeks=17)
    lines = {g.id: {"open_spread": -3.0, "open_total": 44.0, "close_spread": -4.0, "close_total": 45.0}
             for g in data.games}
    return replace(data, actual_games=data.games, lines=lines, current_season=2027)


def test_view_hides_later_results(no_weather):
    data = full_season()
    v = S.make_view(data, 10)
    for g in v.games:
        if g.week < 10:
            assert g.completed and g.home_score is not None
        else:
            assert not g.completed and g.home_score is None
    assert v.as_of_week == 10 and v.actual_games is data.games


def test_view_uses_opening_lines_for_that_week_only(no_weather):
    v = S.make_view(full_season(), 10)
    for g in v.games:
        if g.week == 10:
            assert g.spread_home == -3.0 and g.over_under == 44.0      # opening, not closing
            assert g.spread_text == f"{g.home} -3"
        elif g.week > 10:
            assert g.spread_home is None


def test_view_ratings_ignore_hidden_games(no_weather):
    data = full_season()
    v = S.make_view(data, 10)
    early = [g for g in data.games if g.week < 10]
    assert ratings.elo_ratings([], v.games, 1.7) == ratings.elo_ratings([], early, 1.7)


def test_replay_run_reports_hindsight(no_weather):
    data = full_season()
    r = S.run(S.make_view(data, 15), S.Settings(sims=200, seed=1))
    assert r["meta"]["mode"] == "replay" and r["meta"]["season_complete"]
    h = r["hindsight"]
    assert len(h["results"]) == sum(1 for g in data.games if g.week >= 15)
    assert sorted(len(v) for v in h["seeds"].values()) == [7, 7]
    assert 0 <= h["scorecard"]["playoff"]["brier"] <= 1


def test_live_run_has_no_hindsight(season_data):
    r = S.run(season_data, S.Settings(sims=100, seed=1))
    assert r["meta"]["mode"] == "live" and r["hindsight"] is None


def test_scorecard_math():
    teams = [{"abbr": a, "playoff": 0.9 if i < 14 else 0.1, "division_win": 0.5, "bye": 0.0625}
             for i, a in enumerate(ABBRS)]
    afc = [a for a in ABBRS if TEAMS[a].conf == "AFC"]
    nfc = [a for a in ABBRS if TEAMS[a].conf == "NFC"]
    seeds = {"AFC": afc[:7], "NFC": nfc[:7]}
    sc = S.scorecard(teams, seeds)
    made = set(afc[:7] + nfc[:7])
    p = {t["abbr"]: t["playoff"] for t in teams}
    brier = sum((p[a] - (a in made)) ** 2 for a in ABBRS) / 32
    assert sc["playoff"]["brier"] == pytest.approx(brier)
    assert sc["playoff"]["brier_coin"] == 0.25
    assert sc["playoff"]["brier_base"] == pytest.approx((14 / 32) * (18 / 32))   # = base rate variance
    assert sc["division_win"]["log_loss"] == pytest.approx(math.log(2))
    assert sc["surprise_in"]["p"] == min(p[a] for a in made)


def test_historical_weather_uses_observed_then_climate(monkeypatch):
    kick = datetime(2025, 11, 9, 18, tzinfo=timezone.utc)
    rows = {}
    for back in range(0, 6):                                # this season + 5 before, hourly around Nov 9
        for d in range(-15, 30):
            for h in range(24):
                t = kick.replace(year=kick.year - back) + timedelta(days=d, hours=h - 18)
                rows[t.strftime("%Y-%m-%dT%H:00")] = (40.0, 20.0 if back == 0 else 5.0, 0.0, 0.0)
    monkeypatch.setattr(W, "_archive", lambda team, through: rows)
    near = Game("n", 10, kick.isoformat().replace("+00:00", "Z"), True, "GB", "CHI", False, None, None,
                False, False, "", None, None, None)
    far = replace(near, id="f", week=13, date=(kick + timedelta(days=20)).isoformat().replace("+00:00", "Z"))
    wx = W.game_weather([near, far], 2025, now=kick - timedelta(days=3), current_season=2026)
    assert wx["n"]["kind"] == "observed" and wx["n"]["wind_mph"] == 20.0      # the real (windy) day
    assert wx["f"]["kind"] == "climate" and wx["f"]["wind_mph"] == 5.0        # only earlier seasons


def test_ridge_prior_weight():
    prev = make_season(completed_weeks=17).games
    empty = make_season(completed_weeks=0).games
    r0 = ratings.offdef_ratings(empty, 1.7, prev_games=prev, prior_weight=0.0)
    assert all(v == 0 for v in r0.off.values())                 # nothing to learn from
    r1 = ratings.offdef_ratings(empty, 1.7, prev_games=prev)
    assert any(abs(v) > 0.1 for v in r1.off.values())           # carried over from last season
    cur = make_season(completed_weeks=12).games
    assert ratings.offdef_ratings(cur, 1.7, prev_games=prev, prior_weight=0.0).off == \
        ratings.offdef_ratings(cur, 1.7).off


# ---------------------------------------------------------------- week-by-week trajectories
def test_trajectory_weeks_full_and_partial():
    assert S.trajectory_weeks(full_season()) == list(range(1, 18))
    partial = make_season(weeks=17, completed_weeks=10)
    assert S.trajectory_weeks(partial) == list(range(1, 12))     # up to and including the live week


def test_final_outcome_counts():
    out = S.final_outcome(full_season().games)
    for conf in ("AFC", "NFC"):
        ts = [o for t, o in out.items() if TEAMS[t].conf == conf]
        assert sum(o["playoff"] for o in ts) == 7
        assert sum(o["division_win"] for o in ts) == 4
        assert sum(o["bye"] for o in ts) == 1
        assert sorted(o["seed"] for o in ts if o["seed"]) == list(range(1, 8))
    assert S.final_outcome(make_season(weeks=17, completed_weeks=10).games) is None


def test_trajectory_point_ignores_picks(no_weather):
    data = full_season()
    view = S.make_view(data, 9)
    forced = {g.id: "home" for g in view.games if not g.completed}
    s = S.Settings(sims=300, forced=forced)
    p = S.trajectory_point(view, 9, s)
    assert p["week"] == 9 and not p["live"] and len(p["teams"]) == 32
    for conf in ("AFC", "NFC"):
        total = sum(v["playoff"] for t, v in p["teams"].items() if TEAMS[t].conf == conf)
        assert total == pytest.approx(7, abs=0.01)
    # picks are ignored: some team must still be uncertain
    assert any(0.05 < v["playoff"] < 0.95 for v in p["teams"].values())
    assert p["teams"][ABBRS[0]]["w"] + p["teams"][ABBRS[0]]["l"] + p["teams"][ABBRS[0]]["t"] == 8


# ---------------------------------------------------------------- web app plumbing
def test_healthz_and_view_lru(monkeypatch, no_weather):
    import app as web
    assert web.app.test_client().get("/healthz").data == b"ok"
    data = full_season()
    monkeypatch.setattr(web, "get_season", lambda year=None, refresh=False: data)
    monkeypatch.setattr(web, "MAX_VIEWS", 3)
    monkeypatch.setattr(web, "_views", type(web._views)())
    for w in (2, 3, 4, 5):
        web.get_data(data.year, w)
    assert list(web._views) == [(data.year, 3), (data.year, 4), (data.year, 5)]
    v3 = web.get_data(data.year, 3)                    # a hit moves to the end, same object
    assert v3 is web._views[(data.year, 3)] and list(web._views)[-1] == (data.year, 3)
