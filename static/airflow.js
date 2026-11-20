"use strict";
/* Animated AC shown from two angles, matching the direction buttons. The front view shows left and right, and the
   side view shows up and down. Fan speed sets how fast and how much air moves. Mode sets its colour and drift. */
const UD_ANGLES = [null, 6, 24, 46, 72];                       // degrees below horizontal, highest to lowest
const LR_ANGLES = [null, [-32,-32], [-32,0], [0,0], [0,32], [32,32], [-32,32], [20,-20]]; // left vane, right vane
const FAN_SPEED = [.62, .28, .46, .74, 1.1];                  // auto, quiet, low, medium, high
const FAN_RATE = [16, 6, 10, 19, 32];                        // new particles per second
const MODE_NAMES = ["auto", "cool", "heat", "fan", "dry"];
const MODE_LIFT = [-.04, -.14, .1, 0, -.08];                   // cool air sinks, warm air rises
const rad = d => d * Math.PI / 180;

function airflowDirections(state, t) {
  const auto3d = !!state.entrust;
  const swingUd = auto3d || !state.ud;
  const swingLr = auto3d || !state.lr;
  const rate = auto3d ? 1.5 : 1;
  const ud = swingUd ? 41 + 33 * Math.sin(t * .55 * rate) : UD_ANGLES[state.ud] ?? 41;
  const sweep = 30 * Math.sin(t * .4 * rate + 1);
  const lr = swingLr ? [sweep, sweep] : LR_ANGLES[state.lr] ?? [0, 0];
  return {ud, lr};
}

function createAirStage(canvas) {
  const ctx = canvas.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let state = {power: false}, W = 0, H = 0, parts = [], last = 0, t = 0, owedFront = 0, owedSide = 0;
  let colour = "#2470b8", ink = "#15313a", muted = "#4b6670", body = "#ffffff", edge = "#b9c8cd";
  const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const TOP = 16, UNIT_H = 46, TRAIL_SECONDS = .34, FLOOR_GAP = 26;
  const split = () => Math.round(W * .62);

  function size() {
    const r = canvas.getBoundingClientRect(), dpr = Math.min(devicePixelRatio || 1, 2);
    if (!r.width) return;
    W = r.width; H = r.height;
    canvas.width = W * dpr; canvas.height = H * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  const box = (x, y, w, h, r) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); };
  const front = () => { const pw = split(), w = pw * .8; return {x: (pw - w) / 2, w, slotX: (pw - w) / 2 + 9, slotW: w - 18, slotY: TOP + UNIT_H * .58, slotH: UNIT_H * .28}; };
  const side = () => ({wall: split() + 16, depth: 44, outX: split() + 16 + 40, outY: TOP + UNIT_H - 4});

  function backdrop() {
    const floor = H - FLOOR_GAP, s = side();
    ctx.strokeStyle = ink; ctx.globalAlpha = .16; ctx.lineWidth = 1; ctx.beginPath();
    ctx.moveTo(14, floor); ctx.lineTo(W - 14, floor);
    ctx.moveTo(s.wall, 10); ctx.lineTo(s.wall, floor);
    ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillStyle = muted; ctx.font = "12px Rubik, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText("Front view", split() / 2, H - 13);
    ctx.fillText("Side view", split() + (W - split()) / 2, H - 13);
  }

  function frontUnit(dir) {
    const u = front(), on = state.power;
    ctx.fillStyle = ink; ctx.globalAlpha = .1; box(u.x + 2, TOP + 4, u.w - 4, UNIT_H, 12); ctx.fill(); ctx.globalAlpha = 1;
    ctx.fillStyle = body; box(u.x, TOP, u.w, UNIT_H, 12); ctx.fill(); ctx.strokeStyle = edge; ctx.lineWidth = 1; ctx.stroke();
    ctx.fillStyle = on ? "#223c45" : "#c8d4d8"; box(u.slotX, u.slotY, u.slotW, u.slotH, 4); ctx.fill();
    if (on) {
      ctx.strokeStyle = "#dbe6e9"; ctx.lineWidth = 1.5;
      for (let i = 0; i < 14; i++) {
        const x = u.slotX + (i + .5) * u.slotW / 14, a = rad(i < 7 ? dir.lr[0] : dir.lr[1]), dx = Math.tan(a) * u.slotH * .34;
        ctx.beginPath(); ctx.moveTo(x - dx, u.slotY + 2); ctx.lineTo(x + dx, u.slotY + u.slotH - 2); ctx.stroke();
      }
    }
    ctx.fillStyle = on ? colour : "#a9bbc1"; ctx.beginPath(); ctx.arc(u.x + u.w - 14, TOP + 14, 3, 0, 7); ctx.fill();
    if (on && state.mode !== 3 && state.setpoint != null) {
      ctx.fillStyle = "#15313a"; ctx.font = "500 12px Rubik, sans-serif"; ctx.textAlign = "right"; ctx.textBaseline = "middle";
      ctx.fillText(`${Number(state.setpoint).toFixed(1)}°`, u.x + u.w - 23, TOP + 14);
    }
  }

  function sideUnit(dir) {
    const s = side(), on = state.power;
    ctx.fillStyle = body; ctx.beginPath(); ctx.roundRect(s.wall, TOP, s.depth, UNIT_H, [0, 14, 18, 0]); ctx.fill();
    ctx.strokeStyle = edge; ctx.lineWidth = 1; ctx.stroke();
    // The flap swings to match the up and down setting
    const a = rad(on ? dir.ud : 88), len = 15;
    ctx.strokeStyle = on ? "#223c45" : "#a9bbc1"; ctx.lineWidth = 3.5; ctx.lineCap = "round"; ctx.beginPath();
    ctx.moveTo(s.outX - 8, s.outY); ctx.lineTo(s.outX - 8 + Math.cos(a) * len, s.outY + Math.sin(a) * len); ctx.stroke();
  }

  function pxSpeed() { return 42 + 215 * (FAN_SPEED[state.fan] ?? .62); }
  function addFront(dir) {
    const u = front(), which = Math.random() < .5 ? 0 : 1, half = u.slotW / 2;
    const a = rad(dir.lr[which] * 1.15 + (Math.random() - .5) * 7), v = pxSpeed() * (.85 + Math.random() * .3);
    parts.push({x: u.slotX + which * half + Math.random() * half, y: TOP + UNIT_H + 2, vx: Math.sin(a) * v, vy: Math.cos(a) * v, pane: 0, life: 0, seed: Math.random() * 6.3, trail: []});
  }
  function addSide(dir) {
    const s = side(), a = rad(dir.ud + (Math.random() - .5) * 7), v = pxSpeed() * .78 * (.85 + Math.random() * .3);
    parts.push({x: s.outX - 2 + Math.cos(a) * 12, y: s.outY + Math.sin(a) * 12 + (Math.random() - .5) * 4, vx: Math.cos(a) * v, vy: Math.sin(a) * v, pane: 1, life: 0, seed: Math.random() * 6.3, trail: []});
  }

  function air(dt, dir) {
    if (!state.power) { parts = []; owedFront = owedSide = 0; return; }
    const rate = (FAN_RATE[state.fan] ?? 11) * (state.fan ? 1 : 1 + .3 * Math.sin(t * .8));
    owedFront += rate * dt; owedSide += rate * .55 * dt;
    while (owedFront >= 1 && parts.length < 110) { addFront(dir); owedFront--; }
    while (owedSide >= 1 && parts.length < 110) { addSide(dir); owedSide--; }
    const drift = -(MODE_LIFT[state.mode] ?? 0) * 170, floor = H - FLOOR_GAP, mid = split();
    ctx.lineCap = "round"; ctx.strokeStyle = colour;
    parts = parts.filter(p => {
      p.life += dt; p.vy += drift * dt;
      p.x += p.vx * dt; p.y += p.vy * dt;
      const wobble = Math.sin(p.life * 6 + p.seed) * 2.4 * Math.min(1, p.life * 2);
      const n = p.pane ? -p.vy : p.vy, m = p.pane ? p.vx : p.vx;
      const len = Math.hypot(n, m) || 1;
      p.trail.push([p.x + wobble * (p.vy / len), p.y - wobble * (p.vx / len), p.life]);
      while (p.trail.length > 1 && p.life - p.trail[0][2] > TRAIL_SECONDS) p.trail.shift();
      const minX = p.pane ? mid + 4 : 6, maxX = p.pane ? W - 6 : mid - 4;
      const margin = Math.min(p.y < floor ? floor - p.y : 0, p.x - minX, maxX - p.x);
      const fade = Math.min(1, p.life * 5) * Math.max(0, Math.min(1, margin / 34));
      for (let i = 1; i < p.trail.length; i++) {
        const a = p.trail[i - 1], b = p.trail[i], k = i / p.trail.length;
        ctx.globalAlpha = .72 * fade * k; ctx.lineWidth = 1.2 + 2 * k;
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      }
      return margin > 0 && p.life < 4;
    });
    ctx.globalAlpha = 1;
  }

  function stillFlow(dir) {
    if (!state.power) return;
    const u = front(), s = side(), reach = 50 + 90 * (FAN_SPEED[state.fan] ?? .62), floor = H - FLOOR_GAP;
    ctx.strokeStyle = colour; ctx.lineCap = "round"; ctx.lineWidth = 2.5; ctx.globalAlpha = .75;
    const ray = (x, y, dx, dy) => { const k = Math.min(1, (floor - 8 - y) / Math.max(1, dy)); ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + dx * k, y + dy * k); ctx.stroke(); };
    [0, 1].forEach(w => [.2, .5, .8].forEach(o => { const a = rad(dir.lr[w] * 1.15); ray(u.slotX + (w + o) * u.slotW / 2, TOP + UNIT_H + 3, Math.sin(a) * reach, Math.cos(a) * reach); }));
    [0, 1, 2].forEach(i => { const a = rad(dir.ud + (i - 1) * 4), r = Math.min(reach, W - s.outX - 6) ; ray(s.outX + Math.cos(a) * 10, s.outY + Math.sin(a) * 10, Math.cos(a) * r, Math.sin(a) * r); });
    ctx.globalAlpha = 1;
  }

  function frame(now) {
    if (!canvas.isConnected) return;
    if (!W) size();
    const dt = Math.min(.05, (now - last) / 1000 || 0); last = now; t += dt;
    if (W) {
      const dir = airflowDirections(state, t);
      ctx.clearRect(0, 0, W, H);
      backdrop();
      if (still) stillFlow(dir); else air(dt, dir);
      frontUnit(dir); sideUnit(dir);
    }
    if (!still) requestAnimationFrame(frame);
  }

  new ResizeObserver(() => { size(); if (still) frame(performance.now()); }).observe(canvas);
  if (!still) requestAnimationFrame(frame);
  return {
    set(next) {
      state = next;
      colour = css(`--${MODE_NAMES[next.mode] || "fan"}`) || colour;
      ink = css("--ink") || ink; muted = css("--muted") || muted;
      const dark = css("color-scheme").includes("dark");
      body = dark ? "#dfe9ec" : "#ffffff"; edge = dark ? "#8fa3aa" : "#b9c8cd";
      if (still) frame(performance.now());
    },
    count: () => parts.length,
  };
}
