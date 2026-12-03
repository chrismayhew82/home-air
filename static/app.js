"use strict";
const app = document.getElementById("app");
const MODES = [["Auto","auto"],["Cool","cool"],["Heat","heat"],["Fan","fan"],["Dry","dry"]];
const FANS = ["Auto","Quiet","Low","Medium","High"];
const DAYS = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
const SCALE = [16, 36];
const TZ = "Australia/Brisbane";
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const money = v => v == null ? "–" : "$" + (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2));
const deg = v => v == null ? "–" : (Math.round(v * 10) / 10).toFixed(1) + "°";
const modeVar = m => `var(--${MODES[m]?.[1] || "fan"})`;
const fmt = (ts, opts) => new Intl.DateTimeFormat("en-AU", {timeZone: TZ, ...opts}).format(ts * 1000);
const roomTemp = s => s?.sensor_temp ?? s?.indoor;
const svgIcon = body => `<svg viewBox="0 0 32 32" width="30" height="30" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
function arrow(x1, y1, x2, y2) {
  const a = Math.atan2(y2 - y1, x2 - x1), h = 5, w = .55;
  const p = t => `${(x2 - h * Math.cos(a + t)).toFixed(1)} ${(y2 - h * Math.sin(a + t)).toFixed(1)}`;
  return `<path d="M${x1} ${y1}L${x2} ${y2}M${p(w)}L${x2} ${y2}L${p(-w)}"/>`;
}
/* Side view: the AC is at top left and the air leaves at a steeper angle with each position. */
const sideUnit = `<rect x="3" y="3" width="10" height="7" rx="2" fill="currentColor" stroke="none"/>`;
const sideArrow = deg => { const r = deg * Math.PI / 180; return sideUnit + arrow(14, 9, +(14 + 15 * Math.cos(r)).toFixed(1), +(9 + 15 * Math.sin(r)).toFixed(1)); };
const UD_OPTIONS = [
  ["Auto", sideUnit + `<path d="M25 13Q25 23 16 26.5"/>` + arrow(24.8,18,25,13) + arrow(21,24.5,16,26.5)],
  ["Highest", sideArrow(8)], ["Middle", sideArrow(28)], ["Normal", sideArrow(50)], ["Lowest", sideArrow(74)],
];
/* Top view: the AC is along the top. It has left and right vanes, so each position draws two arrows. */
const topUnit = `<rect x="4" y="3" width="24" height="5" rx="2" fill="currentColor" stroke="none"/>`;
const OUT = {L: -6, C: 0, R: 6, l: -3, r: 3};
const topArrows = (l, r) => topUnit + arrow(11, 11, 11 + OUT[l], 27) + arrow(21, 11, 21 + OUT[r], 27);
const LR_OPTIONS = [
  ["Auto", topUnit + `<path d="M7 18Q16 28 25 18"/>` + arrow(11,22.5,7,18) + arrow(21,22.5,25,18)],
  ["Both left", topArrows("L","L")], ["Left and centre", topArrows("L","C")], ["Both centre", topArrows("C","C")],
  ["Centre and right", topArrows("C","R")], ["Both right", topArrows("R","R")],
  ["Spread apart", topArrows("L","R")], ["Focused together", topArrows("r","l")],
];
const POWER_ICON = `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M12 3v9M6.5 6.5a8 8 0 1 0 11 0"/></svg>`;
const MODE_ICONS = [
  `<path d="m9 24 7-16 7 16M11.5 18.5h9"/>`,
  `<path d="M16 4v24M5.6 10l20.8 12M26.4 10 5.6 22M16 9l-3-3M16 9l3-3M16 23l-3 3M16 23l3 3"/>`,
  `<circle cx="16" cy="16" r="6"/><path d="M16 3v4M16 25v4M3 16h4M25 16h4M7 7l3 3M22 22l3 3M25 7l-3 3M10 22l-3 3"/>`,
  `<circle cx="16" cy="16" r="2"/><path d="M16 14c-1-5 0-9 4-9 4 1 2 7-4 9ZM18 16c5-1 9 0 9 4-1 4-7 2-9-4ZM16 18c1 5 0 9-4 9-4-1-2-7 4-9ZM14 16c-5 1-9 0-9-4 1-4 7-2 9 4Z"/>`,
  `<path d="M16 4c5 7 8 11 8 15a8 8 0 0 1-16 0c0-4 3-8 8-15Z"/>`,
];
const fanBars = level => level === 0
  ? svgIcon(`<path d="M6 18a10 10 0 0 1 20 0"/><path d="m16 18 4-5"/>`)
  : svgIcon([0,1,2,3].map(i => `<rect x="${6+i*5.5}" y="${22-i*4-4}" width="3.5" height="${i*4+4}" rx="1.5" ${i<level?'fill="currentColor"':'opacity=".3"'} stroke="${i<level?"none":"currentColor"}" stroke-width="1"/>`).join(""));
const clock = ts => fmt(ts, {hour: "numeric", minute: "2-digit"});

let timerRef = null, resizeRef = null;

async function api(path, options = {}) {
  const init = {...options};
  if (init.body !== undefined) { init.body = JSON.stringify(init.body); init.headers = {"Content-Type": "application/json"}; }
  const r = await (window.demoFetch || fetch)(path, init);
  if (r.status === 401 && !path.endsWith("/login")) { showLogin(); throw new Error("Sign in to continue."); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    throw new Error(typeof d === "string" ? d : d?.[0]?.msg?.replace(/^Value error, /, "") || "That did not work. Try again.");
  }
  return data;
}

function toast(text) {
  document.querySelector(".toast")?.remove();
  const el = document.createElement("div");
  el.className = "toast"; el.setAttribute("role", "status"); el.textContent = text;
  document.body.append(el);
  setTimeout(() => el.remove(), text.length > 120 ? 20000 : 5000);
}
const attempt = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };

function statusText(s) {
  if (!s) return "Waiting for first reading";
  if (s.online === false) return "Not answering";
  if (s.error) return `Fault ${s.error}`;
  if (!s.power) return "Off";
  const name = MODES[s.mode]?.[0];
  return s.mode === 3 ? `${name} running` : `${name} to ${s.setpoint}°`;
}

function roomScene(s) {
  const t = roomTemp(s);
  if (!s || s.online === false || t == null) return {cls:"quiet", art:""};
  if (s.power && s.mode !== 2) return {cls:"moving", art:`<svg class="waves" viewBox="0 0 720 72" fill="none" stroke="currentColor" stroke-width="10" aria-hidden="true"><path d="M0 18${"c30-18 59 18 89 0s59 18 89 0".repeat(4)}"/><path d="M0 48${"c30-18 59 18 89 0s59 18 89 0".repeat(4)}"/></svg>`};
  const cls = t >= 30 ? "hot" : t >= 26 ? "warm" : t >= 21 ? "mild" : "cold";
  const top = Math.round(Math.max(8, Math.min(120, 8 + (33 - t) * 7.5)));
  return {cls, art:`<div class="sun" style="top:${top}px" aria-hidden="true"></div>`};
}
const infoText = (s, u) => [statusText(s) + (u?.timer ? ` until ${clock(u.timer.at)}` : ""), s?.humidity != null ? `${Math.round(s.humidity)}% humidity` : null].filter(Boolean).join(", ");

const ICON = {
  stats: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 20h18M4 15l5-6 4 4 7-8"/></svg>`,
  warn: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 2 21h20L12 3Z"/><path d="M12 10v5M12 18h.01"/></svg>`,
  home: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M3 11 12 4l9 7v9H3z"/></svg>`,
  cost: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m13 2-9 12h7l-1 8 9-12h-7z"/></svg>`,
  auto: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`,
  set: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></svg>`,
};

function nav(active) {
  const items = [["home","Home",ICON.home],["stats","Stats",ICON.stats],["costs","Costs",ICON.cost],["automate","Automate",ICON.auto],["setup","Setup",ICON.set]];
  return `<nav class="tabs" aria-label="Main">${items.map(([k,l,i]) =>
    `<a href="#${k}" ${k===active?'aria-current="page"':""}>${i}<span>${l}</span></a>`).join("")}</nav>`;
}

function page(active, html) {
  document.querySelector("nav.tabs")?.remove();
  app.innerHTML = (window.DEMO_NOTE ? `<p class="demo-note">${esc(window.DEMO_NOTE)}</p>` : "") + html;
  document.body.insertAdjacentHTML("beforeend", nav(active));
}

function maintenanceLink(m) {
  if (!m) return "";
  const text = m.due ? `${m.due} maintenance ${m.due===1?"task":"tasks"} due`
    : m.unknown ? `Record when your filters were last cleaned`
    : m.soon ? `${m.soon} maintenance ${m.soon===1?"task":"tasks"} due soon` : `Maintenance is up to date`;
  return `<a class="link-row" href="#maintenance"><span>${text}</span><span aria-hidden="true">›</span></a>`;
}

/* ---------- Home ---------- */
async function viewHome() {
  const render = async () => {
    const d = await api("/api/dashboard");
    if (route().name !== "home") return;
    const rooms = d.units.map(u => {
      const s = u.state, sc = roomScene(s);
      return `<article class="room ${sc.cls}" data-room="${u.id}">${sc.art}
        <div class="room-line"><h2 class="room-name">${esc(u.name)}</h2>
          <button class="switch" role="switch" data-toggle="${u.id}" aria-checked="${!!s?.power}" aria-label="Turn ${esc(u.name)} ${s?.power?"off":"on"}" ${!s||s.online===false?"disabled":""}></button></div>
        <div class="room-line bottom"><div class="grow"><div class="room-temp">${s?deg(roomTemp(s)):"–"}</div>
          <div class="room-info ${s?.online===false||s?.error?"offline":""}">${esc(infoText(s,u))}</div>
          <div class="room-info muted">${money(u.today_cost)} today</div></div>
          <a class="control-btn" href="#room-${u.id}" aria-label="Control ${esc(u.name)}">Control</a></div>
      </article>`;
    }).join("");
    const empty = `<div class="panel"><h2>Add your first AC</h2><p>Go to Setup and find the ACs on your home network.</p><a class="text-btn" href="#setup">Open Setup</a></div>`;
    page("home", `
      <header class="top"><h1>Home Air</h1><span class="muted">Outside ${deg(d.outdoor)}</span></header>
      <section class="totals" aria-label="Running costs"><span><b>${money(d.today_cost)}</b> today</span><span><b>${money(d.month_cost)}</b> this month</span></section>
      ${d.alerts.filter(a => !a.kind.startsWith("care-")).map(a => `<div class="alert" role="status">${ICON.warn}<span>${esc(a.text)}</span></div>`).join("")}
      ${d.rate_is_example ? `<p class="small muted">Costs use an example rate of 33c/kWh. <a href="#setup" style="color:var(--accent)">Enter yours</a>.</p>` : ""}
      ${maintenanceLink(d.maintenance)}
      ${d.units.length ? `<section class="rooms" aria-label="Rooms">${rooms}</section><a class="link-row" href="#setup"><span>Add another AC</span><span aria-hidden="true">›</span></a>` : empty}`);
    app.querySelectorAll("[data-room]").forEach(el => {
      const open = () => location.hash = "room-" + el.dataset.room;
      el.addEventListener("click", open);
    });
    app.querySelectorAll("[data-toggle]").forEach(b => b.addEventListener("click", attempt(async e => {
      e.stopPropagation();
      if (b.getAttribute("aria-busy") === "true") return;
      const on = b.getAttribute("aria-checked") !== "true";
      b.setAttribute("aria-checked", on); b.setAttribute("aria-busy", "true");
      clearInterval(timerRef);
      try { await api(`/api/units/${b.dataset.toggle}/state`, {method: "POST", body: {power: on}}); }
      catch (err) { b.setAttribute("aria-checked", !on); throw err; }
      finally { timerRef = setInterval(attempt(render), 20000); }
      await render();
    })));
  };
  await render();
  timerRef = setInterval(attempt(render), 20000);
}

/* ---------- Room ---------- */
async function viewRoom(id) {
  const d = await api("/api/dashboard");
  const u = d.units.find(x => x.id === id);
  if (!u) { location.hash = "home"; return; }
  const local = {...(u.state || {power:false,mode:1,setpoint:24,fan:0,ud:0,lr:0})};
  const loadHistory = attempt(() => refreshHistory());
  let range = recall("room-range", "day"), pending = {}, sendTimer = null, busy = false, timer = u.timer;
  if (!["hour","day","week","month"].includes(range)) range = "day";
  const send = attempt(async () => {
    const body = pending; pending = {}; busy = true; paint();
    try { Object.assign(local, await api(`/api/units/${id}/state`, {method: "POST", body})); }
    catch (e) { Object.assign(local, u.state || {}); throw e; }
    finally { busy = false; paint(); }
    loadHistory();
  });
  const change = (changes, wait = 0) => {
    Object.assign(local, changes); Object.assign(pending, changes); paint();
    clearTimeout(sendTimer); sendTimer = setTimeout(send, wait);
  };
  const seg = (label, opts, value, key, color) => `<div class="field"><span>${label}</span><div class="seg" role="group" aria-label="${label}">${
    opts.map((o,i) => `<button data-set="${key}" data-val="${i}" aria-pressed="${value===i}" ${color?`style="--m:${modeVar(i)}"`:""}>${o}</button>`).join("")}</div></div>`;
  const iconSeg = (label, opts, value, key) => `<div class="field"><span>${label}: <b>${esc(opts[value]?.[0] ?? "Unknown")}</b></span><div class="seg icons" role="group" aria-label="${label}">${
    opts.map(([name,icon],i) => `<button data-set="${key}" data-val="${i}" aria-label="${esc(name)}" title="${esc(name)}" aria-pressed="${value===i}">${svgIcon(icon)}</button>`).join("")}</div></div>`;
  const noTemp = () => local.mode === 3;

  page("", `<div class="room-page"><div class="room-bar"><a class="back" href="#home" aria-label="All rooms">‹</a><h1>${esc(u.name)}</h1><span class="muted small" id="today"></span></div>
      <section class="ac-hero" id="hero"><canvas id="ac-canvas" role="img"></canvas></section><div class="hero-stats" id="hero-stats"></div>
      <p class="air-caption" id="air-caption" role="status"></p>
      <div id="controls" class="room-controls"></div></div>
    <section class="panel"><div class="row between wrap"><h2>History</h2><div class="seg" id="ranges" role="group" aria-label="History range">
      ${[["hour","Hour"],["day","Day"],["week","Week"],["month","Month"]].map(([k,l]) => `<button data-range="${k}" aria-pressed="${k===range}">${l}</button>`).join("")}</div></div>
      <div id="charts" class="stack"></div></section>
    <section class="panel"><h2>Activity</h2><ul class="log" id="log"></ul></section>`);

  const stage = createAirStage(document.getElementById("ac-canvas"));
  const airText = () => {
    if (!local.power) return "AC off";
    const fan = local.fan === 0 ? "Auto fan" : `${FANS[local.fan]} fan`;
    if (local.entrust) return `${MODES[local.mode]?.[0]}, ${fan.toLowerCase()}, 3D Auto airflow`;
    return `${MODES[local.mode]?.[0]}, ${fan.toLowerCase()}. Up and down: ${UD_OPTIONS[local.ud]?.[0].toLowerCase()}. Left and right: ${LR_OPTIONS[local.lr]?.[0].toLowerCase()}`;
  };
  const stat = (v,l) => `<div><b>${v}</b><span>${l}</span></div>`;
  function paint() {
    const el = document.getElementById("controls");
    if (!el) return;
    const sc = roomScene(local).cls;
    document.getElementById("hero").className = `ac-hero room-tint ${sc}`;
    stage.set({...local});
    document.getElementById("ac-canvas").setAttribute("aria-label", `Air conditioner seen from the front and side. ${airText()}`);
    document.getElementById("hero-stats").innerHTML = stat(deg(roomTemp(local)),"Room") + (local.humidity!=null?stat(`${Math.round(local.humidity)}%`,"Humidity"):"") + stat(deg(local.outdoor),"Outside");
    document.getElementById("today").textContent = `${money(u.today_cost)} today`;
    document.getElementById("air-caption").textContent = busy ? "Sending to the AC…" : (local.online===false ? "Not answering" : local.error ? `Fault ${local.error}` : airText());
    const timerHtml = timer
      ? `<div class="row between"><span>${timer.action.power===false?"Turns off":"Changes"} at ${clock(timer.at)}</span><button class="text-btn" id="cancel-timer">Cancel timer</button></div>`
      : `<div class="chips">${[[30,"30 min"],[60,"1 hour"],[120,"2 hours"],[240,"4 hours"],[480,"8 hours"]].map(([m,l]) => `<button class="chip" data-timer="${m}">${l}</button>`).join("")}</div>`;
    const tiles = (label, key, value, items) => `<div class="field"><span>${label}</span><div class="tiles" role="group" aria-label="${label}">${items.map(([name,icon],i) => `<button data-set="${key}" data-val="${i}" aria-pressed="${value===i}">${icon}<span>${name}</span></button>`).join("")}</div></div>`;
    el.innerHTML = `
      <section class="set-row ${noTemp()?"dim":""}">
        <button class="round" id="down" aria-label="Lower temperature" ${noTemp()||local.setpoint<=16?"disabled":""}>−</button>
        <div class="set-value"><output aria-live="polite">${noTemp()?"Fan":Number(local.setpoint).toFixed(1)+"°"}</output><span class="small muted">${noTemp()?"No temperature in Fan mode":"Set temperature"}</span></div>
        <button class="round" id="up" aria-label="Raise temperature" ${noTemp()||local.setpoint>=31?"disabled":""}>+</button>
      </section>
      <button class="power ${local.power?"on":""}" id="power" aria-busy="${busy}">${POWER_ICON}${local.power?"Turn off":"Turn on"}</button>
      ${tiles("Mode","mode",local.mode,MODES.map((m,i)=>[m[0],svgIcon(MODE_ICONS[i])]))}
      ${tiles("Fan speed","fan",local.fan,FANS.map((n,i)=>[n==="Medium"?"Med":n,fanBars(i)]))}
      <div class="room-divider"></div>
      ${iconSeg("Up and down", UD_OPTIONS, local.ud, "ud")}
      ${local.has_lr!==false?iconSeg("Left and right", LR_OPTIONS, local.lr, "lr"):""}
      ${local.has_3d!==false?`<div class="row between"><div><div>3D Auto airflow</div><div class="small muted">Sweeps both directions automatically</div></div><button class="switch" role="switch" id="entrust" aria-label="3D Auto airflow" aria-checked="${!!local.entrust}"></button></div>`:""}
      <div class="room-divider"></div>
      <div class="field"><span>Turn off in</span>${timerHtml}</div>`;
    el.querySelector("#down").onclick = () => change({setpoint: local.setpoint - .5}, 900);
    el.querySelector("#up").onclick = () => change({setpoint: local.setpoint + .5}, 900);
    el.querySelector("#power").onclick = () => change({power: !local.power});
    el.querySelector("#entrust")?.addEventListener("click", () => change({entrust: !local.entrust}));
    el.querySelectorAll("[data-set]").forEach(b => b.onclick = () => change({[b.dataset.set]: Number(b.dataset.val)}, 300));
    el.querySelectorAll("[data-timer]").forEach(b => b.onclick = attempt(async () => {
      const action = {power:false};
      const r = await api(`/api/units/${id}/timer`, {method:"POST", body:{minutes:Number(b.dataset.timer), action}});
      timer = {at:r.at, action}; paint(); toast(`${u.name} will turn off at ${clock(r.at)}.`);
    }));
    el.querySelector("#cancel-timer")?.addEventListener("click", attempt(async () => {
      await api(`/api/units/${id}/timer`, {method:"DELETE"}); timer = null; paint();
    }));
  }
  paint();

  async function refreshHistory() {
    const h = await api(`/api/units/${id}/history?range=${range}`);
    const charts = document.getElementById("charts");
    if (!charts) return;
    const pick = k => h.samples.filter(s => s[k] != null).map(s => [s.ts, s[k]]);
    const hasHum = h.samples.some(s => s.humidity != null);
    charts.innerHTML = h.samples.length ? "" : `<p class="muted">Readings appear here within a few minutes of adding this AC.</p>`;
    const bands = [];
    h.samples.forEach(s => { if (s.power) { const b = bands[bands.length-1]; if (b && s.ts - b[1] <= h.bucket) b[1] = s.ts + h.bucket; else bands.push([s.ts, s.ts + h.bucket]); }});
    const draw = () => {
      if (!h.samples.length) return;
      charts.innerHTML = `<div class="stack"><h3>Temperature</h3><div class="chart" id="c-temp"></div>
        <div class="legend"><span><i style="background:var(--ink)"></i>Room</span><span><i style="background:var(--room2)"></i>Outside</span><span><i class="dash" style="--c:var(--accent)"></i>Set point</span><span><i class="block" style="background:var(--band)"></i>AC on</span></div></div>
        ${hasHum?`<div class="stack"><h3>Humidity</h3><div class="chart" id="c-hum"></div></div>`:""}`;
      const start = h.since, end = h.samples[h.samples.length-1].ts + h.bucket;
      lineChart(document.getElementById("c-temp"), {range, start, end, bands, gap: h.bucket*3, unit:"°", digits:1, series:[
        {name:"Room", color:"var(--ink)", values:pick("indoor")},
        {name:"Outside", color:"var(--room2)", values:pick("outdoor")},
        {name:"Set point", color:"var(--accent)", dash:true, values:pick("setpoint")},
      ]});
      if (hasHum) lineChart(document.getElementById("c-hum"), {range, start, end, bands, gap:h.bucket*3, unit:"%", digits:0, height:130, series:[
        {name:"Humidity", color:"var(--room3)", values:pick("humidity")}]});
    };
    draw();
    resizeRef = draw;
    const log = document.getElementById("log");
    log.innerHTML = h.events.length ? h.events.map(e =>
      `<li><time>${fmt(e.ts,{day:"numeric",month:"short"})} ${clock(e.ts)}</time><span>${esc(e.text)}</span></li>`).join("")
      : `<li class="muted">No changes in this period.</li>`;
  }
  document.getElementById("ranges").onclick = e => {
    const b = e.target.closest("[data-range]"); if (!b) return;
    range = b.dataset.range; remember("room-range", range);
    document.querySelectorAll("[data-range]").forEach(x => x.setAttribute("aria-pressed", x===b));
    loadHistory();
  };
  await loadHistory();
}

/* ---------- Charts: single axis, thin marks, shared crosshair ---------- */
function niceTicks(min, max, count = 4) {
  const span = max - min || 1, raw = span / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1,2,5,10].map(m => m*mag).find(s => s >= raw);
  const lo = Math.floor(min/step)*step, hi = Math.ceil(max/step)*step, out = [];
  for (let v = lo; v <= hi + step/2; v += step) out.push(Math.round(v*100)/100);
  return out;
}
function xTicks(range, start, end) {
  if (range === "year") {
    const out = [], d = new Date(start * 1000);
    d.setUTCDate(1); d.setUTCHours(-10, 0, 0, 0);
    while (d.getTime() / 1000 < end) { d.setUTCMonth(d.getUTCMonth() + 2); if (d.getTime() / 1000 < end && d.getTime() / 1000 > start) out.push(d.getTime() / 1000); }
    return out;
  }
  const stepH = {hour:.25, day:6, week:24, month:168}[range], step = stepH*3600, out = [];
  const offset = 36000; // Brisbane has no daylight saving
  for (let t = Math.ceil((start+offset)/step)*step-offset; t < end; t += step) out.push(t);
  return out;
}
function xLabel(range, t) {
  if (range === "hour" || range === "day") return clock(t);
  if (range === "week") return fmt(t,{weekday:"short"});
  if (range === "year") return fmt(t,{month:"short"});
  return fmt(t,{day:"numeric",month:"short"});
}
function lineChart(el, o) {
  const W = Math.max(280, el.clientWidth), H = o.height || 210, m = {t:8,r:10,b:24,l:34};
  const all = o.series.flatMap(s => s.values.map(v => v[1]));
  if (!all.length) { el.innerHTML = `<p class="muted small">No readings in this period.</p>`; return; }
  const ticks = niceTicks(Math.min(...all), Math.max(...all));
  const y0 = ticks[0], y1 = ticks[ticks.length-1];
  const X = t => m.l + (t-o.start)/(o.end-o.start)*(W-m.l-m.r);
  const Y = v => H-m.b - (v-y0)/(y1-y0||1)*(H-m.t-m.b);
  const path = s => { let d="", last=null; for (const [t,v] of s.values) { d += `${last===null||t-last>o.gap?"M":"L"}${X(t).toFixed(1)} ${Y(v).toFixed(1)}`; last=t; } return d; };
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="${esc(o.series.map(s=>s.name).join(", "))} over time">
    ${(o.bands||[]).map(([a,b]) => `<rect x="${X(Math.max(a,o.start)).toFixed(1)}" y="${m.t}" width="${Math.max(1,X(Math.min(b,o.end))-X(Math.max(a,o.start))).toFixed(1)}" height="${H-m.t-m.b}" fill="var(--band)"/>`).join("")}
    ${ticks.map(v => `<line class="grid-line" x1="${m.l}" x2="${W-m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l-6}" y="${Y(v)+4}" text-anchor="end">${v}${o.unit}</text>`).join("")}
    ${xTicks(o.range,o.start,o.end).map(t => `<text x="${X(t)}" y="${H-6}" text-anchor="middle">${esc(xLabel(o.range,t))}</text>`).join("")}
    ${o.series.map(s => `<path d="${path(s)}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" ${s.dash?'stroke-dasharray="5 5"':""}/>`).join("")}
    <line id="cross" y1="${m.t}" y2="${H-m.b}" stroke="var(--muted)" stroke-width="1" visibility="hidden"/>
  </svg><div class="tip" hidden></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip"), cross = el.querySelector("#cross");
  const move = e => {
    const rect = svg.getBoundingClientRect(), px = (e.clientX-rect.left)/rect.width*W;
    const t = o.start + (px-m.l)/(W-m.l-m.r)*(o.end-o.start);
    const rows = o.series.map(s => { let best=null; for (const p of s.values) if (!best||Math.abs(p[0]-t)<Math.abs(best[0]-t)) best=p;
      return best && Math.abs(best[0]-t)<=o.gap ? {name:s.name,v:best[1],ts:best[0]} : null; }).filter(Boolean);
    if (!rows.length) { tip.hidden=true; cross.setAttribute("visibility","hidden"); return; }
    const x = X(rows[0].ts);
    cross.setAttribute("x1",x); cross.setAttribute("x2",x); cross.setAttribute("visibility","visible");
    tip.innerHTML = `<b>${fmt(rows[0].ts,{weekday:"short",day:"numeric",month:"short"})} ${clock(rows[0].ts)}</b><br>${rows.map(r=>`${esc(r.name)} ${r.v.toFixed(o.digits)}${o.unit}`).join("<br>")}`;
    tip.hidden=false;
    const w = tip.offsetWidth, sx = x/W*rect.width;
    tip.style.left = Math.max(0,Math.min(rect.width-w, sx>rect.width/2?sx-w-10:sx+10))+"px";
  };
  svg.addEventListener("pointermove", move);
  svg.addEventListener("pointerdown", move);
  svg.addEventListener("pointerleave", () => { tip.hidden=true; cross.setAttribute("visibility","hidden"); });
}
function stackedBars(el, c) {
  const W = Math.max(280, el.clientWidth), H = 190, m = {t:8,r:4,b:24,l:38};
  const n = c.days_in_month, unitIds = c.units.map(u=>u.id), days = {};
  c.days.forEach(r => { (days[r.day] ||= {})[r.unit_id] = r; });
  const totals = Object.values(days).map(d => Object.values(d).reduce((a,r)=>a+r.cost,0));
  const ticks = niceTicks(0, Math.max(...totals, 1), 3), top = ticks[ticks.length-1];
  const Y = v => H-m.b-v/top*(H-m.t-m.b), slot = (W-m.l-m.r)/n, bw = Math.max(3, slot-2);
  let bars = "";
  for (let i=1;i<=n;i++) {
    const key = `${c.month}-${String(i).padStart(2,"0")}`, d = days[key]; if (!d) continue;
    let y = H-m.b; const x = m.l+(i-1)*slot+1;
    const parts = unitIds.filter(id=>d[id]);
    parts.forEach((id,idx) => {
      const h = Math.max(1, d[id].cost/top*(H-m.t-m.b)-(idx<parts.length-1?1:0)); y -= h;
      const color = `var(--room${(unitIds.indexOf(id)%4)+1})`;
      bars += idx===parts.length-1
        ? `<path d="M${x} ${y+h}V${y+Math.min(2,h)}q0 -2 2 -2h${bw-4}q2 0 2 2V${y+h}z" fill="${color}"/>`
        : `<rect x="${x}" y="${y}" width="${bw}" height="${h}" fill="${color}"/>`;
      y -= 1;
    });
    bars += `<rect data-day="${key}" x="${m.l+(i-1)*slot}" y="${m.t}" width="${slot}" height="${H-m.t-m.b}" fill="transparent"/>`;
  }
  const labels = [1,8,15,22,29].filter(d=>d<=n).map(d=>`<text x="${m.l+(d-.5)*slot}" y="${H-6}" text-anchor="middle">${d}</text>`).join("");
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Daily running cost by room">
    ${ticks.map(v=>`<line class="grid-line" x1="${m.l}" x2="${W-m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l-6}" y="${Y(v)+4}" text-anchor="end">$${v}</text>`).join("")}
    ${bars}${labels}</svg><div class="tip" hidden></div>`;
  const tip = el.querySelector(".tip"), svg = el.querySelector("svg");
  const show = e => {
    const key = e.target.dataset?.day; if (!key) { tip.hidden=true; return; }
    const d = days[key], total = Object.values(d).reduce((a,r)=>a+r.cost,0);
    tip.innerHTML = `<b>${Number(key.slice(8))} ${fmt(Date.parse(key+"T12:00:00+10:00")/1000,{month:"short"})}: ${money(total)}</b><br>`+
      c.units.filter(u=>d[u.id]).map(u=>`${esc(u.name)} ${money(d[u.id].cost)}`).join("<br>");
    tip.hidden=false;
    const rect = svg.getBoundingClientRect(), sx = e.clientX-rect.left, w = tip.offsetWidth;
    tip.style.left = Math.max(0,Math.min(rect.width-w, sx>rect.width/2?sx-w-10:sx+10))+"px";
  };
  svg.addEventListener("pointermove", show); svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", () => tip.hidden=true);
}

/* ---------- Stats ---------- */
const remember = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch {} };
const recall = (key, fallback) => { try { const v = localStorage.getItem(key); return v == null ? fallback : JSON.parse(v); } catch { return fallback; } };

async function viewStats(range = recall("stats-range", "week"), hidden = new Set(recall("stats-hidden", []))) {
  if (!["day","week","month","year"].includes(range)) range = "week";
  remember("stats-range", range); remember("stats-hidden", [...hidden]);
  const st = await api(`/api/stats?range=${range}`);
  const colour = i => `var(--room${i%4+1})`;
  const shown = st.units.map((u,i) => ({...u, color: colour(i)})).filter(u => !hidden.has(u.id));
  const hasHum = shown.some(u => u.humidity.length);
  const f = (v,suffix) => v == null ? "–" : `${v.toFixed(suffix==="%"?0:1)}${suffix}`;
  const partial = st.first_reading && st.first_reading > st.since + st.bucket;
  page("stats", `<h1>Stats</h1>
    <div class="seg" id="stat-range" role="group" aria-label="Time period">${[["day","Day"],["week","Week"],["month","Month"],["year","Year"]].map(([k,l])=>`<button data-r="${k}" aria-pressed="${k===range}">${l}</button>`).join("")}</div>
    <div class="chips" role="group" aria-label="Rooms">${st.units.map((u,i)=>`<button class="chip room-chip" data-u="${u.id}" aria-pressed="${!hidden.has(u.id)}"><i style="background:${colour(i)}"></i>${esc(u.name)}</button>`).join("")}</div>
    ${partial?`<p class="small muted">Readings start on ${fmt(st.first_reading,{day:"numeric",month:"long",year:"numeric"})}, so this period is only partly filled.</p>`:""}
    <section class="panel"><h2>Temperature</h2><div class="chart" id="s-temp"></div>
      <div class="legend">${shown.map(u=>`<span><i style="background:${u.color}"></i>${esc(u.name)}</span>`).join("")}<span><i class="dash" style="--c:var(--muted)"></i>Outside</span></div></section>
    <section class="panel"><h2>Humidity</h2>${hasHum?`<div class="chart" id="s-hum"></div>
      <div class="legend">${shown.filter(u=>u.humidity.length).map(u=>`<span><i style="background:${u.color}"></i>${esc(u.name)}</span>`).join("")}</div>`:`<p class="muted">No humidity readings for these rooms in this period. Link a Sensibo pod or Tapo sensor in Setup.</p>`}</section>
    <section class="panel"><h2>Averages and extremes</h2><div class="scroll"><table><thead><tr><th>Room</th><th class="n">Avg</th><th class="n">Low</th><th class="n">High</th><th class="n">Avg RH</th><th class="n">High RH</th></tr></thead>
      <tbody>${st.units.map(u=>`<tr><td>${esc(u.name)}</td><td class="n">${f(u.avg_temp,"°")}</td><td class="n">${f(u.min_temp,"°")}</td><td class="n">${f(u.max_temp,"°")}</td><td class="n">${f(u.avg_hum,"%")}</td><td class="n">${f(u.max_hum,"%")}</td></tr>`).join("")}</tbody></table></div></section>`);
  const end = Math.floor(Date.now()/1000), gap = st.bucket*4;
  const draw = () => {
    lineChart(document.getElementById("s-temp"), {range, start:st.since, end, gap, unit:"°", digits:1, height:230, series:[
      ...shown.map(u=>({name:u.name,color:u.color,values:u.temp})),
      {name:"Outside",color:"var(--muted)",dash:true,values:st.outside}]});
    if (hasHum) lineChart(document.getElementById("s-hum"), {range, start:st.since, end, gap, unit:"%", digits:0, height:190,
      series:shown.filter(u=>u.humidity.length).map(u=>({name:u.name,color:u.color,values:u.humidity}))});
  };
  draw(); resizeRef = draw;
  document.getElementById("stat-range").onclick = attempt(e => { const b=e.target.closest("[data-r]"); if(b) return viewStats(b.dataset.r, hidden); });
  app.querySelectorAll("[data-u]").forEach(b => b.onclick = attempt(() => {
    const id=Number(b.dataset.u), next=new Set(hidden);
    next.has(id)?next.delete(id):next.add(id);
    return viewStats(range,next);
  }));
}

/* ---------- Maintenance ---------- */
async function viewMaintenance() {
  const m = await api("/api/maintenance");
  const dueText = t => {
    if (t.state === "unknown") return "Not recorded yet";
    const bits = [];
    if (t.days_left != null) bits.push(t.days_left <= 0 ? `${Math.ceil(-t.days_left)} days overdue` : `${Math.ceil(t.days_left)} days left`);
    if (t.hours_left != null) bits.push(t.hours_left <= 0 ? `${Math.ceil(-t.hours_left)} run hours over` : `${Math.ceil(t.hours_left)} run hours left`);
    return bits.join(", ");
  };
  const label = {due:"Due",soon:"Soon",ok:"OK",unknown:"Set date"};
  const every = t => [t.interval_days&&`${t.interval_days} days`, t.interval_run_hours&&`${t.interval_run_hours} run hours`].filter(Boolean).join(" or ");
  const order = {due:0,soon:1,unknown:2,ok:3};
  const groups = m.units.map(u => `<section class="panel"><h2>${esc(u.name)}</h2><div>${m.tasks.filter(t=>t.unit_id===u.id).sort((a,b)=>order[a.state]-order[b.state]).map(t=>`
    <div class="item"><span class="pill ${t.state}">${label[t.state]}</span><div class="grow"><b>${esc(t.name)}</b>
      <div class="small muted">${esc(dueText(t))}. Every ${esc(every(t))}${t.last_done_ts?`. Last done ${fmt(t.last_done_ts,{day:"numeric",month:"short",year:"numeric"})}`:""}</div>
      <div class="row wrap"><button class="text-btn" data-done="${t.id}">Mark done</button><button class="text-btn" data-edit="${t.id}">Edit</button><button class="text-btn danger" data-del-t="${t.id}">Remove</button></div></div></div>`).join("")||`<p class="muted">No tasks for this AC.</p>`}</div></section>`).join("");
  page("", `<a class="back" href="#home">‹ Home</a><div class="row between"><h1>Maintenance</h1><button class="text-btn" id="add-task" ${m.units.length?"":"disabled"}>Add task</button></div>
    <p class="small muted">Tasks fall due on time or run hours, whichever comes first. The ACs don't report filter condition, so these are reminders. The intervals are starting points, so check your manual.</p>
    ${groups||`<p class="muted">Add an AC in Setup to start tracking maintenance.</p>`}
    <section class="panel"><h2>History</h2>${m.log.length?`<ul class="log">${m.log.map(l=>`<li><time>${fmt(l.ts,{day:"numeric",month:"short",year:"numeric"})}</time><span>${esc(l.unit_name)}: ${esc(l.name)}${l.note?`. ${esc(l.note)}`:""}</span></li>`).join("")}</ul>`:`<p class="muted">Completed tasks appear here.</p>`}</section>`);
  const today = fmt(Date.now()/1000,{year:"numeric",month:"2-digit",day:"2-digit"}).split("/").reverse().join("-");
  app.querySelectorAll("[data-done]").forEach(b => b.onclick = () => {
    const t = m.tasks.find(x=>x.id===Number(b.dataset.done));
    dialog(`<h2>${esc(t.name)}</h2><p class="muted">${esc(t.unit)}</p><label class="field"><span>Date done</span><input type="date" name="date" value="${today}" max="${today}" required></label>
      <label class="field"><span>Note (optional)</span><input type="text" name="note" maxlength="200"></label>`, async f => {
        await api(`/api/maintenance/${t.id}/done`,{method:"POST",body:{date:f.get("date"),note:f.get("note")||null}}); });
  });
  app.querySelectorAll("[data-edit]").forEach(b => b.onclick = () => {
    const t = m.tasks.find(x=>x.id===Number(b.dataset.edit));
    dialog(`<h2>${esc(t.name)}</h2><div class="two"><label class="field"><span>Every (days)</span><input type="number" name="d" min="0" value="${t.interval_days||""}"></label><label class="field"><span>Or every (run hours)</span><input type="number" name="h" min="0" value="${t.interval_run_hours||""}"></label></div>`, async f => {
      await api(`/api/maintenance/${t.id}`,{method:"PATCH",body:{interval_days:Number(f.get("d"))||0,interval_run_hours:Number(f.get("h"))||0}}); });
  });
  app.querySelectorAll("[data-del-t]").forEach(b => confirmButton("Remove",async()=>{await api(`/api/maintenance/${b.dataset.delT}`,{method:"DELETE"});render();})(b));
  document.getElementById("add-task").onclick = () => dialog(`<h2>Add task</h2><label class="field"><span>Task</span><input type="text" name="name" required maxlength="60" placeholder="Test drain"></label>
    <label class="field"><span>AC</span><select name="unit">${m.units.map(u=>`<option value="${u.id}">${esc(u.name)}</option>`).join("")}</select></label>
    <div class="two"><label class="field"><span>Every (days)</span><input type="number" name="d" min="1" value="90"></label><label class="field"><span>Or every (run hours)</span><input type="number" name="h" min="1"></label></div>`, async f => {
      await api("/api/maintenance",{method:"POST",body:{unit_id:Number(f.get("unit")),name:f.get("name"),interval_days:Number(f.get("d"))||null,interval_run_hours:Number(f.get("h"))||null}}); });
}

/* ---------- Costs ---------- */
async function viewCosts(month) {
  const c = await api("/api/costs" + (month ? `?month=${month}` : ""));
  const name = m => new Date(m+"-15").toLocaleDateString("en-AU",{month:"long",year:"numeric"});
  const shift = (m,by) => { const [y,mm]=m.split("-").map(Number), d=new Date(y,mm-1+by,1); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}`; };
  const perUnit = c.units.map(u => { const rows=c.days.filter(r=>r.unit_id===u.id);
    return {...u, cost:rows.reduce((a,r)=>a+r.cost,0), kwh:rows.reduce((a,r)=>a+r.kwh,0)}; });
  const diff = c.total - c.previous_total;
  page("costs", `
    <header class="top"><h1>Costs</h1><span class="row"><button class="text-btn" id="prev" aria-label="Previous month">‹</button><span>${name(c.month)}</span><button class="text-btn" id="next" aria-label="Next month" ${c.projected!=null?"disabled":""}>›</button></span></header>
    <section class="stack"><div class="big-cost">${money(c.total)}</div>
      <p class="muted">${c.kwh.toFixed(1)} kWh${c.projected!=null?`. On track for about ${money(c.projected)} this month`:""}${c.previous_total>0&&c.projected==null?`. ${money(Math.abs(diff))} ${diff>=0?"more":"less"} than the month before`:""}.</p></section>
    <section class="panel"><h2>Daily cost by room</h2><div class="chart" id="bars"></div>
      <div class="legend">${c.units.map((u,i)=>`<span><i class="block" style="background:var(--room${i%4+1})"></i>${esc(u.name)}</span>`).join("")}</div></section>
    <section class="panel"><h2>By room</h2><div class="scroll"><table><thead><tr><th>Room</th><th class="n">kWh</th><th class="n">Cost</th><th class="n">Share</th></tr></thead>
      <tbody>${perUnit.map(u=>`<tr><td>${esc(u.name)}</td><td class="n">${u.kwh.toFixed(1)}</td><td class="n">${money(u.cost)}</td><td class="n">${c.total?Math.round(u.cost/c.total*100):0}%</td></tr>`).join("")}</tbody></table></div></section>
    <section class="panel"><h2>By month</h2><div class="scroll"><table><thead><tr><th>Month</th><th class="n">kWh</th><th class="n">Cost</th></tr></thead>
      <tbody>${c.months.map(m=>`<tr><td>${name(m.month)}</td><td class="n">${m.kwh.toFixed(0)}</td><td class="n">${money(m.cost)}</td></tr>`).join("")}</tbody></table></div></section>
    <p class="small muted">Costs use ${c.rate}c/kWh${c.rate_is_example?" (an example rate, change it in Setup)":""} and exclude your daily supply charge. Units report energy in 0.25 kWh steps, so totals can read slightly low when a unit cycles often.${c.any_estimated?" Some figures are estimated from running time.":""}</p>`);
  const bars = document.getElementById("bars");
  if (c.days.length) { stackedBars(bars,c); resizeRef = () => stackedBars(bars,c); } else bars.innerHTML = `<p class="muted">No usage recorded this month.</p>`;
  document.getElementById("prev").onclick = attempt(() => viewCosts(shift(c.month,-1)));
  document.getElementById("next").onclick = attempt(() => viewCosts(shift(c.month,1)));
}

/* ---------- Automate ---------- */
const describeAction = a => {
  if (a.power === false) return "Turn off";
  return `Turn on${a.mode!=null?`, ${MODES[a.mode][0]}`:""}${a.setpoint!=null&&a.mode!==3?` ${a.setpoint}°`:""}`;
};
function confirmButton(label, onConfirm) {
  return btn => { btn.onclick = attempt(async () => {
    if (btn.dataset.armed) return onConfirm();
    btn.dataset.armed = "1"; btn.textContent = `Confirm ${label.toLowerCase()}`;
    setTimeout(() => { delete btn.dataset.armed; btn.textContent = label; }, 4000);
  }); };
}
function dialog(html, onSubmit) {
  const d = document.createElement("dialog");
  d.innerHTML = `<form method="dialog" class="stack">${html}<div class="row between"><button type="button" class="secondary" data-close>Cancel</button><button class="primary" type="submit">Save</button></div></form>`;
  document.body.append(d);
  d.querySelector("[data-close]").onclick = () => d.close();
  d.addEventListener("close", () => d.remove());
  d.querySelector("form").addEventListener("submit", attempt(async e => {
    e.preventDefault(); await onSubmit(new FormData(e.target), d); d.close(); render();
  }));
  d.showModal();
  return d;
}
const actionFields = (withOff = true) => `
  ${withOff?`<label class="field"><span>Action</span><select name="act" id="act"><option value="on">Turn on</option><option value="off">Turn off</option></select></label>`:""}
  <div class="two" id="on-fields">
    <label class="field"><span>Mode</span><select name="mode">${MODES.map((m,i)=>`<option value="${i}" ${i===1?"selected":""}>${m[0]}</option>`).join("")}</select></label>
    <label class="field"><span>Temperature</span><input type="number" name="setpoint" min="16" max="31" step="0.5" value="23" required></label>
  </div>`;
const readAction = f => f.get("act")==="off" ? {power:false} : {power:true, mode:Number(f.get("mode")), setpoint:Number(f.get("setpoint"))};

async function viewAutomate() {
  const a = await api("/api/automations");
  const uname = id => a.units.find(u=>u.id===id)?.name || "Removed AC";
  page("automate", `<h1>Automate</h1>
    <section class="panel"><div class="row between"><h2>Schedules</h2><button class="text-btn" id="add-schedule" ${a.units.length?"":"disabled"}>Add schedule</button></div>
      <div>${a.schedules.map(s=>`<div class="item"><div class="grow"><b>${esc(s.time)} ${esc(s.name)}</b><div class="small muted">${esc(s.unit_ids.map(uname).join(", "))}. ${esc(describeAction(s.action))}. ${s.days.length===7?"Every day":s.days.map(d=>DAYS[d]).join(" ")}</div></div>
        <button class="text-btn danger" data-del-s="${s.id}">Remove</button><button class="switch" role="switch" data-sw-s="${s.id}" aria-checked="${!!s.enabled}" aria-label="Enable ${esc(s.name)}"></button></div>`).join("")||`<p class="muted">Add a schedule to turn ACs on or off at set times.</p>`}</div></section>
    <section class="panel"><div class="row between"><h2>Comfort rules</h2><button class="text-btn" id="add-rule" ${a.units.length?"":"disabled"}>Add rule</button></div>
      <p class="small muted">A rule acts only when a reading crosses a limit, so it won't undo changes you make by hand.</p>
      <div>${a.rules.map(r=>`<div class="item"><div class="grow"><b>${esc(r.name)}</b><div class="small muted">${esc(uname(r.unit_id))}. ${describeAction({power:true,...r.action})} at ${r.high}${r.metric==="humidity"?"%":"°"}, off at ${r.low}${r.metric==="humidity"?"%":"°"}</div></div>
        <button class="text-btn danger" data-del-r="${r.id}">Remove</button><button class="switch" role="switch" data-sw-r="${r.id}" aria-checked="${!!r.enabled}" aria-label="Enable ${esc(r.name)}"></button></div>`).join("")||`<p class="muted">Add a rule to run Dry when humidity climbs, or cool when a room gets hot.</p>`}</div></section>
    <section class="panel"><h2>Auto-off</h2><p class="small muted">Turns an AC off after it has run this long.</p>
      ${a.units.map(u=>`<label class="row between"><span>${esc(u.name)}</span><select style="width:130px" data-autooff="${u.id}" aria-label="Auto-off for ${esc(u.name)}">${[[0,"Never"],[2,"2 hours"],[4,"4 hours"],[8,"8 hours"],[10,"10 hours"],[12,"12 hours"]].map(([v,l])=>`<option value="${v}" ${(u.auto_off_hours||0)===v?"selected":""}>${l}</option>`).join("")}</select></label>`).join("")}</section>`);
  document.getElementById("add-schedule").onclick = () => {
    const d = dialog(`<h2>Add schedule</h2><label class="field"><span>Name</span><input type="text" name="name" required maxlength="40" value="Evening cool"></label>
      <label class="field"><span>Time</span><input type="time" name="time" required value="18:00"></label>
      <div class="field"><span>Rooms</span><div class="chips">${a.units.map(u=>`<label class="check"><input type="checkbox" name="unit" value="${u.id}" checked> ${esc(u.name)}</label>`).join("")}</div></div>
      <div class="field"><span>Days</span><div class="chips">${DAYS.map((x,i)=>`<label class="check"><input type="checkbox" name="day" value="${i}" checked> ${x}</label>`).join("")}</div></div>
      ${actionFields()}`, async f => {
        await api("/api/schedules",{method:"POST",body:{name:f.get("name"),time:f.get("time"),unit_ids:f.getAll("unit").map(Number),days:f.getAll("day").map(Number),action:readAction(f)}});
      });
    wireAct(d);
  };
  document.getElementById("add-rule").onclick = () => {
    const d = dialog(`<h2>Add comfort rule</h2><label class="field"><span>Name</span><input type="text" name="name" required maxlength="40" value="Mould guard"></label>
      <label class="field"><span>Room</span><select name="unit">${a.units.map(u=>`<option value="${u.id}">${esc(u.name)}</option>`).join("")}</select></label>
      <label class="field"><span>Watch</span><select name="metric"><option value="humidity">Humidity (needs a Sensibo pod)</option><option value="temperature">Temperature</option></select></label>
      <div class="two"><label class="field"><span>Turn on at or above</span><input type="number" name="high" required step="0.5" value="75"></label><label class="field"><span>Turn off at or below</span><input type="number" name="low" required step="0.5" value="62"></label></div>
      ${actionFields(false)}`, async f => {
        await api("/api/rules",{method:"POST",body:{name:f.get("name"),unit_id:Number(f.get("unit")),metric:f.get("metric"),high:Number(f.get("high")),low:Number(f.get("low")),action:{mode:Number(f.get("mode")),setpoint:Number(f.get("setpoint"))}}});
      });
    d.querySelector("[name=mode]").value = "4";
  };
  app.querySelectorAll("[data-del-s]").forEach(b => confirmButton("Remove", async()=>{await api(`/api/schedules/${b.dataset.delS}`,{method:"DELETE"});render();})(b));
  app.querySelectorAll("[data-del-r]").forEach(b => confirmButton("Remove", async()=>{await api(`/api/rules/${b.dataset.delR}`,{method:"DELETE"});render();})(b));
  app.querySelectorAll("[data-sw-s]").forEach(b => b.onclick = attempt(async()=>{const on=b.getAttribute("aria-checked")!=="true";await api(`/api/schedules/${b.dataset.swS}?enabled=${on}`,{method:"PATCH"});b.setAttribute("aria-checked",on);}));
  app.querySelectorAll("[data-sw-r]").forEach(b => b.onclick = attempt(async()=>{const on=b.getAttribute("aria-checked")!=="true";await api(`/api/rules/${b.dataset.swR}?enabled=${on}`,{method:"PATCH"});b.setAttribute("aria-checked",on);}));
  app.querySelectorAll("[data-autooff]").forEach(s => s.onchange = attempt(async()=>{await api(`/api/units/${s.dataset.autooff}`,{method:"PATCH",body:{auto_off_hours:Number(s.value)}});toast("Auto-off saved.");}));
}
function wireAct(d) {
  const sel = d.querySelector("#act"), on = d.querySelector("#on-fields");
  const sync = () => { const off = sel.value==="off"; on.hidden = off; on.querySelectorAll("input,select").forEach(i=>i.disabled=off); };
  sel.onchange = sync; sync();
}

/* ---------- Setup ---------- */
async function viewSetup() {
  const s = await api("/api/settings");
  const pods = s.sensibo_connected ? await api("/api/sensibo/pods").catch(()=>[]) : [];
  const tapos = s.tapo_connected ? await api("/api/tapo/sensors").catch(()=>[]) : [];
  page("setup", `<h1>Setup</h1>
    <section class="panel"><h2>Electricity rate</h2>
      <form id="rate" class="row"><label class="field grow"><span>Usage rate including GST, in cents per kWh (from your power bill)</span><input type="number" name="rate" step="0.01" min="1" max="200" value="${s.rate_c_per_kwh}" required></label><button class="primary" style="align-self:end">Save</button></form>
      <p class="small muted">A new rate applies from now on. Past costs stay as they were.</p>${s.rate_is_example?`<p class="small" style="color:var(--warn)">This is an example rate until you save yours.</p>`:""}</section>
    <section class="panel"><h2>Your ACs</h2>
      <div>${s.units.map(u=>`<div class="item"><div class="grow"><input type="text" aria-label="Name" data-name="${u.id}" value="${esc(u.name)}" maxlength="40"><div class="small muted" style="margin-top:4px">${esc(u.host)}</div></div><button class="text-btn danger" data-del="${u.id}">Remove</button></div>`).join("")||`<p class="muted">No ACs yet. Find them below.</p>`}</div>
      <form id="scan" class="row"><label class="field grow"><span>Find ACs on this network</span><input type="text" name="subnet" value="${esc(s.units[0]?s.units[0].host.split(".").slice(0,3).join(".")+".0/24":"192.168.68.0/24")}" required></label><button class="secondary" style="align-self:end">Find ACs</button></form>
      <div id="found" class="stack"></div>
      <form id="add" class="stack"><h3>Add by address</h3><div class="two"><label class="field"><span>Room name</span><input type="text" name="name" required maxlength="40"></label><label class="field"><span>IP address</span><input type="text" name="host" required inputmode="decimal"></label></div><div><button class="primary">Add AC</button></div></form>
      <p class="small muted">Each AC allows four paired apps. This app uses one, and Remove frees it.</p></section>
    <section class="panel"><h2>Sensibo humidity (optional)</h2><p class="small muted">Reads humidity from your pod using Sensibo's free API. This app never sends the pod a command.</p>
      <form id="sensibo" class="row"><label class="field grow"><span>API key from home.sensibo.com/me/api</span><input type="password" name="key" autocomplete="off" placeholder="${s.sensibo_connected?"Saved. Enter a new key to replace it":""}"></label><button class="primary" style="align-self:end">Save</button></form>
      ${s.sensibo_error?`<p class="small offline">${esc(s.sensibo_error)}</p>`:""}
      ${s.sensibo_connected?s.units.map(u=>`<label class="row between"><span>${esc(u.name)}</span><select style="width:170px" data-pod="${u.id}" aria-label="Sensibo pod for ${esc(u.name)}"><option value="">No pod</option>${pods.map(p=>`<option value="${esc(p.id)}" ${u.sensibo_pod_id===p.id?"selected":""}>${esc(p.room||p.id)}</option>`).join("")}</select></label>`).join(""):""}</section>
    <section class="panel"><h2>Tapo sensors (optional)</h2><p class="small muted">Reads temperature and humidity through your Tapo hub on your home network. A linked sensor replaces the AC's own room temperature.</p>
      <form id="tapo" class="stack"><label class="field"><span>Hub IP address</span><input type="text" name="host" value="${esc(s.tapo_host)}" inputmode="decimal" required></label>
      <div class="two"><label class="field"><span>Tapo email</span><input type="text" name="user" value="${esc(s.tapo_username)}" autocomplete="off" required></label><label class="field"><span>Tapo password</span><input type="password" name="pass" autocomplete="off" placeholder="${s.tapo_connected?"Saved":""}" ${s.tapo_connected?"":"required"}></label></div><div><button class="primary">Save Tapo sign-in</button></div></form>
      ${s.tapo_error?`<p class="small offline">${esc(s.tapo_error)}</p>`:""}
      ${s.tapo_connected?s.units.map(u=>`<label class="row between"><span>${esc(u.name)}</span><select style="width:170px" data-tapo="${u.id}" aria-label="Tapo sensor for ${esc(u.name)}"><option value="">No sensor</option>${tapos.map(p=>`<option value="${esc(p.id)}" ${u.tapo_device_id===p.id?"selected":""}>${esc(p.name)}</option>`).join("")}</select></label>`).join(""):""}</section>
    <section class="panel"><h2>Alerts</h2><form id="alerts" class="stack"><div class="two"><label class="field"><span>Humidity above (%)</span><input type="number" name="h" min="30" max="100" value="${s.humidity_alert}" required></label><label class="field"><span>On for more than (hours)</span><input type="number" name="l" min="1" max="72" value="${s.long_run_alert_hours}" required></label></div>
      <label class="field"><span>Phone notifications through ntfy (optional web address)</span><input type="text" name="n" value="${esc(s.ntfy_url)}" placeholder="https://ntfy.sh/your-private-topic"></label><div><button class="primary">Save alerts</button></div></form></section>`);
  const on = (id, fn) => document.getElementById(id).addEventListener("submit", attempt(async e => { e.preventDefault(); await fn(new FormData(e.target), e.target); }));
  on("rate", async f => { await api("/api/settings",{method:"PATCH",body:{rate_c_per_kwh:Number(f.get("rate"))}}); toast("Rate saved."); render(); });
  on("add", async f => { await api("/api/units",{method:"POST",body:{name:f.get("name"),host:f.get("host")}}); toast("AC added."); render(); });
  on("sensibo", async f => { if(!f.get("key")) return; await api("/api/settings",{method:"PATCH",body:{sensibo_api_key:f.get("key")}}); toast("Sensibo key saved."); render(); });
  on("tapo", async f => { const body={tapo_host:f.get("host"),tapo_username:f.get("user")}; if(f.get("pass")) body.tapo_password=f.get("pass"); await api("/api/settings",{method:"PATCH",body}); toast("Tapo sign-in saved."); render(); });
  on("alerts", async f => { await api("/api/settings",{method:"PATCH",body:{humidity_alert:Number(f.get("h")),long_run_alert_hours:Number(f.get("l")),ntfy_url:f.get("n")}}); toast("Alerts saved."); });
  on("scan", async f => {
    const box = document.getElementById("found"); box.innerHTML = `<p class="muted">Searching your network. This can take a minute.</p>`;
    const found = await api(`/api/discover?subnet=${encodeURIComponent(f.get("subnet"))}`,{method:"POST"});
    box.innerHTML = found.length ? found.map(x=>`<div class="row between"><span>${esc(x.host)}</span>${x.added?`<span class="muted small">Added</span>`:`<button class="text-btn" data-fill="${esc(x.host)}">Use this address</button>`}</div>`).join("") : `<p class="muted">No ACs found on this network. Check the network address, and that this server and the ACs can reach each other.</p>`;
    box.querySelectorAll("[data-fill]").forEach(b=>b.onclick=()=>{document.querySelector("#add [name=host]").value=b.dataset.fill;document.querySelector("#add [name=name]").focus();});
  });
  app.querySelectorAll("[data-name]").forEach(i=>i.onchange=attempt(async()=>{await api(`/api/units/${i.dataset.name}`,{method:"PATCH",body:{name:i.value}});toast("Name saved.");}));
  app.querySelectorAll("[data-pod]").forEach(i=>i.onchange=attempt(async()=>{await api(`/api/units/${i.dataset.pod}`,{method:"PATCH",body:{sensibo_pod_id:i.value}});toast("Pod saved.");}));
  app.querySelectorAll("[data-tapo]").forEach(i=>i.onchange=attempt(async()=>{await api(`/api/units/${i.dataset.tapo}`,{method:"PATCH",body:{tapo_device_id:i.value}});toast("Sensor saved.");}));
  app.querySelectorAll("[data-del]").forEach(b=>confirmButton("Remove",async()=>{await api(`/api/units/${b.dataset.del}`,{method:"DELETE"});render();})(b));
}

/* ---------- Sign in and routing ---------- */
function showLogin() {
  clearInterval(timerRef);
  document.querySelector("nav.tabs")?.remove();
  app.innerHTML = `<h1>Home Air</h1><form id="login" class="panel"><label class="field"><span>Password</span><input type="password" name="p" required autofocus autocomplete="current-password"></label><button class="primary">Sign in</button></form>`;
  document.getElementById("login").addEventListener("submit", attempt(async e => {
    e.preventDefault();
    await api("/api/login",{method:"POST",body:{password:new FormData(e.target).get("p")}});
    render();
  }));
}
function route() {
  const h = location.hash.slice(1) || "home";
  const m = h.match(/^room-(\d+)$/);
  return m ? {name:"room", id:Number(m[1])} : {name: ["stats","maintenance","costs","automate","setup"].includes(h) ? h : "home"};
}
const render = attempt(async () => {
  clearInterval(timerRef); resizeRef = null;
  const r = route();
  if (r.name === "room") await viewRoom(r.id);
  else if (r.name === "stats") await viewStats();
  else if (r.name === "maintenance") await viewMaintenance();
  else if (r.name === "costs") await viewCosts();
  else if (r.name === "automate") await viewAutomate();
  else if (r.name === "setup") await viewSetup();
  else await viewHome();
  window.scrollTo(0,0);
});
window.addEventListener("hashchange", render);
let resizeWait;
window.addEventListener("resize", () => { clearTimeout(resizeWait); resizeWait = setTimeout(() => resizeRef?.(), 150); });
if ("serviceWorker" in navigator && !window.demoFetch) navigator.serviceWorker.register("/sw.js").catch(() => {});
render();
