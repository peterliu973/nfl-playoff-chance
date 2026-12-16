"""Team strength ratings: Elo and an offense/defense points model.

Both are fit only from completed games. Home-field advantage (hfa_pts) is an input so
the ratings stay consistent with the slider on the page.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .espn import Game
from .teams import ABBRS, INDEX

ELO_MEAN = 1500.0
ELO_K = 20.0
ELO_PER_POINT = 25.0          # 25 Elo ~ 1 point of spread
ELO_REGRESS = 1 / 3           # pull toward the mean between seasons
PRIOR_WEIGHT = 1 / 3          # weight of last season's games in the off/def fit
RIDGE_LAMBDA = 5.0            # ~ (residual var ~90) / (true rating var ~16)


def elo_ratings(prev_games: list[Game], games: list[Game], hfa_pts: float) -> dict[str, float]:
    """Run Elo through last season, regress to the mean, then run this season's results."""
    elo = {a: ELO_MEAN for a in ABBRS}
    for g in prev_games:
        _elo_update(elo, g, hfa_pts)
    elo = {a: ELO_MEAN + (r - ELO_MEAN) * (1 - ELO_REGRESS) for a, r in elo.items()}
    for g in games:
        _elo_update(elo, g, hfa_pts)
    return elo


def _elo_update(elo: dict[str, float], g: Game, hfa_pts: float) -> None:
    if not g.completed:
        return
    hfa = 0.0 if g.neutral else hfa_pts * ELO_PER_POINT
    diff = elo[g.home] + hfa - elo[g.away]
    p_home = 1 / (1 + 10 ** (-diff / 400))
    pd = g.home_score - g.away_score
    result = 1.0 if pd > 0 else 0.0 if pd < 0 else 0.5
    if pd == 0:
        mult = 1.0
    else:
        winner_diff = diff if pd > 0 else -diff
        mult = math.log(abs(pd) + 1) * 2.2 / (winner_diff * 0.001 + 2.2)
    delta = ELO_K * mult * (result - p_home)
    elo[g.home] += delta
    elo[g.away] -= delta


def elo_margin(elo_home: float, elo_away: float, hfa_pts: float, neutral: bool) -> float:
    """Expected home margin in points."""
    return (elo_home - elo_away) / ELO_PER_POINT + (0.0 if neutral else hfa_pts)


@dataclass
class OffDef:
    mu: float                    # league-average points per team-game
    off: dict[str, float]        # points scored above average
    deff: dict[str, float]       # points prevented below average


def offdef_ratings(games: list[Game], hfa_pts: float, lam: float = RIDGE_LAMBDA,
                   prev_games: list[Game] | None = None, prior_weight: float = PRIOR_WEIGHT) -> OffDef:
    """Weighted ridge fit of points = mu + off[team] - def[opp] +/- hfa/2.

    This season's completed games have weight 1; last season's games (if given) have
    weight `prior_weight`, which carries ratings over the way Elo's regression does and
    keeps early-season ratings from being all zero.
    """
    n = len(ABBRS)
    rows, y, w = [], [], []
    sources = [(games, 1.0)]
    if prev_games and prior_weight > 0:
        sources.append((prev_games, prior_weight))
    for src, weight in sources:
        for g in src:
            if not g.completed:
                continue
            half = 0.0 if g.neutral else hfa_pts / 2
            for team, opp, pts, sign in ((g.home, g.away, g.home_score, 1), (g.away, g.home, g.away_score, -1)):
                x = np.zeros(2 * n)
                x[INDEX[team]] = 1.0
                x[n + INDEX[opp]] = -1.0
                rows.append(x)
                y.append(pts - sign * half)
                w.append(weight)
    if not rows:
        return OffDef(22.0, {a: 0.0 for a in ABBRS}, {a: 0.0 for a in ABBRS})
    X, y, w = np.array(rows), np.array(y), np.array(w)
    mu = float(np.average(y, weights=w))
    Xw = X * w[:, None]
    beta = np.linalg.solve(X.T @ Xw + lam * np.eye(2 * n), Xw.T @ (y - mu))
    off = {a: float(beta[INDEX[a]]) for a in ABBRS}
    deff = {a: float(beta[n + INDEX[a]]) for a in ABBRS}
    return OffDef(mu, off, deff)


def offdef_points(r: OffDef, team: str, opp: str, home_sign: int, hfa_pts: float, neutral: bool) -> float:
    """Expected points for `team` against `opp` before weather. home_sign = +1 home, -1 away."""
    half = 0.0 if neutral else hfa_pts / 2
    return r.mu + r.off[team] - r.deff[opp] + home_sign * half
