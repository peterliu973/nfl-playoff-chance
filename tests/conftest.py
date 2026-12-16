import random

import pytest

from nfl_odds.espn import Game
from nfl_odds.simulate import SeasonData
from nfl_odds.teams import ABBRS


def make_season(weeks: int = 17, completed_weeks: int = 12, seed: int = 7) -> SeasonData:
    """Synthetic season: a random pairing of all 32 teams each week, random final scores
    for the first `completed_weeks` weeks. Teams earlier in ABBRS are slightly stronger."""
    rng = random.Random(seed)
    games = []
    for week in range(1, weeks + 1):
        teams = ABBRS[:]
        rng.shuffle(teams)
        for k in range(0, 32, 2):
            home, away = teams[k], teams[k + 1]
            done = week <= completed_weeks
            hs = as_ = None
            if done:
                edge = (ABBRS.index(away) - ABBRS.index(home)) * 0.2
                hs = max(0, round(rng.gauss(23 + edge / 2, 9)))
                as_ = max(0, round(rng.gauss(21 - edge / 2, 9)))
                if hs == as_:
                    hs += 3
            games.append(Game(
                id=f"{week}-{k}", week=week, date=f"2026-{9 + (week - 1) // 5:02d}-{1 + (week - 1) % 5 * 6:02d}T18:00Z",
                time_valid=True, home=home, away=away, completed=done, home_score=hs, away_score=as_,
                neutral=False, indoor=False, venue="", spread_home=None, over_under=None, spread_text=None))
    return SeasonData(2026, games, [], {}, {}, "2026-12-16T00:00:00+00:00")


@pytest.fixture(scope="session")
def season_data():
    return make_season()
