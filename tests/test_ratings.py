from nfl_odds.ratings import ELO_MEAN, elo_ratings, offdef_ratings

from .conftest import make_season


def test_elo_is_zero_sum_and_ranks_strong_teams_higher():
    data = make_season()
    elo = elo_ratings([], data.games, 1.7)
    assert sum(elo.values()) / len(elo) == __import__("pytest").approx(ELO_MEAN)
    strong = sum(elo[a] for a in list(elo)[:8]) / 8         # synthetic season favors early ABBRS
    weak = sum(elo[a] for a in list(elo)[-8:]) / 8
    assert strong > weak


def test_offdef_finds_the_high_scoring_team():
    data = make_season(completed_weeks=0)
    for g in data.games[:16 * 12]:
        g.completed = True
        g.home_score, g.away_score = 20, 20
        if g.home == "KC":
            g.home_score = 38
        if g.away == "KC":
            g.away_score = 38
        if g.home == "SF":
            g.away_score = 6
        if g.away == "SF":
            g.home_score = 6
    r = offdef_ratings(data.games, 0.0)
    assert max(r.off, key=r.off.get) == "KC"
    assert max(r.deff, key=r.deff.get) == "SF"
