// Browser-only stand-in for the server, used by the published demo page.
window.demoFetch = async (path, init = {}) => {
  const S = window.SNAP, method = init.method || "GET", body = init.body ? JSON.parse(init.body) : null;
  const url = new URL(path, "https://demo.local"), p = url.pathname;
  const ok = data => ({ ok: true, status: 200, json: async () => data });
  const unit = id => S.dashboard.units.find(u => u.id === Number(id));
  let m;
  if (p === "/api/dashboard") return ok(S.dashboard);
  if ((m = p.match(/^\/api\/units\/(\d+)\/state$/))) {
    await new Promise(r => setTimeout(r, 500));
    const u = unit(m[1]);
    u.state = { ...u.state, ...body };
    const h = S.history[`${u.id}:hour`];
    const text = !u.state.power ? "Set to off" : `Set to ${["Auto","Cool","Heat","Fan","Dry"][u.state.mode]} ${u.state.setpoint}°`;
    for (const r of ["hour","day","week","month"]) S.history[`${u.id}:${r}`].events.unshift({ ts: Math.floor(Date.now()/1000), source: "you", text });
    return ok(u.state);
  }
  if ((m = p.match(/^\/api\/units\/(\d+)\/history$/))) return ok(S.history[`${m[1]}:${url.searchParams.get("range")}`]);
  if ((m = p.match(/^\/api\/units\/(\d+)\/timer$/))) {
    const u = unit(m[1]);
    if (method === "DELETE") { u.timer = null; return ok({}); }
    const at = Math.floor(Date.now()/1000) + body.minutes*60;
    u.timer = { at, action: body.action };
    return ok({ at });
  }
  if (p === "/api/costs") {
    const key = url.searchParams.get("month") || S.current;
    return ok(S.costs[key] || { ...S.costs[S.current], month: key, days: [], total: 0, kwh: 0, projected: null, previous_total: 0 });
  }
  if (p === "/api/stats") return ok(S.stats[url.searchParams.get("range")]);
  if (p === "/api/tapo/sensors") return ok(S.tapo);
  if (p === "/api/maintenance" && method === "GET") return ok(S.maintenance);
  if ((m = p.match(/^\/api\/maintenance\/(\d+)\/done$/))) {
    const t = S.maintenance.tasks.find(x => x.id === Number(m[1])), ts = Math.floor(Date.now()/1000);
    Object.assign(t, { last_done_ts: ts, state: "ok", days_left: t.interval_days, hours_left: t.interval_run_hours });
    S.maintenance.log.unshift({ ts, unit_name: t.unit, name: t.name, note: body.note });
    S.dashboard.alerts = S.dashboard.alerts.filter(a => a.kind !== `care-${t.id}`);
    S.dashboard.maintenance.due = S.maintenance.tasks.filter(x => x.state === "due").length;
    return ok({});
  }
  if (p === "/api/automations") return ok(S.automations);
  if (p === "/api/schedules" && method === "POST") { S.automations.schedules.push({ id: Date.now(), enabled: 1, ...body }); return ok({}); }
  if (p === "/api/rules" && method === "POST") { S.automations.rules.push({ id: Date.now(), enabled: 1, ...body }); return ok({}); }
  if ((m = p.match(/^\/api\/(schedules|rules)\/(\d+)$/))) {
    const list = S.automations[m[1]];
    if (method === "DELETE") S.automations[m[1]] = list.filter(x => x.id !== Number(m[2]));
    else list.find(x => x.id === Number(m[2])).enabled = url.searchParams.get("enabled") === "true" ? 1 : 0;
    return ok({});
  }
  if (p === "/api/settings") {
    if (method === "PATCH") { if (body.rate_c_per_kwh) { S.settings.rate_c_per_kwh = body.rate_c_per_kwh; S.settings.rate_is_example = false; S.dashboard.rate_is_example = false; } return ok({}); }
    return ok(S.settings);
  }
  if (p === "/api/sensibo/pods") return ok(S.pods);
  if (p === "/api/discover") return ok(S.settings.units.map(u => ({ host: "192.168.4." + (40 + u.id), added: true })));
  if (p.startsWith("/api/units") && method === "PATCH") {
    const id = Number(p.split("/")[3]);
    Object.assign(S.automations.units.find(u => u.id === id), body);
    return ok({});
  }
  return { ok: false, status: 400, json: async () => ({ detail: "Adding and removing ACs is off in this demo." }) };
};
