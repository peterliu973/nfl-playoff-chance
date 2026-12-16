# NFL Playoff Odds

Monte Carlo simulator for each team's chance of making the NFL playoffs, given the
current standings and remaining schedule. Applies the official seeding and
tiebreaker rules, and lets you lock in game results to see "what if" odds.

## Run

```
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt     # macOS/Linux: .venv/bin/python
.venv/Scripts/python app.py
```

Open http://localhost:5000. Run the tests with `.venv/Scripts/python -m pytest`.

The **How it works** button opens the technical write-up (data pipeline, models, simulation, noise,
weather, home field, tiebreakers, limitations) with live parameter values from `GET /api/config`.
Link straight to a tab with `#about/<tab>`, e.g. http://localhost:5000/#about/weather.

## How a game's win chance is set

1. **Betting line** (DraftKings via ESPN) when posted, usually for this week and next:
   P(home) = Φ(−spread / 13.5).
2. Otherwise the **offense/defense + weather model**: ridge-regression offense and defense
   ratings from this season's scores, plus home-field advantage, minus weather penalties
   (wind for pass-heavy offenses, cold, dome/warm teams in the cold, heavy rain/snow).
   Weather: Open-Meteo forecast within 10 days, typical weather for the stadium and date after that.
3. With the model toggled off, **Elo** (carried over from last season, regressed 1/3 to the mean).

Each simulated season also draws a season-long strength shift per team (the noise slider)
and nudges ratings after every simulated game, so streaks carry forward.

Tuning constants: `nfl_odds/weather.py` (weather effects), `nfl_odds/ratings.py` (Elo, ridge),
`nfl_odds/simulate.py` (noise, in-season updates, defaults). Data is cached in `data/`.

## Replaying past weeks

Use the **season** and **week** controls (or a link such as `/?season=2025&week=10`) to see the odds as they
stood at the start of any week since 2021. Only information available at that time is used: earlier results,
that week's opening betting lines, and observed weather as a stand-in for the forecast. Turn on
**Show actual results** to see what really happened, plus a scorecard (Brier score and log loss against coin-flip
and base-rate baselines). Add `&hindsight=1` to a link to open with it on.

On first start the server downloads about ten seasons of hourly stadium weather from Open-Meteo in the background.
The API rate-limits this, so it takes a few minutes; weather shows as "loading" until it is done. It then preloads
every season since 2021 (results plus about 270 per-game line requests each). Everything is cached in `data/`.
