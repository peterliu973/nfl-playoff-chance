"use strict";

const $ = (id) => document.getElementById(id);
const QUICK_SIMS = 5000;
const darkMQ = window.matchMedia("(prefers-color-scheme: dark)");

const state = {
  forced: {},              // game id -> "home" | "away"
  result: null,
  prev: null,              // playoff % by team from the run before the current one
  teams: {},               // abbr -> team row of the current result
  week: null,              // selected week tab
  sort: { AFC: { key: "playoff", dir: -1 }, NFC: { key: "playoff", dir: -1 } },
  controller: null,
  timer: null,
  config: null,            // model constants from /api/config (About dialog)
  season: null,            // selected season (null until /api/seasons answers)
  asOf: null,              // replay week, or null for live
  hindsight: false,        // show actual results in a replay
  seasons: null,           // /api/seasons response
};

const COLUMNS = [
  { key: "team", label: "Team", cls: "l", val: (t) => t.short },
  { key: "record", label: "W-L-T", val: (t) => t.w + t.t / 2 - t.l / 1000 },
  { key: "avg_wins", label: "Proj. W", val: (t) => t.avg_wins, tip: "Average final win total across all simulated seasons" },
  { key: "playoff", label: "Playoffs", val: (t) => t.playoff },
  { key: "division_win", label: "Division", val: (t) => t.division_win },
  { key: "bye", label: "#1 seed", val: (t) => t.bye, tip: "Chance of the #1 seed, the only first-round bye" },
  { key: "seeds", label: "Seeds", val: (t) => t.bye * 4 + sum(t.seeds.slice(1, 4)) * 2 + sum(t.seeds.slice(4)),
    tip: "Where the team finishes. Hover a bar for each seed's chance." },
  { key: "elo", label: "Elo", val: (t) => t.elo, tip: "Elo rating: 1500 is average, +25 is about one point better" },
];

// ---------------------------------------------------------------- helpers
function columns() {
  const h = state.result?.hindsight;
  if (!(state.hindsight && h && h.seeds)) return COLUMNS;
  const actualSeed = (t) => {
    const i = (h.seeds[t.conf] || []).indexOf(t.abbr);
    return i < 0 ? 99 : i + 1;
  };
  const cols = [...COLUMNS];
  cols.splice(4, 0, { key: "actual", label: "Actual", val: (t) => -actualSeed(t), seed: actualSeed,
    tip: "What really happened: the team's final seed, or out" });
  return cols;
}

function sum(a) { return a.reduce((x, y) => x + y, 0); }

function fmtPct(p) {
  if (p >= 1) return "100%";
  if (p > 0.999) return ">99.9%";
  if (p <= 0) return "0%";
  if (p < 0.001) return "<0.1%";
  return (p * 100).toFixed(1) + "%";
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function rgb(hex) {
  const n = parseInt(hex.replace("#", ""), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function luminance(hex) {
  const [r, g, b] = rgb(hex).map((v) => {
    v /= 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function colorDistance(a, b) {
  const [x, y] = [rgb(a), rgb(b)];
  return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
}
/** A team color that stays visible on the current surface. */
function teamColor(abbr) {
  const t = state.teams[abbr];
  if (!t) return "#888888";
  const dark = darkMQ.matches;
  const lum = luminance(t.color);
  if (dark && lum < 0.03 && luminance(t.alt_color) > lum) return t.alt_color;
  if (!dark && lum > 0.85) return t.alt_color;
  return t.color;
}

function visibleOnSurface(hex) {
  const lum = luminance(hex);
  return darkMQ.matches ? lum > 0.03 : lum < 0.8;
}

function logo(abbr, cls = "logo") {
  const t = state.teams[abbr];
  const name = t ? t.name : abbr;
  const chip = `<span class="chip" style="--team:${teamColor(abbr)}">${abbr}</span>`;
  return `<picture><source srcset="/logo/${abbr}.png?dark=1" media="(prefers-color-scheme: dark)">` +
    `<img class="${cls}" src="/logo/${abbr}.png" alt="${esc(name)}" width="28" height="28" loading="lazy" ` +
    `onerror="this.parentNode.outerHTML='${chip.replace(/'/g, "&#39;").replace(/"/g, "&quot;")}'"></picture>`;
}

// ---------------------------------------------------------------- running
function body(sims) {
  return {
    sims,
    use_weather_model: $("useWeather").checked,
    use_spreads: $("useSpreads").checked,
    hfa_pts: parseFloat($("hfa").value),
    noise_sd: parseFloat($("noise").value),
    forced: state.forced,
    season: state.season,
    as_of_week: state.asOf,
  };
}

async function run(sims) {
  if (state.controller) state.controller.abort();
  const controller = new AbortController();
  state.controller = controller;
  setStatus(`Simulating ${sims.toLocaleString()} seasons…`, true);
  $("tables").classList.add("busy");
  const slow = setTimeout(() => {
    if (state.controller === controller)
      setStatus(`Loading the ${state.season ?? ""} season from ESPN. The first time takes up to a minute; after that it is cached…`, true);
  }, 3000);
  try {
    const res = await fetch("/api/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body(sims)),
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`server error ${res.status}`);
    const data = await res.json();
    if (state.result) state.prev = Object.fromEntries(state.result.teams.map((t) => [t.abbr, t.playoff]));
    state.result = data;
    state.teams = Object.fromEntries(data.teams.map((t) => [t.abbr, t]));
    render();
    const picks = Object.keys(state.forced).length;
    setStatus(`${data.meta.sims.toLocaleString()} simulated seasons in ${data.meta.seconds}s` +
      (picks ? ` · ${picks} result${picks > 1 ? "s" : ""} locked` : "") +
      (state.prev ? " · arrows show the change from the previous run" : ""));
  } catch (err) {
    if (err.name !== "AbortError") setStatus(`Could not run the simulation: ${err.message}`);
  } finally {
    clearTimeout(slow);
    if (state.controller === controller) {
      state.controller = null;
      $("tables").classList.remove("busy");
    }
  }
}

function scheduleQuickRun() {
  clearTimeout(state.timer);
  state.timer = setTimeout(() => run(Math.min(QUICK_SIMS, parseInt($("sims").value, 10))), 350);
}

function setStatus(text, busy = false) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("busy", busy);
}

// ---------------------------------------------------------------- rendering
function render() {
  tips.clear();
  const m = state.result.meta;
  const loaded = new Date(m.data_loaded).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  $("meta").textContent = m.mode === "replay"
    ? `${m.season} season · replay from the start of Week ${m.as_of_week} · data fetched ${loaded}`
    : `${m.season} season · ${m.next_week ? `next up: Week ${m.next_week}` : "regular season complete"} · data fetched ${loaded}`;
  renderReplayBar();
  renderScorecard();
  for (const conf of ["AFC", "NFC"]) renderTable(conf, state.result.teams.filter((t) => t.conf === conf));
  renderGames();
  if ($("about").open) fillAboutLive();
}

function renderTable(conf, teams) {
  const cols = columns();
  if (!cols.some((c) => c.key === state.sort[conf].key)) state.sort[conf] = { key: "playoff", dir: -1 };
  const { key, dir } = state.sort[conf];
  const col = cols.find((c) => c.key === key);
  if (key === "team") teams.sort((a, b) => dir * a.short.localeCompare(b.short));
  else teams.sort((a, b) => dir * (col.val(a) - col.val(b)) || (b.playoff - a.playoff) || (b.avg_wins - a.avg_wins));

  const head = "<thead><tr>" + cols.map((c) => {
    const sort = c.key === key ? (dir < 0 ? "descending" : "ascending") : "none";
    const tipAttr = c.tip ? ` data-tip="${esc(c.tip)}"` : "";
    return `<th class="${c.cls || ""}" aria-sort="${sort}"><button data-key="${c.key}"${tipAttr}>${c.label}</button></th>`;
  }).join("") + "</tr></thead>";

  const showLine = key === "playoff" && dir < 0;
  let rows = "";
  teams.forEach((t, i) => {
    if (showLine && i === 7) rows += `<tr class="line-row"><td colspan="${cols.length}"><div>Playoff line</div></td></tr>`;
    rows += rowHtml(t, cols);
  });
  const table = $("table-" + conf);
  table.innerHTML = head + "<tbody>" + rows + "</tbody>";
  table.querySelectorAll("th button").forEach((b) => b.addEventListener("click", () => {
    const s = state.sort[conf];
    if (s.key === b.dataset.key) s.dir = -s.dir;
    else { s.key = b.dataset.key; s.dir = b.dataset.key === "team" ? 1 : -1; }
    render();
  }));
}

function rowHtml(t, cols) {
  const actualCol = cols.find((c) => c.key === "actual");
  let actualCell = "";
  if (actualCol) {
    const seed = actualCol.seed(t);
    actualCell = seed < 99
      ? `<td><span class="actual in" title="Made the playoffs as the #${seed} seed">✓ #${seed}</span></td>`
      : `<td><span class="actual out" title="Missed the playoffs">✗ Out</span></td>`;
  }
  const rec = `${t.w}-${t.l}${t.t ? "-" + t.t : ""}`;
  const sign = (v) => (v > 0 ? "+" : "") + v.toFixed(1);
  const teamTip = tip(`<div class="tt-title">${esc(t.name)}</div><table>
    <tr><td>Record</td><td>${rec}</td></tr>
    <tr><td>Points for / against</td><td>${t.pf} / ${t.pa}</td></tr>
    <tr><td>Elo</td><td>${t.elo}</td></tr>
    <tr><td>Offense (pts vs avg)</td><td>${sign(t.off)}</td></tr>
    <tr><td>Defense (pts vs avg)</td><td>${sign(t.def)}</td></tr>
    ${t.pass_rate ? `<tr><td>Pass rate</td><td>${Math.round(t.pass_rate * 100)}%</td></tr>` : ""}
  </table>`);
  let delta = "";
  if (state.prev && t.abbr in state.prev) {
    const d = (t.playoff - state.prev[t.abbr]) * 100;
    if (Math.abs(d) >= 0.5) delta = `<span class="delta ${d > 0 ? "up" : "down"}">${d > 0 ? "▲" : "▼"} ${Math.abs(d).toFixed(1)}</span>`;
  }
  return `<tr class="${t.playoff < 0.001 ? "faded" : ""}">
    <td class="l teamcell" style="--team:${teamColor(t.abbr)}">
      <div class="team" data-tt="${teamTip}">${logo(t.abbr)}
        <span class="tname"><b>${esc(t.short)}</b><small>${t.abbr} · ${esc(t.division.split(" ")[1])}</small></span>
      </div>
    </td>
    <td>${rec}</td>
    <td>${t.avg_wins.toFixed(1)}</td>
    <td><div class="hero"><span class="bar"><i style="width:${(t.playoff * 100).toFixed(1)}%"></i></span>
      <span class="num">${fmtPct(t.playoff)}${delta}</span></div></td>
    ${actualCell}
    <td>${fmtPct(t.division_win)}</td>
    <td>${fmtPct(t.bye)}</td>
    <td>${seedBar(t)}</td>
    <td class="muted">${t.elo}</td>
  </tr>`;
}

const tips = new Map();
let tipId = 0;
function tip(html) { const id = "t" + tipId++; tips.set(id, html); return id; }

function seedBar(t) {
  const s = t.seeds;
  const parts = [
    ["seg-bye", s[0]],
    ["seg-div", s[1] + s[2] + s[3]],
    ["seg-wc", s[4] + s[5] + s[6]],
    ["seg-out", Math.max(0, 1 - t.playoff)],
  ].filter((p) => p[1] > 0.0005);
  const rows = s.map((p, i) => `<tr><td>Seed ${i + 1}${i === 0 ? " (bye)" : i < 4 ? " (division)" : " (wild card)"}</td><td>${fmtPct(p)}</td></tr>`).join("") +
    `<tr><td>Misses playoffs</td><td>${fmtPct(1 - t.playoff)}</td></tr>`;
  const id = tip(`<div class="tt-title">${esc(t.name)}</div><table>${rows}</table>`);
  const segs = parts.map((p) => `<i class="${p[0]}" style="flex:${p[1]}"></i>`).join("");
  return `<div class="seedhit" data-tt="${id}"><div class="seedbar" role="img" aria-label="${esc(t.short)} seed odds">${segs}</div></div>`;
}

// ---------------------------------------------------------------- games panel
const ICONS = {
  dome: '<path d="M3 13a7 7 0 0 1 14 0M2 13h16M10 6V4"/>',
  sun: '<circle cx="10" cy="10" r="3.5"/><path d="M10 2v2M10 16v2M2 10h2M16 10h2M4.3 4.3l1.4 1.4M14.3 14.3l1.4 1.4M4.3 15.7l1.4-1.4M14.3 5.7l1.4-1.4"/>',
  wind: '<path d="M2 8h10a2.5 2.5 0 1 0-2.5-2.5M2 12h13a2.5 2.5 0 1 1-2.5 2.5"/>',
  snow: '<path d="M10 2v16M3 6l14 8M3 14l14-8"/>',
  rain: '<path d="M5 11a4 4 0 1 1 1-7.9A5 5 0 0 1 15.5 6 3 3 0 0 1 15 12H5zM7 14l-1 3M11 14l-1 3M15 14l-1 3"/>',
  cold: '<path d="M10 3v9M8 5h4M7.5 14.5a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0z"/>',
  line: '<path d="M3 15l4-5 3 3 7-8"/>',
  model: '<path d="M3 17V9M8 17V4M13 17v-6M17 17V7"/>',
};
const icon = (k) => `<svg viewBox="0 0 20 20" aria-hidden="true">${ICONS[k]}</svg>`;

function weatherInfo(w) {
  if (w && w.pending) return { icon: "sun", text: "loading…",
    tip: "Historical weather for this stadium is still downloading in the background (the weather API is rate-limited). It appears on the next run." };
  if (!w || w.kind === "unknown") return { icon: "sun", text: "n/a", tip: "No weather data for this venue." };
  if (w.kind === "dome") return { icon: "dome", text: "Indoors", tip: "Dome or closed roof: no weather effect." };
  const typical = w.kind === "climate";
  const observed = w.kind === "observed";
  let k = "sun";
  if (w.p_snow >= 0.3) k = "snow";
  else if (w.p_precip >= 0.3) k = "rain";
  else if (w.wind_mph >= 15) k = "wind";
  else if (w.temp_f < 32) k = "cold";
  const text = `${typical ? "~" : ""}${Math.round(w.temp_f)}° · ${Math.round(w.wind_mph)} mph`;
  const tipText = [
    typical ? "<b>Typical weather</b> for this stadium and date over the 5 seasons before (too far out for a forecast)."
      : observed ? "<b>Observed weather</b> for the 3 hours from kickoff (ERA5 archive), standing in for the forecast available at the time."
        : "<b>Forecast</b> for the 3 hours from kickoff (Open-Meteo).",
    `Temperature ${w.temp_f}°F · wind ${w.wind_mph} mph`,
    `Hours with heavy rain or snow: ${Math.round(w.p_precip * 100)}% · any snow: ${Math.round(w.p_snow * 100)}%`,
  ].join("<br>");
  return { icon: k, text, tip: tipText };
}

function fmtWhen(g) {
  const d = new Date(g.date);
  if (!g.time_valid) {
    const day = new Date(d.getTime() - 5 * 3600e3);   // ESPN shows unscheduled games at midnight ET
    return day.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" }) + " · TBD";
  }
  return d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }) + " · " +
    d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function renderGames() {
  const games = state.result.games;
  const weeks = [...new Set(games.map((g) => g.week))].sort((a, b) => a - b);
  if (!weeks.includes(state.week)) state.week = weeks[0];

  $("weekTabs").innerHTML = weeks.map((w) => {
    const n = games.filter((g) => g.week === w && state.forced[g.id]).length;
    return `<button role="tab" data-week="${w}" aria-selected="${w === state.week}">Wk ${w}` +
      `${n ? `<span class="count" aria-label="${n} locked">${n}</span>` : ""}</button>`;
  }).join("");

  const list = games.filter((g) => g.week === state.week);
  $("games").innerHTML = list.length ? list.map(matchHtml).join("") : `<p class="week-empty">No games left this week.</p>`;
  $("clearPicks").disabled = Object.keys(state.forced).length === 0;
}

function matchHtml(g) {
  const forced = state.forced[g.id];
  const pH = forced === "home" ? 1 : forced === "away" ? 0 : g.p_home;
  const pA = 1 - pH;
  const wx = weatherInfo(g.weather);
  const wxTip = tip(`<div class="tt-title">${esc(g.venue)}${g.neutral ? " (neutral site)" : ""}</div>${wx.tip}` +
    (g.weather_pen_home || g.weather_pen_away
      ? `<br><span class="tt-muted">Weather cost in the model: ${g.away} −${g.weather_pen_away} pts, ${g.home} −${g.weather_pen_home} pts</span>` : ""));
  const srcLabel = g.source === "spread" ? `Line ${esc(g.spread_text || "")}` : g.source === "model" ? "Model" : "Elo";
  const srcTip = tip(`<div class="tt-title">${g.source === "spread" ? "Betting line" : g.source === "model" ? "Offense/defense + weather model" : "Elo ratings"}</div>` +
    (g.source === "spread" ? `DraftKings via ESPN${g.over_under ? ` · over/under ${g.over_under}` : ""}<br>` : "") +
    `Model projection: ${g.away} ${g.proj_away.toFixed(1)} – ${g.home} ${g.proj_home.toFixed(1)}<br>` +
    `<span class="tt-muted">Win chance before any picks: ${g.away} ${fmtPct(1 - g.p_home)}, ${g.home} ${fmtPct(g.p_home)}</span>`);

  let cA = teamColor(g.away), cH = teamColor(g.home);
  if (colorDistance(cA, cH) < 90) {
    // too similar: try the home team's alternate color, but only if it shows on this surface
    const alt = state.teams[g.home]?.alt_color;
    if (alt && visibleOnSurface(alt) && colorDistance(cA, alt) >= 90) cH = alt;
  }

  const side = (abbr, v, p) => {
    const pressed = forced === v;
    const lost = forced && !pressed;
    const pct = forced ? (pressed ? "Win ✓" : "Loss") : `${Math.round(p * 100)}%`;
    return `<button class="side ${v}${lost ? " lost" : ""}" data-id="${g.id}" data-v="${v}" aria-pressed="${pressed}"
      aria-label="${esc(state.teams[abbr]?.name || abbr)} ${pressed ? "locked to win" : `wins, ${Math.round(p * 100)}% chance`}">
      ${logo(abbr)}<span class="ab">${abbr}</span><span class="pc">${pct}</span></button>`;
  };

  return `<div class="match${forced ? " locked" : ""}">
    <div class="mline">
      <span class="when">${fmtWhen(g)}</span>
      <span class="dot">·</span>
      <span class="src" data-tt="${srcTip}">${icon(g.source === "spread" ? "line" : "model")}${srcLabel}</span>
      <span class="wx" data-tt="${wxTip}">${icon(wx.icon)}${esc(wx.text)}</span>
    </div>
    <div class="sides">${side(g.away, "away", 1 - g.p_home)}${side(g.home, "home", g.p_home)}</div>
    ${finalLine(g)}
    <div class="split" aria-hidden="true">
      ${pA > 0 ? `<i style="flex:${pA};background:${cA}"></i>` : ""}${pH > 0 ? `<i style="flex:${pH};background:${cH}"></i>` : ""}
    </div>
  </div>`;
}

function finalLine(g) {
  const r = state.hindsight && state.result.hindsight?.results?.[g.id];
  if (!r) return "";
  const homeWon = r.home_score > r.away_score, tie = r.home_score === r.away_score;
  const fav = g.p_home >= 0.5 ? "home" : "away";
  const upset = !tie && ((homeWon ? "home" : "away") !== fav);
  return `<div class="final">Final: <b class="${!homeWon && !tie ? "w" : ""}">${g.away} ${r.away_score}</b> –
    <b class="${homeWon ? "w" : ""}">${g.home} ${r.home_score}</b>${upset ? '<span class="upset">upset</span>' : ""}</div>`;
}

// ---------------------------------------------------------------- replay
function fmtDay(iso) {
  return new Date(iso).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

function renderReplayBar() {
  const m = state.result.meta;
  const bar = $("replayBar");
  bar.hidden = m.mode !== "replay";
  if (bar.hidden) return;
  $("replayText").innerHTML = `<b>Replay:</b> ${m.season} season as of the start of <b>Week ${m.as_of_week}</b>` +
    `${m.as_of ? ` (${fmtDay(m.as_of)})` : ""}. Later results are hidden; only what was known then is used.`;
  $("hindsight").checked = state.hindsight;
  $("backLive").hidden = !liveAvailable();
}

function renderScorecard() {
  const card = $("scorecard");
  const h = state.result.hindsight;
  card.hidden = !(state.hindsight && h);
  if (card.hidden) return;
  if (!h.scorecard) {
    card.innerHTML = `<div class="sc-head"><h2>How the odds did</h2></div>
      <p class="muted">This season isn't finished, so there are no final seeds to score against yet. Game cards show real results so far.</p>`;
    return;
  }
  const sc = h.scorecard;
  const block = (label, x) => {
    const skill = 1 - x.brier / x.brier_base;
    return `<div class="sc-metric">
      <div class="sc-label">${label}</div>
      <div class="sc-big">${x.brier.toFixed(3)}<small>Brier</small></div>
      <div class="sc-rows">
        <span>vs coin flip ${x.brier_coin.toFixed(3)}</span>
        <span>vs base rate ${x.brier_base.toFixed(3)}</span>
        <span>log loss ${x.log_loss.toFixed(3)} <span class="muted">(base ${x.log_loss_base.toFixed(3)})</span></span>
      </div>
      <div class="sc-skill ${skill >= 0 ? "up" : "down"}">${skill >= 0 ? "▲" : "▼"} ${Math.abs(skill * 100).toFixed(0)}% ${skill >= 0 ? "better" : "worse"} than base rate</div>
    </div>`;
  };
  const surprise = (s, label) => s ? `<div class="sc-surprise">${logo(s.abbr)}<span><b>${esc(state.teams[s.abbr]?.short || s.abbr)}</b>
    ${label} at ${fmtPct(s.p)}</span></div>` : "";
  card.innerHTML = `<div class="sc-head"><h2>How the odds did</h2>
      <span class="muted">Scored against the real final seeds, all 32 teams. Lower is better.</span></div>
    <div class="sc-grid">
      ${block("Make playoffs", sc.playoff)}${block("Win division", sc.division_win)}${block("#1 seed", sc.bye)}
      <div class="sc-metric">
        <div class="sc-label">Biggest surprises</div>
        ${surprise(sc.surprise_in, "made it")}${surprise(sc.surprise_out, "missed")}
      </div>
    </div>`;
}

function liveAvailable() {
  return !!(state.seasons && state.seasons.live_week);
}

function maxWeek(season) {
  const si = state.seasons;
  if (si && season === si.current && si.live_week) return si.live_week - 1;    // later weeks = live
  return 18;
}

function syncControls() {
  const si = state.seasons;
  if (!si) return;
  $("season").value = state.season;
  const max = maxWeek(state.season);
  $("weekSel").innerHTML = (state.asOf === null ? `<option value="">Live · Week ${si.live_week}</option>` : "") +
    Array.from({ length: max }, (_, i) => `<option value="${i + 1}">Week ${i + 1}</option>`).join("");
  $("weekSel").value = state.asOf === null ? "" : String(state.asOf);
  const live = state.asOf === null;
  $("weekPrev").disabled = live ? max < 1 : state.asOf <= 1;
  $("weekNext").disabled = live || (state.asOf >= max && !(liveAvailable() && state.season === si.current));
  $("liveBtn").disabled = !liveAvailable();
  $("liveBtn").classList.toggle("on", live);
  const url = new URL(location.href);
  if (live) { url.searchParams.delete("season"); url.searchParams.delete("week"); }
  else { url.searchParams.set("season", state.season); url.searchParams.set("week", state.asOf); }
  history.replaceState(null, "", url);
}

function setScenario(season, asOf) {
  const si = state.seasons;
  if (si && season === si.current && asOf !== null && si.live_week && asOf >= si.live_week) asOf = null;
  if (asOf === null && !(si && season === si.current && si.live_week)) asOf = maxWeek(season);
  state.season = season;
  state.asOf = asOf;
  state.forced = {};
  state.week = null;
  state.prev = null;
  syncControls();
  run(parseInt($("sims").value, 10));
}

async function init() {
  try {
    const res = await fetch("/api/seasons");
    state.seasons = await res.json();
  } catch {
    state.seasons = null;
  }
  const si = state.seasons;
  if (si) {
    $("season").innerHTML = [...si.seasons].reverse().map((y) => `<option value="${y}">${y} season</option>`).join("");
    const q = new URLSearchParams(location.search);
    const season = si.seasons.includes(+q.get("season")) ? +q.get("season") : si.current;
    let week = q.get("week") ? parseInt(q.get("week"), 10) : null;
    if (week !== null && !(week >= 1 && week <= 18)) week = null;
    if (q.get("hindsight") === "1") state.hindsight = true;
    state.season = season;
    state.asOf = week;
    if (season !== si.current && week === null) state.asOf = 18;
    if (season === si.current && week === null && !si.live_week) state.asOf = 18;
    if (season === si.current && week !== null && si.live_week && week >= si.live_week) state.asOf = null;
    syncControls();
  }
  await run(parseInt($("sims").value, 10));
  openFromHash();
}

// ---------------------------------------------------------------- About dialog
async function openAbout() {
  const dlg = $("about");
  if (!state.config) {
    try {
      const res = await fetch("/api/config");
      state.config = await res.json();
    } catch { state.config = {}; }
    fillConfig();
  }
  fillAboutLive();
  dlg.showModal();
  dlg.querySelector('[role="tab"][aria-selected="true"]').focus();
}

/** Replace every <span data-cfg="module.NAME"> with the server's live constant. */
function fillConfig() {
  document.querySelectorAll("[data-cfg]").forEach((el) => {
    const [mod, name] = el.dataset.cfg.split(".");
    const v = state.config?.[mod]?.[name];
    if (v === undefined) return;
    el.textContent = typeof v === "number" && !Number.isInteger(v) ? +v.toFixed(4) : v;
  });
}

/** Numbers about the current run, shown in the Overview tab. */
function fillAboutLive() {
  if (!state.result) return;
  const m = state.result.meta, games = state.result.games;
  const by = (s) => games.filter((g) => g.source === s).length;
  const n = m.sims;
  const halfWidth = 1.96 * Math.sqrt(0.25 / n) * 100;
  const set = (id, v) => { const el = $(id); if (el) el.textContent = v; };
  set("live-sims", n.toLocaleString());
  set("live-secs", m.seconds);
  set("live-per", (m.seconds / n * 1000).toFixed(2));
  set("live-games", games.length);
  set("live-spread", by("spread"));
  set("live-model", by("model"));
  set("live-elo", by("elo"));
  set("live-ci", halfWidth.toFixed(2));
  set("live-mu", m.league_avg_points);
  set("live-loaded", new Date(m.data_loaded).toLocaleString());
  set("live-picks", Object.keys(state.forced).length);
}

function selectAboutTab(btn) {
  const tabs = [...$("aboutTabs").querySelectorAll('[role="tab"]')];
  tabs.forEach((t) => {
    const on = t === btn;
    t.setAttribute("aria-selected", on);
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = !on;
  });
  $("aboutBody").scrollTop = 0;
}

// ---------------------------------------------------------------- tooltip
const tooltip = $("tooltip");
function showTip(el) {
  const html = el.dataset.tt ? tips.get(el.dataset.tt) : el.dataset.tip ? esc(el.dataset.tip) : null;
  if (!html) { tooltip.hidden = true; return; }
  tooltip.innerHTML = html;
  tooltip.hidden = false;
}
function placeTip(x, y) {
  const pad = 14, w = tooltip.offsetWidth, h = tooltip.offsetHeight;
  let left = x + pad, top = y + pad;
  if (left + w > window.innerWidth - 8) left = x - w - pad;
  if (top + h > window.innerHeight - 8) top = y - h - pad;
  tooltip.style.left = Math.max(8, left) + "px";
  tooltip.style.top = Math.max(8, top) + "px";
}
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-tt],[data-tip]");
  if (el) showTip(el); else tooltip.hidden = true;
});
document.addEventListener("mousemove", (e) => { if (!tooltip.hidden) placeTip(e.clientX, e.clientY); });
document.addEventListener("focusin", (e) => {
  const el = e.target.closest("[data-tt],[data-tip]");
  if (!el) { tooltip.hidden = true; return; }
  showTip(el);
  const r = el.getBoundingClientRect();
  placeTip(r.left, r.bottom);
});
document.addEventListener("focusout", () => { tooltip.hidden = true; });

// ---------------------------------------------------------------- events
$("games").addEventListener("click", (e) => {
  const b = e.target.closest(".side");
  if (!b) return;
  const { id, v } = b.dataset;
  if (state.forced[id] === v) delete state.forced[id];
  else state.forced[id] = v;
  renderGames();
  scheduleQuickRun();
});
$("weekTabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-week]");
  if (!b) return;
  state.week = parseInt(b.dataset.week, 10);
  renderGames();
});
$("clearPicks").addEventListener("click", () => { state.forced = {}; renderGames(); scheduleQuickRun(); });
$("rerun").addEventListener("click", () => run(parseInt($("sims").value, 10)));
for (const id of ["useWeather", "useSpreads", "hfa", "noise"]) $(id).addEventListener("change", scheduleQuickRun);
$("hfa").addEventListener("input", () => { $("hfaOut").textContent = parseFloat($("hfa").value).toFixed(1); });
$("noise").addEventListener("input", () => { $("noiseOut").textContent = parseFloat($("noise").value).toFixed(1); });
$("refresh").addEventListener("click", async () => {
  setStatus("Fetching fresh scores, lines and forecasts…", true);
  $("refresh").disabled = true;
  try {
    const res = await fetch("/api/refresh", { method: "POST" });
    if (!res.ok) throw new Error(`server error ${res.status}`);
    await run(parseInt($("sims").value, 10));
  } catch (err) {
    setStatus(`Refresh failed: ${err.message}`);
  } finally {
    $("refresh").disabled = false;
  }
});

$("season").addEventListener("change", () => {
  const y = parseInt($("season").value, 10);
  const si = state.seasons;
  setScenario(y, y === si.current && si.live_week ? null : (state.asOf ?? maxWeek(y)));
});
$("weekSel").addEventListener("change", () => {
  const v = $("weekSel").value;
  setScenario(state.season, v === "" ? null : parseInt(v, 10));
});
$("weekPrev").addEventListener("click", () => {
  setScenario(state.season, state.asOf === null ? maxWeek(state.season) : state.asOf - 1);
});
$("weekNext").addEventListener("click", () => {
  if (state.asOf === null) return;
  setScenario(state.season, state.asOf + 1);
});
$("liveBtn").addEventListener("click", () => { if (liveAvailable()) setScenario(state.seasons.current, null); });
$("backLive").addEventListener("click", () => { if (liveAvailable()) setScenario(state.seasons.current, null); });
$("hindsight").addEventListener("change", () => {
  state.hindsight = $("hindsight").checked;
  render();
});

$("aboutBtn").addEventListener("click", openAbout);
$("aboutClose").addEventListener("click", () => $("about").close());
$("about").addEventListener("click", (e) => { if (e.target === $("about")) $("about").close(); });  // backdrop
$("aboutTabs").addEventListener("click", (e) => {
  const b = e.target.closest('[role="tab"]');
  if (b) selectAboutTab(b);
});
$("aboutTabs").addEventListener("keydown", (e) => {
  if (!["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  const tabs = [...$("aboutTabs").querySelectorAll('[role="tab"]')];
  let i = tabs.indexOf(document.activeElement);
  if (e.key === "Home") i = 0;
  else if (e.key === "End") i = tabs.length - 1;
  else i = (i + (e.key === "ArrowDown" || e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
  tabs[i].focus();
  selectAboutTab(tabs[i]);
  e.preventDefault();
});

darkMQ.addEventListener("change", () => { if (state.result) render(); });

/** Deep link: #about or #about/<tab> (overview, data, models, sim, noise, weather, hfa, tb, limits). */
async function openFromHash() {
  const m = location.hash.match(/^#about(?:\/(\w+))?/);
  if (!m) return;
  await openAbout();
  const tab = m[1] && $("tab-" + m[1]);
  if (tab) { selectAboutTab(tab); tab.focus(); }
}
window.addEventListener("hashchange", openFromHash);
$("about").addEventListener("close", () => { if (location.hash.startsWith("#about")) history.replaceState(null, "", location.pathname); });

init();
