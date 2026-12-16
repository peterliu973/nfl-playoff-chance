"""NFL playoff seeding with the official tiebreaking procedures.

Implemented steps, in order:

Division (2 or more clubs)          Wild card / seeding (2 clubs)      Wild card (3+ clubs)
  1. head-to-head                     1. head-to-head                    0. keep only the top club per division
  2. division record                  2. conference record               1. head-to-head sweep
  3. common games                     3. common games (min. 4)           2. conference record
  4. conference record                4. strength of victory             3. common games (min. 4)
  5. strength of victory              5. strength of schedule            4. strength of victory
  6. strength of schedule             6. net points, conference games    5. strength of schedule
  7. net points, common games         7. net points, all games           6. net points, conference games
  8. net points, all games            8. coin toss                       7. net points, all games
  9. coin toss                                                            8. coin toss

Skipped: the "combined ranking in points scored and allowed" steps and net touchdowns.
They almost never decide a tie and need per-game point totals rather than margins.

Whenever a step removes some clubs but leaves more than one, the procedure restarts
from step 1 with the clubs that remain (two-club format if two remain), as the rules
require. Two tied clubs from the same division always use the division procedure.
"""

from __future__ import annotations

import random
from collections import defaultdict

from .teams import CONFERENCES, DIVISIONS, TEAMS

EPS = 1e-9

# A team's game log entry: (opponent, result 1 / 0.5 / 0, margin = own points - opponent points)
Entry = tuple[str, float, int]


class Season:
    """Final standings data for one (real or simulated) season."""

    def __init__(self, logs: dict[str, list[Entry]], rng: random.Random | None = None):
        self.logs = logs
        self.rng = rng or random.Random()
        self.wlt: dict[str, tuple[int, int, int]] = {}
        for t, log in logs.items():
            w = sum(1 for e in log if e[1] == 1.0)
            l = sum(1 for e in log if e[1] == 0.0)
            self.wlt[t] = (w, l, len(log) - w - l)

    @classmethod
    def from_games(cls, games: list[tuple[str, str, int]], rng: random.Random | None = None) -> "Season":
        """games: (home, away, home margin)."""
        logs: dict[str, list[Entry]] = {t: [] for t in TEAMS}
        for home, away, m in games:
            r = 1.0 if m > 0 else 0.0 if m < 0 else 0.5
            logs[home].append((away, r, m))
            logs[away].append((home, 1.0 - r, -m))
        return cls(logs, rng)

    # --- basic records ---------------------------------------------------------
    def pct(self, t: str) -> float:
        w, l, tie = self.wlt[t]
        n = w + l + tie
        return (w + 0.5 * tie) / n if n else 0.0

    @staticmethod
    def _pct(entries) -> float:
        entries = list(entries)
        return sum(e[1] for e in entries) / len(entries) if entries else 0.0

    def pct_vs(self, t: str, opps) -> float:
        return self._pct(e for e in self.logs[t] if e[0] in opps)

    # --- tiebreak step values (higher is better) -------------------------------
    def h2h(self, teams):
        s = set(teams)
        return {t: self.pct_vs(t, s - {t}) for t in teams}

    def h2h_sweep(self, teams):
        """+1 if a club beat every other tied club, -1 if it lost to every one, else 0."""
        out = {}
        for t in teams:
            beat_all = lost_all = True
            for o in teams:
                if o == t:
                    continue
                res = [e[1] for e in self.logs[t] if e[0] == o]
                if not res:
                    beat_all = lost_all = False
                    break
                beat_all &= all(r == 1.0 for r in res)
                lost_all &= all(r == 0.0 for r in res)
            out[t] = 1 if beat_all else -1 if lost_all else 0
        return out

    def division_record(self, teams):
        return {t: self.pct_vs(t, set(DIVISIONS[TEAMS[t].division]) - {t}) for t in teams}

    def conference_record(self, teams):
        return {t: self._pct(e for e in self.logs[t] if TEAMS[e[0]].conf == TEAMS[t].conf) for t in teams}

    def _common_opps(self, teams) -> set[str]:
        sets = [{e[0] for e in self.logs[t]} for t in teams]
        return set.intersection(*sets)

    def common_games(self, teams, minimum: int = 0):
        common = self._common_opps(teams)
        counts = {t: sum(1 for e in self.logs[t] if e[0] in common) for t in teams}
        if minimum and min(counts.values()) < minimum:
            return {t: 0.0 for t in teams}       # step does not apply
        return {t: self.pct_vs(t, common) for t in teams}

    def _combined_pct(self, opps: list[str]) -> float:
        w = l = tie = 0
        for o in opps:
            a, b, c = self.wlt[o]
            w, l, tie = w + a, l + b, tie + c
        n = w + l + tie
        return (w + 0.5 * tie) / n if n else 0.0

    def strength_of_victory(self, teams):
        return {t: self._combined_pct([e[0] for e in self.logs[t] if e[1] == 1.0]) for t in teams}

    def strength_of_schedule(self, teams):
        return {t: self._combined_pct([e[0] for e in self.logs[t]]) for t in teams}

    def net_points_common(self, teams):
        common = self._common_opps(teams)
        return {t: sum(e[2] for e in self.logs[t] if e[0] in common) for t in teams}

    def net_points_conference(self, teams):
        return {t: sum(e[2] for e in self.logs[t] if TEAMS[e[0]].conf == TEAMS[t].conf) for t in teams}

    def net_points_all(self, teams):
        return {t: sum(e[2] for e in self.logs[t]) for t in teams}

    # --- procedures ------------------------------------------------------------
    def _run(self, teams: list[str], steps, restart) -> str:
        for step in steps:
            vals = step(teams)
            best = max(vals.values())
            keep = [t for t in teams if vals[t] >= best - EPS]
            if len(keep) == 1:
                return keep[0]
            if len(keep) < len(teams):
                return restart(keep)
        return self.rng.choice(sorted(teams))      # coin toss

    def division_break(self, teams: list[str]) -> str:
        """Best club among clubs of one division tied on overall record."""
        if len(teams) == 1:
            return teams[0]
        steps = [self.h2h, self.division_record, self.common_games, self.conference_record,
                 self.strength_of_victory, self.strength_of_schedule,
                 self.net_points_common, self.net_points_all]
        return self._run(teams, steps, self.division_break)

    def wildcard_break(self, teams: list[str]) -> str:
        """Best club among clubs of one conference tied on overall record."""
        by_div: dict[str, list[str]] = defaultdict(list)
        for t in teams:
            by_div[TEAMS[t].division].append(t)
        if len(by_div) == 1:
            return self.division_break(teams)
        cut = [self.division_break(sorted(ts)) for ts in by_div.values()]
        if len(cut) == 2:
            steps = [self.h2h, self.conference_record, lambda ts: self.common_games(ts, 4),
                     self.strength_of_victory, self.strength_of_schedule,
                     self.net_points_conference, self.net_points_all]
        else:
            steps = [self.h2h_sweep, self.conference_record, lambda ts: self.common_games(ts, 4),
                     self.strength_of_victory, self.strength_of_schedule,
                     self.net_points_conference, self.net_points_all]
        return self._run(cut, steps, self.wildcard_break)

    def pick_best(self, pool: list[str], kind: str) -> str:
        best = max(self.pct(t) for t in pool)
        top = sorted(t for t in pool if self.pct(t) >= best - EPS)
        if len(top) == 1:
            return top[0]
        return self.division_break(top) if kind == "division" else self.wildcard_break(top)

    def rank(self, pool: list[str], kind: str) -> list[str]:
        pool, order = list(pool), []
        while pool:
            t = self.pick_best(pool, kind)
            order.append(t)
            pool.remove(t)
        return order

    def seeds(self, conf: str) -> list[str]:
        """The 7 playoff teams of a conference in seed order."""
        winners = [self.pick_best(sorted(DIVISIONS[d]), "division")
                   for d in DIVISIONS if TEAMS[DIVISIONS[d][0]].conf == conf]
        top4 = self.rank(winners, "wildcard")
        pool = sorted(t for t in TEAMS if TEAMS[t].conf == conf and t not in winners)
        wild = []
        for _ in range(3):
            t = self.pick_best(pool, "wildcard")
            wild.append(t)
            pool.remove(t)
        return top4 + wild

    def all_seeds(self) -> dict[str, list[str]]:
        return {c: self.seeds(c) for c in CONFERENCES}
