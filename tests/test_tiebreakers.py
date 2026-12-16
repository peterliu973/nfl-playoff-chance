"""Hand-built tie scenarios. Games are (home, away, home margin)."""

import random

from nfl_odds.tiebreakers import Season


def season(games):
    return Season.from_games(games, rng=random.Random(0))


def test_two_team_division_head_to_head():
    s = season([
        ("BUF", "MIA", 3), ("MIA", "BUF", -3),          # BUF sweeps MIA
        ("KC", "BUF", 7), ("DEN", "BUF", 7),            # BUF 2-2
        ("MIA", "KC", 7), ("MIA", "DEN", 7),            # MIA 2-2
    ])
    assert s.wlt["BUF"] == s.wlt["MIA"] == (2, 2, 0)
    assert s.pick_best(["BUF", "MIA"], "division") == "BUF"


def test_two_team_division_record_after_split():
    s = season([
        ("BUF", "MIA", 3), ("MIA", "BUF", 3),           # split
        ("BUF", "NYJ", 10), ("KC", "BUF", 10),          # BUF: div win, non-div loss
        ("NYJ", "MIA", 10), ("MIA", "KC", 10),          # MIA: div loss, non-div win
    ])
    assert s.wlt["BUF"] == s.wlt["MIA"]
    assert s.pick_best(["BUF", "MIA"], "division") == "BUF"


def test_three_team_division_restarts_after_elimination():
    """Division record eliminates NE; BUF vs MIA then restarts at head-to-head (MIA swept BUF).
    Without the restart, common games (BUF 3-0, MIA 1-2) would wrongly pick BUF."""
    s = season([
        ("MIA", "BUF", 3), ("BUF", "MIA", -3),          # MIA 2-0 vs BUF
        ("NE", "MIA", 3), ("MIA", "NE", -3),            # NE 2-0 vs MIA
        ("BUF", "NE", 3), ("NE", "BUF", -3),            # BUF 2-0 vs NE
        ("BUF", "NYJ", 7), ("KC", "BUF", 7),            # BUF 3-3, div 3-2
        ("MIA", "NYJ", 7), ("DEN", "MIA", 7),           # MIA 3-3, div 3-2
        ("NYJ", "NE", 7), ("NE", "KC", 7),              # NE 3-3, div 2-3
    ])
    assert s.wlt["BUF"] == s.wlt["MIA"] == s.wlt["NE"] == (3, 3, 0)
    assert s.pick_best(["BUF", "MIA", "NE"], "division") == "MIA"
    assert s.rank(["BUF", "MIA", "NE"], "division") == ["MIA", "BUF", "NE"]


def test_wild_card_cuts_to_top_team_per_division_first():
    """PIT has the best conference record, but CLE swept PIT, so CLE represents the AFC North.
    Head-to-head then sends KC (beat CLE) through."""
    s = season([
        ("CLE", "PIT", 3), ("PIT", "CLE", -3),          # CLE sweeps PIT
        ("PIT", "KC", 3),                               # PIT beat KC
        ("KC", "CLE", 3),                               # KC beat CLE
        ("PIT", "BAL", 3), ("PIT", "CIN", 3),           # PIT 3-2, conf 3-2
        ("BAL", "CLE", 3), ("CLE", "NYG", 3),           # CLE 3-2, conf 2-2
        ("KC", "DEN", 3), ("KC", "DAL", 3), ("LV", "KC", 3),   # KC 3-2, conf 2-2
    ])
    tied = ["CLE", "KC", "PIT"]
    assert len({s.wlt[t] for t in tied}) == 1
    assert s.pick_best(tied, "wildcard") == "KC"
    assert s.rank(tied, "wildcard") == ["KC", "CLE", "PIT"]


def test_common_games_need_four():
    """Only one common opponent (KC), so common games is skipped and strength of victory decides.
    Applied without the minimum, common games would pick DEN."""
    s = season([
        ("BUF", "NYJ", 7), ("BUF", "MIA", 7), ("KC", "BUF", 7),   # BUF 2-1
        ("DEN", "KC", 7), ("DEN", "LV", 7), ("LAC", "DEN", 7),    # DEN 2-1
        ("NYJ", "TEN", 7), ("NYJ", "TEN", 7), ("MIA", "TEN", 7),  # BUF's victims win games
    ])
    assert s.wlt["BUF"] == s.wlt["DEN"]
    assert s.common_games(["BUF", "DEN"], 4) == {"BUF": 0.0, "DEN": 0.0}
    assert s.strength_of_victory(["BUF", "DEN"])["BUF"] > s.strength_of_victory(["BUF", "DEN"])["DEN"]
    assert s.pick_best(["BUF", "DEN"], "wildcard") == "BUF"


def test_three_team_wild_card_sweep():
    """KC beat both others: the 3+ club head-to-head sweep step picks it."""
    s = season([
        ("KC", "BUF", 3), ("KC", "PIT", 3), ("LV", "KC", 3),                  # KC 2-1
        ("BUF", "PIT", 3), ("BUF", "TEN", 3),                                 # BUF 2-1
        ("PIT", "TEN", 3), ("PIT", "LV", 3), ("PIT", "LAC", 3), ("PIT", "DEN", 3),  # PIT 4-2
    ])
    tied = ["BUF", "KC", "PIT"]
    assert len({s.pct(t) for t in tied}) == 1
    assert s.h2h_sweep(tied) == {"BUF": 0, "KC": 1, "PIT": -1}
    assert s.pick_best(tied, "wildcard") == "KC"


def test_seeds_division_winners_first():
    """KC (2-0) has a better record than the AFC North/South winners (0-0 or worse),
    but as a non-division-winner it can't be seeded above 5."""
    s = season([
        ("DEN", "LV", 3), ("DEN", "LAC", 3), ("DEN", "TEN", 3),   # DEN wins the West 3-0
        ("KC", "JAX", 3), ("KC", "IND", 3),                       # KC 2-0
        ("BUF", "SF", 3),                                         # BUF wins the East 1-0
    ])
    seeds = s.seeds("AFC")
    assert len(seeds) == 7 and len(set(seeds)) == 7
    assert seeds[:2] == ["DEN", "BUF"]
    assert seeds[4] == "KC"
