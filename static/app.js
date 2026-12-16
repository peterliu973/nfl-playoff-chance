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
  sort: { AFC: { key: "playoff", dir: -1 }, NFC: { key: "playoff", dir: -1 }, DIV: { key: "playoff", dir: -1 } },
  team: null,              // page filter: null = whole league, else a team abbreviation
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
  { key: "proj", label: "Proj. W-L-T", val: (t) => t.proj_wlt[0] - t.proj_wlt[1] / 1000,
    tip: "Projected final record: average wins, losses and ties across all simulated seasons. Ties are shown only when they average at least 0.05 (simulated games tie about 0.3% of the time)." },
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

/** Projected final record, e.g. "13.8-3.2" or "9.4-6.6-1" when the team has a tie. */
function fmtProj(t) {
  const [w, l, tie] = t.proj_wlt;
  return `${w.toFixed(1)}-${l.toFixed(1)}${tie >= 0.05 ? "-" + +tie.toFixed(1) : ""}`;
}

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

// ---------------------------------------------------------------- loading animation
/** A football kicked end over end through the uprights (pure CSS animation). */
const PITCH_HTML = `<div class="pitch">
  <div class="turf"></div>
  <svg class="post" viewBox="0 0 34 92"><path d="M17 92V52M3 52H31M3 52V2M31 52V2"/></svg>
  <div class="shadow-x"><div class="shadow"></div></div>
  <div class="fly"><div class="arc"><svg class="ball" viewBox="0 0 40 26">
    <path d="M2 13C8 1.5 32 1.5 38 13C32 24.5 8 24.5 2 13Z" fill="#8a4b24" stroke="#5c3116" stroke-width="1.5"/>
    <path d="M8 7.5C6.6 11 6.6 15 8 18.5M32 7.5C33.4 11 33.4 15 32 18.5" stroke="#fff" stroke-width="1.5" fill="none"/>
    <path d="M13 13H27M15 10.5V15.5M18 10.5V15.5M21 10.5V15.5M24 10.5V15.5" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>
  </svg></div></div>
</div>`;
const loader = { show: null, tick: null, t0: 0 };

function showLoader(sims) {
  clearTimeout(loader.show);
  clearInterval(loader.tick);
  loader.t0 = performance.now();
  $("loaderAnim").innerHTML ||= PITCH_HTML;
  setLoaderText(sims);
  $("loaderTime").textContent = "";
  // a first load shows at once; a quick re-run only if it takes long enough to notice
  loader.show = setTimeout(() => { $("loader").hidden = false; }, state.result ? 250 : 0);
  loader.tick = setInterval(() => {
    const secs = Math.round((performance.now() - loader.t0) / 1000);
    if (secs >= 3) setLoaderText(sims, true);
    $("loaderTime").textContent = secs >= 2 ? `${secs} s` : "";
  }, 500);
}

function setLoaderText(sims, slow = false) {
  const season = state.season ?? "";
  if (slow) {
    $("loaderTitle").textContent = `Loading the ${season} season`;
    $("loaderSub").textContent = "Fetching scores, betting lines and stadium weather from ESPN and Open-Meteo. " +
      "The first load can take up to a minute; after that it is cached.";
  } else {
    $("loaderTitle").textContent = `Simulating ${sims.toLocaleString()} seasons`;
    $("loaderSub").textContent = "Playing out every remaining game and applying the NFL tiebreakers.";
  }
}

function hideLoader() {
  clearTimeout(loader.show);
  clearInterval(loader.tick);
  $("loader").hidden = true;
  $("tables").classList.remove("first-load");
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
  showLoader(sims);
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
      hideLoader();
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
  fillTeamFilter();
  const focus = state.team && state.teams[state.team];
  $("teamCard").hidden = !focus;
  $("divCard").hidden = !focus;
  for (const conf of ["AFC", "NFC"]) {
    $("confCard-" + conf).hidden = !!focus && focus.conf !== conf;
    if (!focus || focus.conf === conf) renderTable(conf, state.result.teams.filter((t) => t.conf === conf));
  }
  if (focus) {
    renderTeamCard(focus);
    $("divTitle").textContent = focus.division;
    renderTable("DIV", state.result.teams.filter((t) => t.division === focus.division));
  }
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
  return `<tr class="${t.playoff < 0.001 ? "faded" : ""}${t.abbr === state.team ? " sel" : ""}">
    <td class="l teamcell" style="--team:${teamColor(t.abbr)}">
      <button type="button" class="team-btn" data-team="${t.abbr}" data-tt="${teamTip}"
        aria-label="${esc(t.name)}: focus the page on this team">${logo(t.abbr)}
        <span class="tname"><b>${esc(t.short)}</b><small>${t.abbr} · ${esc(t.division.split(" ")[1])}</small></span>
      </button>
    </td>
    <td>${rec}</td>
    <td class="proj">${fmtProj(t)}</td>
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
    typical && w.forecast_failed
      ? "<b>Typical weather</b> for this stadium and date. The forecast service is not answering right now; the server retries every few minutes and switches to the forecast when it gets one."
    : typical ? "<b>Typical weather</b> for this stadium and date over the 5 seasons before (too far out for a forecast)."
      : observed ? "<b>Observed weather</b> for the 3 hours from kickoff (ERA5 archive), standing in for the forecast available at the time."
        : `<b>Forecast</b> for the 3 hours from kickoff (${w.source === "NWS" ? "US National Weather Service" : "Open-Meteo"}).`,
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

/** Team filter: options once the team list is known. */
function fillTeamFilter() {
  const sel = $("teamFilter");
  if (state.team && !state.teams[state.team]) { state.team = null; syncControls(); }
  if (sel.options.length <= 1) {
    const teams = Object.values(state.teams);
    const group = (conf) => `<optgroup label="${conf}">` + teams.filter((t) => t.conf === conf)
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((t) => `<option value="${t.abbr}">${esc(t.name)}</option>`).join("") + `</optgroup>`;
    sel.innerHTML = `<option value="">Whole league</option>` + group("AFC") + group("NFC");
  }
  sel.value = state.team || "";
}

function setTeamFilter(abbr) {
  state.team = abbr && state.teams[abbr] ? abbr : null;
  syncControls();
  if (state.result) render();
}

/** Summary card for the selected team: chances, where it finishes, ratings. */
function renderTeamCard(t) {
  const sign = (v) => (v > 0 ? "+" : "") + v.toFixed(1);
  const rec = `${t.w}-${t.l}${t.t ? "-" + t.t : ""}`;
  const games = state.result.games.filter((g) => g.home === t.abbr || g.away === t.abbr);
  const locked = games.filter((g) => state.forced[g.id]).length;
  const delta = (() => {
    if (!state.prev || !(t.abbr in state.prev)) return "";
    const d = (t.playoff - state.prev[t.abbr]) * 100;
    return Math.abs(d) >= 0.5 ? `<span class="delta ${d > 0 ? "up" : "down"}">${d > 0 ? "▲" : "▼"} ${Math.abs(d).toFixed(1)}</span>` : "";
  })();
  const h = state.result.hindsight;
  let actual = "";
  if (state.hindsight && h && h.seeds) {
    const i = (h.seeds[t.conf] || []).indexOf(t.abbr);
    actual = i >= 0 ? `<span class="actual in">Actual: ✓ #${i + 1} seed</span>` : `<span class="actual out">Actual: ✗ missed</span>`;
  }
  const finish = [...t.seeds.map((p, i) => [`#${i + 1}`, p, i === 0 ? "bye" : i < 4 ? "division" : "wild card"]),
    ["Out", Math.max(0, 1 - t.playoff), "misses playoffs"]];
  const max = Math.max(0.01, ...finish.map((f) => f[1]));
  const bars = finish.map(([k, p, what], i) => `<div class="sd-row${i === 7 ? " out" : ""}">
      <span class="sd-k">${k}</span><span class="sd-what">${what}</span>
      <span class="sd-bar"><i style="width:${(p / max * 100).toFixed(1)}%"></i></span><span class="sd-v">${fmtPct(p)}</span></div>`).join("");
  $("teamCard").style.setProperty("--team", teamColor(t.abbr));
  $("teamCard").innerHTML = `
    <div class="tc-head">
      ${logo(t.abbr, "logo lg")}
      <div class="tc-title"><h2>${esc(t.name)}</h2>
        <p class="sub">${rec} · ${esc(t.division)} · ${games.length ? `${games.length} game${games.length > 1 ? "s" : ""} left` : "season finished"}${locked ? ` · ${locked} locked` : ""} ${actual}</p></div>
      <div class="tc-actions">
        <button type="button" class="btn ghost small" id="tcWeekly">Odds by week</button>
        <button type="button" class="btn ghost small" id="tcClear" aria-label="Show the whole league">✕ Whole league</button>
      </div>
    </div>
    <div class="stats tc-stats">
      <div><b>${fmtPct(t.playoff)}${delta}</b><span>Make the playoffs</span></div>
      <div><b>${fmtPct(t.division_win)}</b><span>Win the ${esc(t.division)}</span></div>
      <div><b>${fmtPct(t.bye)}</b><span>#1 seed (first-round bye)</span></div>
      <div><b>${fmtProj(t)}</b><span>Projected record</span></div>
    </div>
    <div class="tc-grid">
      <div><h3>Where they finish</h3><div class="sd">${bars}</div></div>
      <div><h3>Ratings</h3><table class="tc-kv">
        <tr><td>Elo</td><td>${t.elo}</td></tr>
        <tr><td>Offense (pts vs avg)</td><td>${sign(t.off)}</td></tr>
        <tr><td>Defense (pts vs avg)</td><td>${sign(t.def)}</td></tr>
        <tr><td>Points for / against</td><td>${t.pf} / ${t.pa}</td></tr>
        ${t.pass_rate ? `<tr><td>Pass rate</td><td>${Math.round(t.pass_rate * 100)}%</td></tr>` : ""}
      </table></div>
    </div>`;
  $("tcWeekly").addEventListener("click", () => openWeekly(t.abbr));
  $("tcClear").addEventListener("click", () => setTeamFilter(null));
}

function renderGames() {
  const games = state.result.games;
  const focus = state.team && state.teams[state.team];
  $("weekTabs").hidden = !!focus;
  if (focus) {
    const list = games.filter((g) => g.home === focus.abbr || g.away === focus.abbr);
    const ids = new Set(list.map((g) => g.id));
    const other = Object.keys(state.forced).filter((id) => !ids.has(id)).length;
    $("gamesSub").textContent = `The ${focus.short}' remaining games. Click a team to lock in a win.`;
    $("games").innerHTML = (list.length
      ? list.map((g) => `<p class="wk-label">Week ${g.week}</p>` + matchHtml(g)).join("")
      : `<p class="week-empty">No games left for the ${esc(focus.short)}.</p>`) +
      (other ? `<p class="week-empty">${other} pick${other > 1 ? "s" : ""} on other teams' games still apply.</p>` : "");
    $("clearPicks").disabled = Object.keys(state.forced).length === 0;
    return;
  }
  $("gamesSub").textContent = "Click a team to lock in a win. Odds update automatically.";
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
  if (state.team) url.searchParams.set("team", state.team); else url.searchParams.delete("team");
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
    if (/^[A-Za-z]{2,3}$/.test(q.get("team") || "")) state.team = q.get("team").toUpperCase();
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
    fillBuild();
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
    el.textContent = Array.isArray(v) ? v.join(", ") : typeof v === "number" && !Number.isInteger(v) ? +v.toFixed(4) : v;
  });
}

/** The "AI build" tab, from build_info.json (written by tools/build_stats.py). */
function fillBuild() {
  const b = state.config?.build;
  if (!b) return;
  const set = (id, v) => { const el = $(id); if (el && v != null) el.textContent = v; };
  const big = (n) => n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? Math.round(n / 1e3) + "k" : String(n);
  set("b-version", b.version);
  set("b-tool", b.tool);
  set("b-model", b.model);
  set("b-effort", b.effort);
  const loc = b.loc;
  if (loc) {
    $("b-loc").innerHTML = loc.groups.map((g) =>
      `<tr><td>${esc(g.group)}</td><td>${g.files}</td><td>${g.lines.toLocaleString()}</td><td>${g.nonblank.toLocaleString()}</td></tr>`).join("") +
      `<tr><td><b>Total</b></td><td><b>${loc.files}</b></td><td><b>${loc.lines.toLocaleString()}</b></td><td><b>${loc.nonblank.toLocaleString()}</b></td></tr>`;
    set("b-docs", loc.docs_lines);
  }
  const u = b.usage;
  if (!u) return;
  const t = u.tokens;
  const newIn = t.input_tokens + t.cache_creation_input_tokens;
  $("b-stats").innerHTML = [
    [big(t.output_tokens), "output tokens (code, text, tool calls)"],
    [big(t.input_total), "input tokens processed"],
    [Math.round(t.cache_read_input_tokens / t.input_total * 100) + "%", "of input served from prompt cache"],
    [big(newIn), "new input (uncached + cache writes)"],
    [u.api_calls.toLocaleString(), "model calls"],
    [loc ? loc.lines.toLocaleString() : "–", "lines of code"],
  ].map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");
  const models = Object.entries(u.models);
  const helper = models.filter(([m]) => !b.model.includes(m));
  set("b-helper", helper.length
    ? helper.map(([m, n]) => `${m} (${n} call${n > 1 ? "s" : ""}, inside the helper agent)`).join(", ") : "none");
  const agents = Object.entries(u.subagents || {});
  set("b-agents", agents.length
    ? agents.map(([a, tasks]) => `${a} × ${tasks.length}: ${tasks.join("; ")}`).join(" · ") : "none");
  const start = u.session_start ? new Date(u.session_start) : null;
  set("b-session", start
    ? `${start.toLocaleDateString([], { dateStyle: "medium" })} · about ${u.minutes} minutes from first prompt to this measurement · ` +
      `${u.compactions} automatic context compaction${u.compactions === 1 ? "" : "s"}` : null);
  set("b-measured", new Date(b.measured_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }));
  set("b-tools", Object.entries(u.tool_calls).map(([k, n]) => `${k} ${n}`).join(" · ") +
    ` (Bash/PowerShell ran tests, the server, API probes and headless-browser screenshots used to check each change)`);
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

// ---------------------------------------------------------------- team odds week by week
const SERIES = [
  { key: "playoff", label: "Playoffs", color: "var(--s1)" },
  { key: "division_win", label: "Division", color: "var(--s2)" },
  { key: "bye", label: "#1 seed", color: "var(--s3)" },
];
const traj = { abbr: null, key: null, data: null, timer: null, idx: null, pts: [], geo: null, metric: "playoff" };

function trajQuery() {
  const b = body(0);
  return new URLSearchParams({
    season: state.season ?? "", use_weather_model: b.use_weather_model ? 1 : 0,
    use_spreads: b.use_spreads ? 1 : 0, hfa_pts: b.hfa_pts, noise_sd: b.noise_sd,
  }).toString();
}

/** Open the odds-by-week dialog for one team (abbr) or the whole league (null). */
function openWeekly(abbr) {
  if (abbr && !state.teams[abbr]) return;
  tooltip.hidden = true;
  traj.abbr = abbr || null;
  traj.idx = null;
  hideTrajPoint();
  fillTrajFilter();
  setWeeklyHeader();
  const q = trajQuery();
  if (q !== traj.key) { traj.key = q; traj.data = null; }
  drawTraj();
  history.replaceState(null, "", location.pathname + location.search + (traj.abbr ? `#team/${traj.abbr}` : "#league"));
  if (!$("teamDlg").open) $("teamDlg").showModal();
  pollTraj();
}

function fillTrajFilter() {
  const teams = Object.values(state.teams);
  const group = (conf) => `<optgroup label="${conf}">` + teams.filter((t) => t.conf === conf)
    .sort((a, b) => a.name.localeCompare(b.name))
    .map((t) => `<option value="${t.abbr}">${esc(t.name)}</option>`).join("") + `</optgroup>`;
  $("trajFilter").innerHTML = `<option value="">Whole league (all 32 teams)</option>` + group("AFC") + group("NFC");
  $("trajFilter").value = traj.abbr || "";
}

function setWeeklyHeader() {
  const league = !traj.abbr;
  const metric = SERIES.find((s) => s.key === traj.metric);
  $("teamDlg").classList.toggle("league", league);
  $("teamLogo").innerHTML = league ? "" : logo(traj.abbr);
  $("teamTitle").textContent = league ? "Whole league" : state.teams[traj.abbr].name;
  $("teamSub").textContent = league
    ? `${state.season} season · chance of ${metric.label === "#1 seed" ? "the #1 seed" : metric.label === "Division" ? "winning the division" : "making the playoffs"} at the start of each week`
    : `${state.season} season · chances at the start of each week`;
  $("trajMetric").hidden = !league;
  $("trajTableToggle").hidden = league;
  $("trajMetric").querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", b.dataset.metric === traj.metric));
  $("trajLegend").innerHTML = league
    ? `<span class="heat-legend">0%<i class="heat-scale"></i>100%</span>`
    : SERIES.map((s) => `<span><i class="key" style="--c:${s.color}"></i>${s.label}</span>`).join("");
}

async function pollTraj() {
  clearTimeout(traj.timer);
  const key = traj.key;
  try {
    const res = await fetch("/api/trajectory?" + key);
    if (!res.ok) throw new Error(`server error ${res.status}`);
    const d = await res.json();
    if (key !== traj.key) return;
    traj.data = d;
  } catch (err) {
    $("trajStatus").classList.remove("busy");
    $("trajStatus").textContent = `Could not load the weekly history: ${err.message}`;
    return;
  }
  drawTraj();
  if (traj.data.status === "running" && $("teamDlg").open) traj.timer = setTimeout(pollTraj, 1200);
}

/** Weeks the chart may show: in a replay without hindsight, nothing after the replay week. */
function trajLimit() {
  return state.asOf !== null && !state.hindsight ? state.asOf : Infinity;
}

/** The weeks the dialog may show, each with every team's odds; plus Final when allowed. */
function trajColumns() {
  const d = traj.data;
  if (!d) return [];
  const limit = trajLimit();
  const cols = d.points.filter((p) => p.week <= limit)
    .map((p) => ({ week: p.week, live: p.live, label: String(p.week), teams: p.teams }));
  if (d.final && limit === Infinity) cols.push({ final: true, label: "Final", teams: d.final });
  return cols;
}

function trajPoints() {
  if (!traj.abbr) return [];
  return trajColumns().map((c) => ({ week: c.week, live: c.live, final: c.final, label: c.label, ...c.teams[traj.abbr] }));
}

function trajSlots(pts) {
  const d = traj.data, limit = trajLimit();
  if (limit !== Infinity) return Math.max(limit, 1);
  const si = state.seasons;
  const complete = !(si && state.season === si.current && si.live_week);
  return Math.max(pts.length, (d && d.total) ? d.total + (complete ? 1 : 0) : 18 + (complete ? 1 : 0));
}

function rec(p) { return `${p.w}-${p.l}${p.t ? "-" + p.t : ""}`; }
function viewedWeek() {
  return state.asOf !== null ? state.asOf : (state.seasons && state.seasons.live_week);
}

function drawTraj() {
  const d = traj.data, st = $("trajStatus");
  const pts = traj.pts = trajPoints();
  st.classList.toggle("busy", !d || d.status === "running");
  st.textContent = !d ? "Starting…"
    : d.status === "running" ? `Replaying the season: week ${d.points.length} of ${d.total ?? "…"} done. The chart fills in as weeks finish.`
    : d.status === "error" ? `Could not compute the weekly history: ${d.error}` : "";
  const sims = d ? d.sims : 2000;
  const hw = (1.96 * Math.sqrt(0.25 / sims) * 100).toFixed(1);
  const league = !traj.abbr;
  const cols = trajColumns();
  $("trajNote").innerHTML =
    `Each ${league ? "column" : "point"} is a separate run of ${sims.toLocaleString()} simulated seasons, using only what was known at the start of that week ` +
    `and the current model settings (picks are ignored), so expect about ±${hw} points of Monte Carlo error near 50%. ` +
    (cols.some((c) => c.final) ? `<b>Final</b> is what actually happened${league ? " (✓ = yes)" : " (100% or 0%)"}. ` : "") +
    (trajLimit() !== Infinity ? "Later weeks are hidden in this replay: turn on <b>Show actual results</b> to see the rest of the season. " : "") +
    (league ? "Click a team for its chart, or a cell to replay from that week." : "Click a week to replay from it.");
  $("trajChart").hidden = league;
  $("leagueWrap").hidden = !league;
  $("trajTableWrap").hidden = league || !$("trajTable").checked;
  if (league) { drawLeague(cols); return; }

  const W = 760, H = 300, m = { l: 44, r: 118, t: 22, b: 34 };
  const n = trajSlots(pts);
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const x = (i) => m.l + (n <= 1 ? iw / 2 : (i / (n - 1)) * iw);
  const y = (v) => m.t + (1 - v) * ih;
  traj.geo = { W, H, m, n, x };
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(state.teams[traj.abbr]?.name || "")} playoff, division and #1 seed chances by week">`;
  svg += `<g class="grid">${[0, 0.25, 0.5, 0.75, 1].map((v) => `<line x1="${m.l}" x2="${W - m.r + 8}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>`;
  svg += `<g class="axis">${[0, 0.25, 0.5, 0.75, 1].map((v) => `<text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end">${v * 100}%</text>`).join("")}`;
  const every = n > 20 ? 2 : 1;
  for (let i = 0; i < n; i++) {
    const label = pts[i] ? pts[i].label : String(i + 1);
    if (i % every && !(pts[i] && pts[i].final)) continue;
    svg += `<text x="${x(i)}" y="${H - m.b + 18}" text-anchor="middle">${label}</text>`;
  }
  svg += `<text x="${m.l - 8}" y="${H - m.b + 18}" text-anchor="end">Week</text></g>`;

  // reference: the week being viewed in the main table
  const vw = viewedWeek();
  const vi = pts.findIndex((p) => !p.final && p.week === vw);
  if (vi >= 0) {
    svg += `<g class="ref"><line x1="${x(vi)}" x2="${x(vi)}" y1="${m.t + 2}" y2="${m.t + ih}"/>` +
      `<text x="${x(vi)}" y="${m.t - 4}" text-anchor="middle">` +
      `${state.asOf === null ? "Now" : "Viewing"}</text></g>`;
  }

  if (pts.length) {
    const weekly = pts.filter((p) => !p.final);
    const fi = pts.findIndex((p) => p.final);
    svg += `<g class="series">`;
    for (const s of SERIES) {
      const dpath = weekly.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[s.key]).toFixed(1)}`).join("");
      svg += `<path d="${dpath}" style="stroke:${s.color}"/>`;
      if (fi > 0) svg += `<path class="final" d="M${x(fi - 1)},${y(pts[fi - 1][s.key])}L${x(fi)},${y(pts[fi][s.key])}" style="stroke:${s.color}"/>`;
      const last = pts.length - 1;
      svg += `<circle cx="${x(last)}" cy="${y(pts[last][s.key])}" r="4" style="fill:${s.color}"/>`;
    }
    svg += `</g>`;
    // direct labels at the line ends, nudged apart so they never overlap
    const last = pts.length - 1;
    const labels = SERIES.map((s) => ({ s, v: pts[last][s.key], yy: y(pts[last][s.key]) + 4 })).sort((a, b) => a.yy - b.yy);
    for (let i = 1; i < labels.length; i++) labels[i].yy = Math.max(labels[i].yy, labels[i - 1].yy + 15);
    const over = labels[labels.length - 1].yy - (m.t + ih + 4);
    if (over > 0) labels.forEach((l) => { l.yy -= over; });
    svg += `<g class="end">${labels.map((l) =>
      `<text x="${x(last) + 10}" y="${l.yy}">${l.s.label} <tspan>${fmtPct(l.v)}</tspan></text>`).join("")}</g>`;
    svg += `<g class="hover"></g>`;
    svg += `<g>${pts.map((p, i) => {
      const half = (n <= 1 ? iw : iw / (n - 1)) / 2;
      return `<rect class="hit" data-i="${i}" x="${x(i) - half}" y="${m.t}" width="${half * 2}" height="${ih}"/>`;
    }).join("")}</g>`;
  }
  svg += `</svg>`;
  const chart = $("trajChart");
  chart.innerHTML = !pts.length && (!d || d.status === "running") ? `<div class="traj-loading">${PITCH_HTML}</div>` : svg;
  chart.tabIndex = pts.length ? 0 : -1;
  if (traj.idx !== null && traj.idx < pts.length) showTrajPoint(traj.idx); else hideTrajPoint();
  if ($("trajTable").checked) drawTrajTable();
}

function showTrajPoint(i) {
  const pts = traj.pts, p = pts[i], g = traj.geo;
  if (!p || !g) return;
  traj.idx = i;
  const { m, H, x } = g, ih = H - m.t - m.b;
  const y = (v) => m.t + (1 - v) * ih;
  $("trajChart").querySelector(".hover").innerHTML =
    `<line class="cross" x1="${x(i)}" x2="${x(i)}" y1="${m.t}" y2="${m.t + ih}"/>` +
    SERIES.map((s) => `<circle cx="${x(i)}" cy="${y(p[s.key])}" r="4.5" style="fill:${s.color};stroke:var(--surface);stroke-width:2"/>`).join("");
  const title = p.final ? `Final · ${rec(p)}${p.seed ? ` · #${p.seed} seed` : " · missed"}`
    : `${p.live ? "Now · " : ""}Start of week ${p.week} · ${rec(p)}`;
  const hint = p.final ? "" : `<div class="hint">${p.live ? "Click to return to live" : "Click to replay from this week"}</div>`;
  const tipEl = $("trajTip");
  tipEl.innerHTML = `<div class="tt-title">${title}</div><table>${SERIES.map((s) =>
    `<tr><td><i class="key" style="--c:${s.color}"></i> ${s.label}</td><td>${fmtPct(p[s.key])}</td></tr>`).join("")}</table>${hint}`;
  tipEl.hidden = false;
  const svgEl = $("trajChart").querySelector("svg");
  const box = svgEl.getBoundingClientRect(), host = tipEl.offsetParent.getBoundingClientRect();
  const scale = box.width / g.W;
  let left = box.left - host.left + x(i) * scale + 14;
  if (left + tipEl.offsetWidth > host.width - 8) left = box.left - host.left + x(i) * scale - tipEl.offsetWidth - 14;
  tipEl.style.left = Math.max(8, left) + "px";
  tipEl.style.top = (box.top - host.top + tipEl.offsetParent.scrollTop + m.t * scale + 6) + "px";
}

function hideTrajPoint() {
  traj.idx = null;
  $("trajTip").hidden = true;
  const h = $("trajChart").querySelector(".hover");
  if (h) h.innerHTML = "";
}

function activateTrajPoint(i) {
  const p = traj.pts[i];
  if (!p || p.final) return;
  $("teamDlg").close();
  setScenario(state.season, p.live ? null : p.week);
}

const DIV_ORDER = ["East", "North", "South", "West"];

function heatText(p, final, metric, seed) {
  if (final) return metric === "playoff" && seed ? `✓${seed}` : p ? "✓" : "–";
  if (p <= 0) return "0";
  if (p >= 1) return "100";
  if (p < 0.005) return "<1";
  if (p > 0.995) return ">99";
  return String(Math.round(p * 100));
}

function drawLeague(cols) {
  const wrap = $("leagueWrap");
  const d = traj.data;
  if (!cols.length) {
    wrap.innerHTML = !d || d.status === "running" ? `<div class="traj-loading">${PITCH_HTML}</div>` : "";
    return;
  }
  const key = traj.metric;
  const vw = viewedWeek();
  const last = cols[cols.length - 1];
  const teams = Object.values(state.teams);
  let body = "";
  for (const conf of ["AFC", "NFC"]) {
    for (const dv of DIV_ORDER) {
      const rows = teams.filter((t) => t.conf === conf && t.division.endsWith(dv))
        .sort((a, b) => (last.teams[b.abbr]?.[key] ?? 0) - (last.teams[a.abbr]?.[key] ?? 0) || a.short.localeCompare(b.short));
      if (!rows.length) continue;
      body += `<tr class="div-row"><th scope="colgroup" colspan="${cols.length + 1}">${conf} ${dv}</th></tr>`;
      body += rows.map((t) => `<tr><th scope="row"><button type="button" class="lt-team" data-team="${t.abbr}"
          aria-label="${esc(t.name)}: show chart">${logo(t.abbr, "logo sm")}<span>${esc(t.short)}</span></button></th>` +
        cols.map((c, i) => {
          const v = c.teams[t.abbr] || {};
          const p = v[key] ?? 0;
          const cur = !c.final && c.week === vw ? " cur" : "";
          return `<td class="hc${p >= 0.6 ? " hi" : ""}${c.final ? " fin" : ""}${cur}" data-i="${i}" data-team="${t.abbr}" style="--p:${p.toFixed(4)}">` +
            `${heatText(p, c.final, key, v.seed)}</td>`;
        }).join("") + `</tr>`).join("");
    }
  }
  wrap.innerHTML = `<table class="league"><thead><tr><th scope="col" class="lt-head">Week</th>` +
    cols.map((c) => `<th scope="col" class="${!c.final && c.week === vw ? "cur" : ""}">${c.label}</th>`).join("") +
    `</tr></thead><tbody>${body}</tbody></table>`;
}

function showLeagueTip(cell) {
  const c = trajColumns()[+cell.dataset.i];
  const t = state.teams[cell.dataset.team];
  if (!c || !t) return;
  const v = c.teams[t.abbr];
  const title = c.final ? `${t.name} · Final · ${rec(v)}${v.seed ? ` · #${v.seed} seed` : " · missed"}`
    : `${t.name} · ${c.live ? "now" : `start of week ${c.week}`} · ${rec(v)}`;
  const tipEl = $("trajTip");
  tipEl.innerHTML = `<div class="tt-title">${esc(title)}</div><table>${SERIES.map((s) =>
    `<tr><td>${s.label}</td><td>${fmtPct(v[s.key])}</td></tr>`).join("")}</table>` +
    (c.final ? "" : `<div class="hint">${c.live ? "Click to return to live" : "Click to replay from this week"}</div>`);
  tipEl.hidden = false;
  const host = tipEl.offsetParent.getBoundingClientRect(), r = cell.getBoundingClientRect();
  let left = r.right - host.left + 8;
  if (left + tipEl.offsetWidth > host.width - 8) left = r.left - host.left - tipEl.offsetWidth - 8;
  tipEl.style.left = Math.max(8, left) + "px";
  tipEl.style.top = (r.top - host.top + tipEl.offsetParent.scrollTop - 4) + "px";
}

function drawTrajTable() {
  const vw = viewedWeek();
  $("trajTableWrap").innerHTML = `<table><thead><tr><th scope="col">Week</th><th scope="col">Record</th>` +
    SERIES.map((s) => `<th scope="col">${s.label}</th>`).join("") + `</tr></thead><tbody>` +
    traj.pts.map((p) => `<tr class="${!p.final && p.week === vw ? "cur" : ""}"><td>${p.final ? `Final${p.seed ? ` (#${p.seed} seed)` : ""}` : `Week ${p.week}${p.live ? " (now)" : ""}`}</td>` +
      `<td>${rec(p)}</td>${SERIES.map((s) => `<td>${fmtPct(p[s.key])}</td>`).join("")}</tr>`).join("") +
    `</tbody></table>`;
}

$("tables").addEventListener("click", (e) => {
  const b = e.target.closest(".team-btn");
  if (!b) return;
  setTeamFilter(b.dataset.team);
  window.scrollTo({ top: 0, behavior: "smooth" });
});
$("trajChart").addEventListener("mousemove", (e) => {
  const r = e.target.closest(".hit");
  if (r) showTrajPoint(+r.dataset.i);
});
$("trajChart").addEventListener("mouseleave", hideTrajPoint);
$("trajChart").addEventListener("click", (e) => {
  const r = e.target.closest(".hit");
  if (r) activateTrajPoint(+r.dataset.i);
});
$("trajChart").addEventListener("keydown", (e) => {
  const n = traj.pts.length;
  if (!n) return;
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault();
    const cur = traj.idx ?? (e.key === "ArrowRight" ? -1 : n);
    showTrajPoint(Math.min(n - 1, Math.max(0, cur + (e.key === "ArrowRight" ? 1 : -1))));
  } else if (e.key === "Enter" && traj.idx !== null) activateTrajPoint(traj.idx);
});
$("trajChart").addEventListener("blur", hideTrajPoint);
$("leagueWrap").addEventListener("mouseover", (e) => {
  const cell = e.target.closest("td.hc");
  if (cell) showLeagueTip(cell); else $("trajTip").hidden = true;
});
$("leagueWrap").addEventListener("mouseleave", () => { $("trajTip").hidden = true; });
$("leagueWrap").addEventListener("click", (e) => {
  const team = e.target.closest(".lt-team");
  if (team) { openWeekly(team.dataset.team); return; }
  const cell = e.target.closest("td.hc");
  if (!cell) return;
  const c = trajColumns()[+cell.dataset.i];
  if (!c || c.final) return;
  $("teamDlg").close();
  setScenario(state.season, c.live ? null : c.week);
});
$("trajFilter").addEventListener("change", () => openWeekly($("trajFilter").value || null));
$("trajMetric").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-metric]");
  if (!b) return;
  traj.metric = b.dataset.metric;
  setWeeklyHeader();
  drawTraj();
});
$("teamFilter").addEventListener("change", () => setTeamFilter($("teamFilter").value || null));
$("trajTable").addEventListener("change", () => {
  $("trajTableWrap").hidden = !$("trajTable").checked;
  if ($("trajTable").checked) drawTrajTable();
});
$("teamClose").addEventListener("click", () => $("teamDlg").close());
$("teamDlg").addEventListener("click", (e) => { if (e.target === $("teamDlg")) $("teamDlg").close(); });
$("teamDlg").addEventListener("close", () => {
  clearTimeout(traj.timer);
  hideTrajPoint();
  if (location.hash.startsWith("#team") || location.hash === "#league") history.replaceState(null, "", location.pathname + location.search);
});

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
  const team = location.hash.match(/^#team\/(\w+)/);
  if (team && state.teams[team[1].toUpperCase()]) { openWeekly(team[1].toUpperCase()); return; }
  if (location.hash === "#league") { openWeekly(null); return; }
  const m = location.hash.match(/^#about(?:\/(\w+))?/);
  if (!m) return;
  await openAbout();
  const tab = m[1] && $("tab-" + m[1]);
  if (tab) { selectAboutTab(tab); tab.focus(); }
}
window.addEventListener("hashchange", openFromHash);
$("about").addEventListener("close", () => { if (location.hash.startsWith("#about")) history.replaceState(null, "", location.pathname); });

init();
