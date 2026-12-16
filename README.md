# NFL Playoff Odds

Monte Carlo simulator for each team's chance of making the NFL playoffs, given the
current standings and remaining schedule. Applies the official seeding and
tiebreaker rules, and lets you lock in game results to see "what if" odds.

## Run

```
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt     # macOS/Linux: .venv/bin/python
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

## A team's odds week by week

Pick a team (click its name in a table, or use the **Show** filter), then **Odds by week** on its card, to open a
chart of its chances (playoffs, division, #1 seed) at the start of every week of
the selected season. Each point is a full no-look-ahead replay at 2,000 simulated seasons, computed once per
season and model setting in a background thread (`GET /api/trajectory`); the chart fills in as weeks finish.
The spoiler switch applies: in a replay with actual results hidden, the chart stops at the replay week.
Hover or use the arrow keys for values, click a week to jump to that replay, or turn on **Show table**.
Link straight to a team with `#team/<abbr>`, e.g. http://localhost:5000/?season=2025&week=10#team/CAR.

The dialog's own filter switches to the whole league: a heatmap with every team (grouped by division) by week,
switchable between playoffs, division and #1 seed. `#league` links straight to the league view.

## Focusing on one team

Click a team's name in any table, or use the **Show** filter in the top bar, to focus the whole page on one team (link:
`/?team=BUF`, which also works with `season` and `week`). With a team selected the page shows:

- a summary card: playoff, division and #1-seed odds, projected final record, the chance of finishing at each seed, and the
  team's ratings (in a replay with actual results on, its real final seed);
- its division table, then its conference table with the team highlighted (the other conference is hidden);
- **What if…** listing only that team's remaining games. Picks made for other games are kept and still count.

**Whole league** on the card, or the filter, returns to the full page.

## How it was built

Version 1.0 was built by Claude Code (Claude Opus 5.5, high reasoning effort) from an empty folder in one
session. The **AI build** tab of How it works shows the model, approximate token usage, tool calls and lines
of code, read from `build_info.json`. Regenerate it with
`python tools/build_stats.py --transcripts <Claude Code project folder>` (aggregates only, no conversation text).

## Deploy to Render

The app is a Python web service (Flask behind gunicorn), not a static site: the page calls `/api/*`.

1. Push this repo to GitHub.
2. In Render: **New → Blueprint**, pick the repo. `render.yaml` creates the web service
   (`pip install -r requirements.txt`, then `gunicorn app:app -c gunicorn.conf.py`, health check `/healthz`).
   Or **New → Web Service** and enter those two commands by hand. A *Static Site* will not work.
3. Wait for the deploy to show **Live**. The first request after a deploy or wake-up takes 30–60 s while the
   current season loads from ESPN.

Notes:
- **One gunicorn worker** (with 8 threads) on purpose: season caches, replay views and the week-by-week jobs
  live in process memory.
- **Committed data snapshot.** Render wipes the disk on every restart, so the files that never change (past
  seasons, betting lines, pass rates, ten years of stadium weather) are committed under `data/`; see `.gitignore`.
  Only the current season's scores, forecasts and observed weather are fetched at runtime.
- **Memory.** About 110 MB resident after a live run, a replay and three week-by-week jobs, so it fits the 512 MB
  plans. `PRELOAD_SEASONS=current` loads past seasons on demand; `MAX_VIEWS` caps cached replay views (default 40).
- **Free plan** instances sleep after 15 minutes without traffic and take about a minute to wake.
- **Speed.** Render's small instances get a fraction of a CPU: 10,000 simulated seasons took about 19 s there
  (3 s on a laptop), so the page defaults to 5,000.
- **Weather forecasts** for all stadiums come from one Open-Meteo request, retried on rate limits and server errors.
  Render's shared IP addresses often exhaust Open-Meteo's free daily quota; then Open-Meteo is skipped until the
  quota resets and the **US National Weather Service** (`api.weather.gov`, about 7 days ahead) is used instead.
  If both fail, games show typical weather (the tooltip says why) and a background thread retries every 5 minutes.
  `GET /api/status` shows each stadium's forecast source and the last error; problems are also in Render's log.
- Next season: the weather archives are named for the season they serve (`archive_*_2026.json`). When ESPN's
  current season becomes 2027, run the app locally once so it downloads `archive_*_2027.json`, then commit them
  (and add `season_2026.json` / `pass_rates_2026.json` to the committed list in `.gitignore`).
