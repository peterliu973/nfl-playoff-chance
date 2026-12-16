"""Monte Carlo simulation of the rest of the regular season.

For every remaining game we compute a base expected home margin and its standard
deviation from, in order of preference:
  1. the betting spread (if posted and spreads are enabled)
  2. the offense/defense + weather model (if the weather toggle is on)
  3. Elo

Each simulated season then:
  * draws a season-long strength shift for every team ~ N(0, noise_sd) points
  * plays games in kickoff order: margin ~ N(base + shift_home - shift_away, sd)
  * after each game nudges the two shifts by HOT_K * (margin - expected), so a team
    that over-performs in one simulated week is stronger in its later weeks
  * seeds both conferences with the official tiebreakers
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

import numpy as np

from . import espn, weather
from .ratings import elo_margin, elo_ratings, offdef_points, offdef_ratings
from .teams import ABBRS, CONFERENCES, INDEX, TEAMS
from .tiebreakers import Season

HOT_K = 0.04                # points of rating change per point of margin surprise
TIE_SHARE_OF_ZERO = 0.1     # of draws that round to 0, the share that stay ties (~0.3% of games)
DEFAULT_HFA = 1.7
DEFAULT_NOISE = 1.6


@dataclass
class Settings:
    sims: int = 10_000
    use_weather_model: bool = True
    use_spreads: bool = True
    hfa_pts: float = DEFAULT_HFA
    noise_sd: float = DEFAULT_NOISE
    forced: dict[str, str] = field(default_factory=dict)    # game id -> "home" | "away"
    seed: int | None = None
    season: int | None = None          # None = current season
    as_of_week: int | None = None      # None = live; W = replay from the start of week W


@dataclass
class SeasonData:
    year: int
    games: list[espn.Game]             # what the simulation sees (masked in a replay)
    prev_games: list[espn.Game]
    pass_rates: dict[str, float]
    weather: dict[str, dict]
    loaded_at: str
    team_meta: dict[str, dict] = field(default_factory=dict)
    actual_games: list[espn.Game] = field(default_factory=list)   # the real season, for hindsight
    lines: dict[str, dict] = field(default_factory=dict)          # historical opening/closing lines
    current_season: int | None = None
    as_of_week: int | None = None
    as_of: str | None = None

    @property
    def live_week(self) -> int | None:
        """First week with an unplayed game in reality (None once the season is over)."""
        src = self.actual_games or self.games
        weeks = [g.week for g in src if not g.completed]
        return min(weeks) if weeks else None


def load_season(year: int | None = None, refresh: bool = False, current: int | None = None) -> SeasonData:
    """The real season as it stands now. For the current season this is also the live view."""
    current = current or espn.current_season_year()
    year = year or current
    is_current = year == current
    games = espn.fetch_season(year, refresh=refresh and is_current, final=not is_current)
    prev = espn.fetch_season(year - 1, final=True)
    rates = espn.fetch_pass_rates(year, refresh=refresh and is_current)
    lines = espn.fetch_lines(year, games)
    wx = weather.game_weather(games, year, refresh=refresh, current_season=current) if is_current else {}
    espn.prefetch_logos()
    return SeasonData(year, games, prev, rates, wx, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      espn.team_meta(year), actual_games=games, lines=lines, current_season=current)


def load_data(refresh: bool = False) -> SeasonData:
    return load_season(refresh=refresh)


def _spread_text(home: str, away: str, spread_home: float) -> str:
    if spread_home == 0:
        return "PK"
    return f"{home} {spread_home:g}" if spread_home < 0 else f"{away} -{spread_home:g}"


def make_view(data: SeasonData, as_of_week: int) -> SeasonData:
    """The season as it looked at the start of `as_of_week`: later results hidden, only
    that week's opening lines, weather as it would have been known then."""
    games = []
    for g in data.actual_games:
        if g.week < as_of_week:
            games.append(g)
            continue
        spread = text = ou = None
        if g.week == as_of_week:
            line = data.lines.get(g.id) or {}
            if line.get("open_spread") is not None:
                spread, ou = line["open_spread"], line.get("open_total")
                text = _spread_text(g.home, g.away, spread)
            elif not g.completed:                     # not played yet in reality: current line
                spread, ou, text = g.spread_home, g.over_under, g.spread_text
        games.append(replace(g, completed=False, home_score=None, away_score=None,
                             spread_home=spread, over_under=ou, spread_text=text))
    week_games = [g for g in data.actual_games if g.week == as_of_week]
    first = min(datetime.fromisoformat(g.date.replace("Z", "+00:00")) for g in week_games)
    as_of = first - timedelta(hours=12)
    wx = weather.game_weather(games, data.year, now=as_of, current_season=data.current_season)
    return replace(data, games=games, weather=wx, as_of_week=as_of_week,
                   as_of=as_of.isoformat(timespec="minutes"))


def scorecard(teams: list[dict], actual_seeds: dict[str, list[str]]) -> dict:
    """Brier score and log loss of the predicted probabilities against what happened."""
    made = {t for seeds in actual_seeds.values() for t in seeds}
    div = {t for seeds in actual_seeds.values() for t in seeds[:4]}
    top = {seeds[0] for seeds in actual_seeds.values()}

    def metrics(key, outcome, base_rate):
        p = np.array([t[key] for t in teams])
        y = np.array([1.0 if t["abbr"] in outcome else 0.0 for t in teams])
        pc = np.clip(p, 1e-3, 1 - 1e-3)
        return {
            "brier": float(np.mean((p - y) ** 2)),
            "log_loss": float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))),
            "brier_coin": 0.25,
            "brier_base": float(np.mean((base_rate - y) ** 2)),
            "log_loss_coin": math.log(2),
            "log_loss_base": float(-np.mean(y * math.log(base_rate) + (1 - y) * math.log(1 - base_rate))),
            "base_rate": base_rate,
        }

    made_sorted = sorted((t for t in teams if t["abbr"] in made), key=lambda t: t["playoff"])
    missed_sorted = sorted((t for t in teams if t["abbr"] not in made), key=lambda t: -t["playoff"])
    return {
        "playoff": metrics("playoff", made, 14 / 32),
        "division_win": metrics("division_win", div, 8 / 32),
        "bye": metrics("bye", top, 2 / 32),
        "surprise_in": {"abbr": made_sorted[0]["abbr"], "p": made_sorted[0]["playoff"]} if made_sorted else None,
        "surprise_out": {"abbr": missed_sorted[0]["abbr"], "p": missed_sorted[0]["playoff"]} if missed_sorted else None,
    }


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def game_expectations(data: SeasonData, s: Settings) -> list[dict]:
    """Base expected margin, sd and display info for every remaining game."""
    elo = elo_ratings(data.prev_games, data.games, s.hfa_pts)
    od = offdef_ratings(data.games, s.hfa_pts, prev_games=data.prev_games)
    league_pass = (sum(data.pass_rates.values()) / len(data.pass_rates)) if data.pass_rates else 0.55
    out = []
    for g in data.games:
        if g.completed:
            continue
        wx = data.weather.get(g.id, {"kind": "unknown"})
        pr_h = data.pass_rates.get(g.home, league_pass)
        pr_a = data.pass_rates.get(g.away, league_pass)
        pen_h = weather.offense_penalty(g.home, wx, pr_h, league_pass)
        pen_a = weather.offense_penalty(g.away, wx, pr_a, league_pass)
        proj_h = offdef_points(od, g.home, g.away, 1, s.hfa_pts, g.neutral) - pen_h
        proj_a = offdef_points(od, g.away, g.home, -1, s.hfa_pts, g.neutral) - pen_a

        if s.use_spreads and g.spread_home is not None:
            mean, sd, source = -g.spread_home, weather.BASE_SD, "spread"
        elif s.use_weather_model:
            mean, sd, source = proj_h - proj_a, weather.margin_sd(wx), "model"
        else:
            mean, sd, source = elo_margin(elo[g.home], elo[g.away], s.hfa_pts, g.neutral), weather.BASE_SD, "elo"

        out.append({
            "id": g.id, "week": g.week, "date": g.date, "time_valid": g.time_valid,
            "home": g.home, "away": g.away,
            "venue": g.venue, "neutral": g.neutral,
            "mean": mean, "sd": sd, "p_home": _phi(mean / sd), "source": source,
            "spread_text": g.spread_text, "over_under": g.over_under,
            "proj_home": round(proj_h, 1), "proj_away": round(proj_a, 1),
            "weather_pen_home": round(pen_h, 2), "weather_pen_away": round(pen_a, 2),
            "weather": wx, "forced": s.forced.get(g.id),
        })
    return out


def _draw_margins(exp: list[dict], s: Settings, rng: np.random.Generator) -> np.ndarray:
    """(sims, games) array of simulated home margins, ties as 0."""
    n = s.sims
    shift = rng.normal(0.0, s.noise_sd, (n, len(ABBRS))) if s.noise_sd > 0 else np.zeros((n, len(ABBRS)))
    margins = np.zeros((n, len(exp)), dtype=np.int16)
    for j, e in enumerate(exp):                       # exp is in kickoff order
        h, a = INDEX[e["home"]], INDEX[e["away"]]
        mu = e["mean"] + shift[:, h] - shift[:, a]
        x = rng.normal(mu, e["sd"])
        forced = s.forced.get(e["id"])
        if forced == "home":
            x = np.abs(x)
        elif forced == "away":
            x = -np.abs(x)
        m = np.rint(x)
        zero = m == 0
        if zero.any():
            direction = np.where(x >= 0, 1.0, -1.0)
            keep_tie = (rng.random(n) < TIE_SHARE_OF_ZERO) & (forced is None)
            m = np.where(zero & ~keep_tie, direction, m)
        margins[:, j] = m
        err = m - mu
        shift[:, h] += HOT_K * err
        shift[:, a] -= HOT_K * err
    return margins


def run(data: SeasonData, s: Settings) -> dict:
    t0 = time.perf_counter()
    exp = game_expectations(data, s)
    exp.sort(key=lambda e: (e["date"], e["id"]))
    rng = np.random.default_rng(s.seed)
    margins = _draw_margins(exp, s, rng)
    py_rng = random.Random(s.seed)

    base: dict[str, list] = {t: [] for t in ABBRS}
    for g in data.games:
        if g.completed:
            m = g.home_score - g.away_score
            r = 1.0 if m > 0 else 0.0 if m < 0 else 0.5
            base[g.home].append((g.away, r, m))
            base[g.away].append((g.home, 1.0 - r, -m))
    pairs = [(e["home"], e["away"]) for e in exp]

    playoff = dict.fromkeys(ABBRS, 0)
    div_win = dict.fromkeys(ABBRS, 0)
    seed_counts = {t: [0] * 7 for t in ABBRS}
    wins_total = dict.fromkeys(ABBRS, 0.0)
    wlt_total = {t: [0, 0, 0] for t in ABBRS}

    for i in range(s.sims):
        logs = {t: list(v) for t, v in base.items()}
        for (h, a), m in zip(pairs, margins[i].tolist()):
            r = 1.0 if m > 0 else 0.0 if m < 0 else 0.5
            logs[h].append((a, r, m))
            logs[a].append((h, 1.0 - r, -m))
        season = Season(logs, py_rng)
        for t in ABBRS:
            w, loss, tie = season.wlt[t]
            wins_total[t] += w + 0.5 * tie
            tot = wlt_total[t]
            tot[0] += w
            tot[1] += loss
            tot[2] += tie
        for conf in CONFERENCES:
            for k, t in enumerate(season.seeds(conf)):
                playoff[t] += 1
                seed_counts[t][k] += 1
                if k < 4:
                    div_win[t] += 1

    n = s.sims
    elo = elo_ratings(data.prev_games, data.games, s.hfa_pts)
    od = offdef_ratings(data.games, s.hfa_pts, prev_games=data.prev_games)
    current = Season.from_games([(g.home, g.away, g.home_score - g.away_score)
                                 for g in data.games if g.completed])
    pf = dict.fromkeys(ABBRS, 0)
    pa = dict.fromkeys(ABBRS, 0)
    for g in data.games:
        if g.completed:
            pf[g.home] += g.home_score; pa[g.home] += g.away_score
            pf[g.away] += g.away_score; pa[g.away] += g.home_score

    teams = []
    for t in ABBRS:
        w, l, tie = current.wlt[t]
        teams.append({
            "abbr": t, "name": TEAMS[t].name, "conf": TEAMS[t].conf, "division": TEAMS[t].division,
            "short": data.team_meta.get(t, {}).get("short", TEAMS[t].name.split()[-1]),
            "color": data.team_meta.get(t, {}).get("color", "#666666"),
            "alt_color": data.team_meta.get(t, {}).get("alt_color", "#999999"),
            "w": w, "l": l, "t": tie, "pf": pf[t], "pa": pa[t],
            "elo": round(elo[t]), "off": round(od.off[t], 1), "def": round(od.deff[t], 1),
            "pass_rate": round(data.pass_rates.get(t, float("nan")), 3) if t in data.pass_rates else None,
            "playoff": playoff[t] / n, "division_win": div_win[t] / n, "bye": seed_counts[t][0] / n,
            "seeds": [c / n for c in seed_counts[t]], "avg_wins": wins_total[t] / n,
            "proj_wlt": [round(c / n, 2) for c in wlt_total[t]],
        })

    actual = data.actual_games or data.games
    complete = all(g.completed for g in actual)
    replay = data.as_of_week is not None
    hindsight = None
    if replay:
        by_id = {g.id: g for g in actual}
        results = {e["id"]: {"home_score": by_id[e["id"]].home_score, "away_score": by_id[e["id"]].away_score}
                   for e in exp if by_id[e["id"]].completed}
        hindsight = {"results": results, "seeds": None, "scorecard": None}
        if complete:
            final = Season.from_games([(g.home, g.away, g.home_score - g.away_score) for g in actual],
                                      random.Random(0))
            seeds = final.all_seeds()
            hindsight["seeds"] = seeds
            hindsight["scorecard"] = scorecard(teams, seeds)

    return {
        "meta": {
            "season": data.year,
            "current_season": data.current_season or data.year,
            "mode": "replay" if replay else "live",
            "as_of_week": data.as_of_week,
            "as_of": data.as_of,
            "live_week": data.live_week,
            "season_complete": complete,
            "next_week": min((e["week"] for e in exp), default=None),
            "data_loaded": data.loaded_at,
            "sims": n, "seconds": round(time.perf_counter() - t0, 2),
            "settings": {"use_weather_model": s.use_weather_model, "use_spreads": s.use_spreads,
                         "hfa_pts": s.hfa_pts, "noise_sd": s.noise_sd},
            "league_avg_points": round(od.mu, 1),
        },
        "teams": teams,
        "games": [{k: v for k, v in e.items()} for e in exp],
        "hindsight": hindsight,
    }


# ---------------------------------------------------------------- week-by-week trajectories
TRAJECTORY_SIMS = 2000


def final_outcome(actual: list[espn.Game]) -> dict[str, dict] | None:
    """What actually happened, per team, once every game is played (else None)."""
    if not actual or not all(g.completed for g in actual):
        return None
    season = Season.from_games([(g.home, g.away, g.home_score - g.away_score) for g in actual],
                               random.Random(0))
    seeds = season.all_seeds()
    out = {}
    for t in ABBRS:
        conf_seeds = seeds[TEAMS[t].conf]
        k = conf_seeds.index(t) + 1 if t in conf_seeds else None
        w, l, tie = season.wlt[t]
        out[t] = {"playoff": float(k is not None), "division_win": float(k is not None and k <= 4),
                  "bye": float(k == 1), "seed": k, "w": w, "l": l, "t": tie}
    return out


def trajectory_weeks(data: SeasonData) -> list[int]:
    """Replay points for a season: the start of each week up to the live week (or the last week)."""
    actual = data.actual_games or data.games
    last = max(g.week for g in actual)
    live = data.live_week
    return list(range(1, (live if live is not None else last) + 1))


def trajectory_point(view: SeasonData, week: int, s: Settings) -> dict:
    """Odds for every team at the start of `week`, from a cheaper run than the main table."""
    r = run(view, replace(s, forced={}, seed=week))
    return {
        "week": week,
        "live": view.as_of_week is None,
        "as_of": view.as_of,
        "teams": {t["abbr"]: {"playoff": round(t["playoff"], 4), "division_win": round(t["division_win"], 4),
                              "bye": round(t["bye"], 4), "w": t["w"], "l": t["l"], "t": t["t"]}
                  for t in r["teams"]},
    }
