// Autonomie : règles (éditeur, simulation), journal des décisions, présence ; notifications Telegram ; habitudes.
import { html, useState, useEffect, useRef, t, api, errMsg, store, useStore, Icon, Modal, Field, Alert, fmtDate, fmtTime, ago, toast, copy, getLang } from "./core.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}
const DEVICE_TRIGGERS = ["device.new", "device.reachable", "device.unreachable", "device.unusual", "traffic.spike", "traffic.night_upload"];
const PERSON_TRIGGERS = ["presence.arrive", "presence.leave"];
const SENSOR_TRIGGERS = ["sensor.on", "sensor.off"];
const TRIGGERS = ["device.new", "device.reachable", "device.unreachable", "device.unusual", "traffic.spike", "traffic.night_upload",
  "home.offline", "network.alert", "presence.arrive", "presence.leave", "presence.empty", "presence.first",
  "network.outage", "network.restored", "network.slow", "system.health", "backup.failed",
  "energy.idle", "energy.away_on", "vacation.on", "vacation.off",
  "sensor.on", "sensor.off", "sensor.offline", "sensor.discovered", "schedule"];
const CONDS = ["nobody_home", "someone_home", "person_home", "person_away", "time_between", "device_trust",
  "sensor_on", "sensor_off", "sensor_above", "sensor_below"];
const ACTS = ["notify", "block_device", "isolate_device", "tuya_set", "scene", "ha_service", "checkup"];
const MODES = ["observe", "notify", "confirm", "auto"];
const STATUS_PILL = { observed: "", notified: "info", pending: "warn", running: "info", done: "ok", partial: "warn", failed: "crit",
  refused: "", expired: "", undone: "", undoing: "info" };
const DAYS = [0, 1, 2, 3, 4, 5, 6];

// ------------------------------------------------------------------ données de référence pour l'éditeur
let refs = null;
async function loadRefs() {
  const [dev, pres, sc, tu, ha, sens] = await Promise.all([
    api("devices").catch(() => ({ devices: [] })), api("auto/presence").catch(() => ({ persons: [] })),
    api("home/scenes").catch(() => []), api("home/tuya").catch(() => ({ devices: [] })), api("home/ha/states").catch(() => ({ entities: [] })),
    api("sensors").catch(() => ({ devices: [] }))]);
  refs = { devices: (dev.devices || dev).slice().sort((a, b) => a.name.localeCompare(b.name)), persons: pres.persons, scenes: sc,
    tuya: tu.devices || [], ha: ha.entities || [],
    sensors: (sens.devices || []).flatMap(d => d.sensors.map(x => ({ ...x, label: `${d.display_name} · ${x.display_name}` }))) };
  return refs;
}
const devName = mac => refs?.devices.find(d => d.mac === mac)?.name || mac;
const personName = id => refs?.persons.find(p => p.id === id)?.name || "?";
const sensorName = id => refs?.sensors.find(x => x.id === id)?.label || id;

// ------------------------------------------------------------------ résumé lisible d'une règle
export function ruleSummary(r) {
  const tr = r.trigger;
  let s = tr.type === "schedule"
    ? t("auto.sum.schedule", { time: tr.time, days: tr.days.length === 7 ? t("auto.everyday") : tr.days.map(d => t("auto.day." + d)).join(", ") })
    : t("auto.trig." + tr.type);
  if (tr.device) s += " — " + devName(tr.device);
  if (tr.person) s += " — " + personName(tr.person);
  if (tr.sensor) s += " — " + sensorName(tr.sensor);
  if (tr.for_minutes) s += " " + t("auto.for_minutes_sum", { n: tr.for_minutes });
  if (tr.trust) s += " — " + t("dev.trust." + tr.trust);
  const c = r.conditions.map(c => c.kind === "time_between" ? t("auto.cond.time_between_v", c)
    : c.kind.startsWith("person_") ? t("auto.cond." + c.kind + "_v", { name: personName(c.person) })
    : c.kind === "device_trust" ? t("auto.cond.device_trust_v", { trust: t("dev.trust." + c.trust) })
    : c.kind.startsWith("sensor_") ? t("auto.cond." + c.kind + "_v", { name: sensorName(c.sensor), value: c.value }) : t("auto.cond." + c.kind));
  const a = r.actions.map(a => actLabel(a));
  return { when: s, if: c, then: a };
}
function actLabel(a) {
  if (a.kind === "tuya_set") { const d = refs?.tuya.find(x => x.id === a.id); return t(a.value ? "auto.act.tuya_on" : "auto.act.tuya_off", { name: d?.name || a.id }); }
  if (a.kind === "scene") return t("auto.act.scene", { name: refs?.scenes.find(s => s.id === a.id)?.name || "?" });
  if (a.kind === "ha_service") return t("auto.act.ha_" + a.service, { name: a.entity_id });
  if (a.kind === "notify") return a.text ? `${t("auto.act.notify")} « ${a.text} »` : t("auto.act.notify");
  return t("auto.act." + a.kind, { name: t("auto.the_device") });
}

// ------------------------------------------------------------------ éditeur de règle
const EMPTY = { name: "", enabled: true, trigger: { type: "device.new" }, conditions: [], actions: [{ kind: "notify" }], autonomy: "notify", recipients: "admins", cooldown: 600 };

function RuleEditor({ rule, onClose, onSaved }) {
  const [r, setR] = useState(() => JSON.parse(JSON.stringify(rule || EMPTY)));
  const [err, setErr] = useState("");
  const [sim, setSim] = useState(null);
  const [ready, setReady] = useState(!!refs);
  useEffect(() => { loadRefs().then(() => setReady(true)); }, []);
  if (!ready) return html`<${Modal} title="…" onClose=${onClose}><div class="faint">…</div><//>`;
  const set = patch => { setR({ ...r, ...patch }); setSim(null); };
  const tr = r.trigger, devTrig = DEVICE_TRIGGERS.includes(tr.type);
  const setTrig = patch => set({ trigger: { ...tr, ...patch } });
  const upd = (key, i, patch) => set({ [key]: r[key].map((x, j) => j === i ? { ...x, ...patch } : x) });
  const del = (key, i) => set({ [key]: r[key].filter((_, j) => j !== i) });
  const persons = refs.persons, firstP = persons[0]?.id;
  const binSensors = refs.sensors.filter(x => x.kind === "binary"), numSensors = refs.sensors.filter(x => x.kind === "number");
  function newCond(kind) {
    return kind === "time_between" ? { kind, from: "22:00", to: "07:00" } : kind.startsWith("person_") ? { kind, person: firstP }
      : kind === "device_trust" ? { kind, trust: "unknown" }
      : kind === "sensor_on" || kind === "sensor_off" ? { kind, sensor: binSensors[0]?.id }
      : kind === "sensor_above" || kind === "sensor_below" ? { kind, sensor: numSensors[0]?.id, value: 0 } : { kind };
  }
  function newAct(kind) {
    const tu = refs.tuya[0];
    return kind === "tuya_set" ? { kind, id: tu?.id, dp: Object.keys(tu?.switches || { 1: 0 })[0], value: false }
      : kind === "scene" ? { kind, id: refs.scenes[0]?.id } : kind === "ha_service" ? { kind, entity_id: refs.ha[0]?.entity_id || "", service: "turn_off" }
      : { kind, ...(kind === "notify" ? { text: "" } : {}) };
  }
  const actsOk = kind => !["block_device", "isolate_device"].includes(kind) || devTrig;
  const acts = ACTS.filter(k => actsOk(k) && (k !== "tuya_set" || refs.tuya.length) && (k !== "scene" || refs.scenes.length) && (k !== "ha_service" || refs.ha.length));
  async function save() {
    setErr("");
    try {
      await api(rule?.id ? `auto/rules/${rule.id}` : "auto/rules", { method: rule?.id ? "PUT" : "POST", body: r });
      toast(t("common.saved")); onSaved();
    } catch (e) { if (e.message !== "cancelled") setErr(errMsg(e)); }
  }
  async function simulate() {
    setErr("");
    try { setSim(await api("auto/simulate", { method: "POST", body: { rule: r, days: 7 } })); }
    catch (e) { setErr(errMsg(e)); }
  }
  async function remove() {
    if (!confirm(t("auto.delete_confirm", { name: rule.name }))) return;
    if (await act(() => api(`auto/rules/${rule.id}`, { method: "DELETE" }))) onSaved();
  }
  const sel = (value, onChange, options, label) => html`<select value=${value} aria-label=${label} onChange=${e => onChange(e.target.value)}>${options}</select>`;
  return html`<${Modal} title=${rule?.id ? t("auto.edit") : t("auto.new")} onClose=${onClose}>
    <div class="ruleedit">
    <${Alert}>${err}<//>
    <${Field} label=${t("auto.name")}><input value=${r.name} maxlength="80" placeholder=${t("auto.name_ph")} onInput=${e => set({ name: e.target.value })} /><//>

    <h3 class="rh">${t("auto.when")}</h3>
    ${sel(tr.type, v => setTrig({ type: v, device: undefined, person: undefined, trust: undefined, sensor: undefined, for_minutes: undefined, ...(v === "schedule" ? { time: "23:00", days: DAYS } : {}) }),
      TRIGGERS.map(x => html`<option value=${x}>${t("auto.trig." + x)}</option>`), t("auto.when"))}
    ${devTrig ? html`<div class="row wrap" style="margin-top:8px">
      ${sel(tr.device || "", v => setTrig({ device: v || undefined }), [html`<option value="">${t("auto.any_device")}</option>`, ...refs.devices.map(d => html`<option value=${d.mac}>${d.name}</option>`)], t("auto.device"))}
      ${!tr.device ? sel(tr.trust || "", v => setTrig({ trust: v || undefined }), [html`<option value="">${t("auto.any_trust")}</option>`, ...["unknown", "known", "blocked"].map(x => html`<option value=${x}>${t("dev.trust." + x)}</option>`)], t("auto.trust")) : null}</div>` : null}
    ${PERSON_TRIGGERS.includes(tr.type) && persons.length ? html`<div style="margin-top:8px">${sel(tr.person || "", v => setTrig({ person: v || undefined }),
      [html`<option value="">${t("auto.anyone")}</option>`, ...persons.map(p => html`<option value=${p.id}>${p.name}</option>`)], t("auto.person"))}</div>` : null}
    ${SENSOR_TRIGGERS.includes(tr.type) && binSensors.length ? html`<div style="margin-top:8px">${sel(tr.sensor || "", v => setTrig({ sensor: v || undefined }),
      [html`<option value="">${t("auto.any_sensor")}</option>`, ...binSensors.map(x => html`<option value=${x.id}>${x.label}</option>`)], t("auto.sensor"))}
      <label class="row small" style="gap:8px;margin-top:8px">${t(tr.type === "sensor.off" ? "auto.for_off" : "auto.for_on")}
        <input type="number" min="0" max="240" style="width:80px" value=${tr.for_minutes || 0}
          onInput=${e => setTrig({ for_minutes: Math.max(0, Math.min(240, parseInt(e.target.value) || 0)) || undefined })} /> min</label>
      <p class="small faint" style="margin:4px 0 0">${t("auto.for_help")}</p></div>` : null}
    ${tr.type === "schedule" ? html`<div class="row wrap" style="margin-top:8px"><input type="time" value=${tr.time} style="max-width:130px" onInput=${e => setTrig({ time: e.target.value })} />
      <div class="days">${DAYS.map(d => html`<button class=${tr.days.includes(d) ? "on" : ""} aria-pressed=${tr.days.includes(d)}
        onClick=${() => setTrig({ days: tr.days.includes(d) ? tr.days.filter(x => x !== d) : [...tr.days, d].sort() })}>${t("auto.day." + d)}</button>`)}</div></div>` : null}

    <h3 class="rh">${t("auto.if")} <span class="faint small">${t("auto.optional")}</span></h3>
    ${r.conditions.map((c, i) => html`<div class="row wrap ritem">
      ${sel(c.kind, v => upd("conditions", i, newCond(v)), CONDS.filter(k => (!k.startsWith("person_") || persons.length)
        && (!["sensor_on", "sensor_off"].includes(k) || binSensors.length) && (!["sensor_above", "sensor_below"].includes(k) || numSensors.length)).map(k => html`<option value=${k}>${t("auto.cond." + k)}</option>`), t("auto.if"))}
      ${c.kind.startsWith("person_") ? sel(c.person, v => upd("conditions", i, { person: v }), persons.map(p => html`<option value=${p.id}>${p.name}</option>`), t("auto.person")) : null}
      ${c.kind === "time_between" ? html`<input type="time" value=${c.from} onInput=${e => upd("conditions", i, { from: e.target.value })} /><span>→</span><input type="time" value=${c.to} onInput=${e => upd("conditions", i, { to: e.target.value })} />` : null}
      ${c.kind === "sensor_on" || c.kind === "sensor_off" ? sel(c.sensor, v => upd("conditions", i, { sensor: v }), binSensors.map(x => html`<option value=${x.id}>${x.label}</option>`), t("auto.sensor")) : null}
      ${c.kind === "sensor_above" || c.kind === "sensor_below" ? html`${sel(c.sensor, v => upd("conditions", i, { sensor: v }), numSensors.map(x => html`<option value=${x.id}>${x.label}${x.unit ? ` (${x.unit})` : ""}</option>`), t("auto.sensor"))}
        <input type="number" step="any" style="max-width:110px" value=${c.value} onInput=${e => upd("conditions", i, { value: e.target.value === "" ? "" : +e.target.value })} />` : null}
      ${c.kind === "device_trust" ? sel(c.trust, v => upd("conditions", i, { trust: v }), ["unknown", "known", "blocked"].map(x => html`<option value=${x}>${t("dev.trust." + x)}</option>`), t("auto.trust")) : null}
      <span class="spacer"></span><button class="btn small ghost" aria-label=${t("common.remove")} onClick=${() => del("conditions", i)}>✕</button></div>`)}
    ${(r.conditions.some(c => ["nobody_home", "someone_home"].includes(c.kind) || c.kind.startsWith("person_")) && !persons.some(p => p.macs?.length)) ? html`<p class="small warn-ink">${t("auto.no_persons_warn")}</p>` : null}
    <button class="btn small" onClick=${() => set({ conditions: [...r.conditions, newCond("nobody_home")] })}><${Icon} name="plus" />${t("auto.add_cond")}</button>

    <h3 class="rh">${t("auto.then")}</h3>
    ${r.actions.map((a, i) => html`<div class="row wrap ritem">
      ${sel(a.kind, v => upd("actions", i, newAct(v)), acts.map(k => html`<option value=${k}>${t("auto.actk." + k)}</option>`), t("auto.then"))}
      ${a.kind === "notify" ? html`<input placeholder=${t("auto.notify_ph")} maxlength="300" value=${a.text || ""} onInput=${e => upd("actions", i, { text: e.target.value })} />` : null}
      ${a.kind === "tuya_set" ? html`${sel(a.id, v => { const d = refs.tuya.find(x => x.id === v); upd("actions", i, { id: v, dp: Object.keys(d?.switches || { 1: 0 })[0] }); }, refs.tuya.map(d => html`<option value=${d.id}>${d.name}</option>`), "Tuya")}
        ${Object.keys(refs.tuya.find(x => x.id === a.id)?.switches || {}).length > 1 ? sel(a.dp, v => upd("actions", i, { dp: v }), Object.keys(refs.tuya.find(x => x.id === a.id).switches).map((dp, k) => html`<option value=${dp}>${t("home.channel", { n: k + 1 })}</option>`), "dp") : null}
        <div class="seg">${[true, false].map(v => html`<button class=${a.value === v ? "on" : ""} onClick=${() => upd("actions", i, { value: v })}>${t(v ? "home.on" : "home.off")}</button>`)}</div>` : null}
      ${a.kind === "scene" ? sel(a.id, v => upd("actions", i, { id: v }), refs.scenes.map(s => html`<option value=${s.id}>${s.name}</option>`), t("home.scenes")) : null}
      ${a.kind === "ha_service" ? html`${sel(a.entity_id, v => upd("actions", i, { entity_id: v }), refs.ha.map(e => html`<option value=${e.entity_id}>${e.attributes?.friendly_name || e.entity_id}</option>`), "HA")}
        ${sel(a.service, v => upd("actions", i, { service: v }), ["turn_on", "turn_off", "toggle"].map(s => html`<option value=${s}>${t("home.ha_" + s)}</option>`), "service")}` : null}
      <span class="spacer"></span><button class="btn small ghost" aria-label=${t("common.remove")} onClick=${() => del("actions", i)}>✕</button></div>`)}
    <button class="btn small" onClick=${() => set({ actions: [...r.actions, newAct(acts.includes("block_device") ? "block_device" : "notify")] })}><${Icon} name="plus" />${t("auto.add_act")}</button>

    <h3 class="rh">${t("auto.autonomy")}</h3>
    <div class="modes">${MODES.map(m => html`<button class="mode ${r.autonomy === m ? "on" : ""}" aria-pressed=${r.autonomy === m} onClick=${() => set({ autonomy: m })}>
      <b>${t("auto.mode." + m)}</b><span class="small muted">${t("auto.mode_help." + m)}</span></button>`)}</div>
    <div class="row wrap" style="margin-top:10px;gap:14px">
      <label class="small row" style="gap:6px">${t("auto.recipients")} ${sel(r.recipients, v => set({ recipients: v }), ["admins", "all"].map(x => html`<option value=${x}>${t("auto.rcpt." + x)}</option>`), t("auto.recipients"))}</label>
      <label class="small row" style="gap:6px">${t("auto.cooldown")} <input type="number" min="0" max="10080" style="width:90px" value=${Math.round(r.cooldown / 60)} onInput=${e => set({ cooldown: Math.max(0, +e.target.value) * 60 })} /> min</label>
    </div>

    ${sim ? html`<div class="sim"><b>${t("auto.sim_result", { n: sim.count, days: sim.days })}</b>
      ${sim.hits.length ? html`<ul class="plain small">${sim.hits.slice(0, 12).map(h => html`<li class="row"><span class="mono faint">${fmtDate(h.ts)}</span><span>${h.text}</span></li>`)}</ul>` : html`<p class="small muted">${t("auto.sim_none")}</p>`}
      ${sim.count > 12 ? html`<p class="small faint">${t("auto.sim_more", { n: sim.count - 12 })}</p>` : null}</div>` : null}
    </div>
    <div class="row wrap" style="margin-top:16px">
      ${rule?.id ? html`<button class="btn danger" onClick=${remove}>${t("common.delete")}</button>` : null}
      <button class="btn" onClick=${simulate}>${t("auto.simulate")}</button><span class="spacer"></span>
      <button class="btn ghost" onClick=${onClose}>${t("sudo.cancel")}</button>
      <button class="btn primary" disabled=${!r.name.trim() || !r.actions.length} onClick=${save}>${t("common.save")}</button></div>
  <//>`;
}

// ------------------------------------------------------------------ liste des règles
function Rules() {
  const [rules, setRules] = useState(null);
  const [edit, setEdit] = useState(null);
  const [tgOk, setTgOk] = useState(true);
  useEffect(() => { api("auto/telegram").then(r => setTgOk(r.configured && r.state?.status !== "error")).catch(() => {}); }, []);
  const load = () => Promise.all([api("auto/rules"), refs ? null : loadRefs()]).then(([r]) => setRules(r.rules)).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); }, []);
  async function patch(r, body) {
    const x = await act(() => api(`auto/rules/${r.id}`, { method: "PATCH", body }));
    if (x) setRules(rs => rs.map(y => y.id === r.id ? x : y));
  }
  if (!rules) return html`<div class="faint">…</div>`;
  return html`<div>
    <div class="row" style="margin-bottom:10px"><p class="muted small" style="margin:0">${t("auto.rules_help")}</p><span class="spacer"></span>
      <button class="btn small primary" onClick=${() => setEdit({})}><${Icon} name="plus" />${t("auto.new")}</button></div>
    ${!tgOk ? html`<div class="alert info" style="margin-bottom:12px">${t("auto.tg_missing")} <a href="#/settings/notify">${t("auto.tg_setup")}</a></div>` : null}
    <div class="stack">${rules.map(r => { const s = ruleSummary(r); return html`<div class="card rule ${r.enabled ? "" : "off"}" key=${r.id}>
      <div class="rulerow">
        <button class="switch ${r.enabled ? "on" : ""}" role="switch" aria-checked=${r.enabled} aria-label=${r.name} onClick=${() => patch(r, { enabled: !r.enabled })}><span></span></button>
        <div style="min-width:0"><div class="rname">${r.name}</div>
          <div class="small rsum"><span class="kw">${t("auto.when")}</span>${" " + s.when + " "}${s.if.length ? html`<span class="kw">${t("auto.if")}</span>${" " + s.if.join(` ${t("auto.and")} `) + " "}` : null}<span class="kw">${t("auto.then")}</span>${" " + s.then.join(", ")}</div>
          <div class="small faint">${r.last_fired ? t("auto.fired", { n: r.fired, when: ago(r.last_fired) }) : t("auto.never_fired")}</div></div>
        <div class="rside"><select class="small" value=${r.autonomy} aria-label=${t("auto.autonomy")} onChange=${e => patch(r, { autonomy: e.target.value })}>
          ${MODES.map(m => html`<option value=${m}>${t("auto.mode." + m)}</option>`)}</select>
          <button class="btn small ghost" onClick=${() => setEdit(r)}><${Icon} name="edit" />${t("common.edit")}</button></div>
      </div></div>`; })}</div>
    ${edit ? html`<${RuleEditor} rule=${edit.id ? edit : null} onClose=${() => setEdit(null)} onSaved=${() => { setEdit(null); load(); }} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ journal des décisions
function Journal() {
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState("");
  const last = useStore(s => s.events.find(e => e.type === "auto.decision")?.id);
  const load = () => api("auto/decisions" + (filter ? "?status=" + filter : "")).then(setData).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); }, [filter, last]);
  async function decide(d, answer) {
    const r = await act(() => api(`auto/decisions/${d.id}`, { method: "POST", body: { answer } }));
    if (r) { toast(t("auto.status." + r.status)); load(); }
  }
  if (!data) return html`<div class="faint">…</div>`;
  return html`<div>
    <div class="row" style="margin-bottom:10px"><div class="seg">${[["", "act.all"], ["pending", "auto.f_pending"], ["done,partial,failed,undone", "auto.f_acted"], ["observed", "auto.f_observed"]].map(([v, k]) =>
      html`<button class=${filter === v ? "on" : ""} aria-pressed=${filter === v} onClick=${() => setFilter(v)}>${t(k)}${v === "pending" && data.pending ? ` (${data.pending})` : ""}</button>`)}</div></div>
    <div class="card">${!data.decisions.length ? html`<div class="empty">${t("auto.journal_empty")}</div>` : html`<ul class="findings">${data.decisions.map(d => html`<li class="finding decision" key=${d.id}>
      <span class="dot ${d.status === "pending" ? "warn" : d.status === "failed" ? "crit" : ["done", "partial"].includes(d.status) ? "ok" : ""}"></span>
      <div class="fbody"><div class="row wrap" style="gap:8px"><b>${d.rule}</b><span class="pill ${STATUS_PILL[d.status]}">${t("auto.status." + d.status)}</span>
          <span class="pill">${t("auto.mode." + d.autonomy)}</span><span class="spacer"></span><span class="small faint" title=${fmtDate(d.ts)}>${ago(d.ts)}</span></div>
        <div class="small">${d.what}${d.device ? html` · <a href="#/devices/${d.device}">${t("net.open_device")}</a>` : null}</div>
        ${d.actions.length ? html`<div class="small muted">${t(d.status === "observed" ? "auto.would" : d.status === "pending" || d.status === "notified" ? "auto.proposes" : "auto.did")} ${d.actions.join(", ")}</div>` : null}
        ${d.results && Object.values(d.results).some(x => x !== "ok" && x !== "already" && typeof x === "string") ? html`<div class="small crit-ink">${Object.values(d.results).filter(x => x !== "ok" && x !== "already" && typeof x === "string").join(" · ")}</div>` : null}
        ${d.decided_by && d.decided_by !== "auto" ? html`<div class="small faint">${t("auto.decided_by", { who: d.decided_by, when: fmtDate(d.decided_at) })}</div>` : null}
        ${d.status === "pending" ? html`<div class="fixrow row" style="gap:8px"><button class="btn small primary" onClick=${() => decide(d, "ok")}>${t("tg.btn_ok")}</button>
          <button class="btn small" onClick=${() => decide(d, "no")}>${t("tg.btn_no")}</button>
          <span class="small faint">${t("auto.expires", { when: fmtTime(d.expires) })}</span></div>` : null}
        ${d.can_undo ? html`<div class="fixrow"><button class="btn small" onClick=${() => decide(d, "undo")}>↩ ${t("tg.btn_undo")}</button>
          <span class="small faint"> ${t("auto.undo_until", { when: fmtTime(d.expires) })}</span></div>` : null}
      </div></li>`)}</ul>`}</div></div>`;
}

// ------------------------------------------------------------------ présence
function PersonEditor({ person, onClose, onSaved }) {
  const [name, setName] = useState(person?.name || "");
  const [macs, setMacs] = useState(person?.macs || []);
  const [devs, setDevs] = useState(null);
  const [q, setQ] = useState("");
  useEffect(() => { api("devices").then(r => setDevs((r.devices || r).slice().sort((a, b) =>
    (b.host_type === "smartphone") - (a.host_type === "smartphone") || a.name.localeCompare(b.name)))); }, []);
  async function save() {
    const r = await act(() => api(person ? `auto/persons/${person.id}` : "auto/persons", { method: person ? "PUT" : "POST", body: { name, macs } }), t("common.saved"));
    if (r) onSaved();
  }
  async function remove() {
    if (!confirm(t("auto.person_delete", { name: person.name }))) return;
    if (await act(() => api(`auto/persons/${person.id}`, { method: "DELETE" }))) onSaved();
  }
  const list = (devs || []).filter(d => !q || d.name.toLowerCase().includes(q.toLowerCase()) || macs.includes(d.mac));
  return html`<${Modal} title=${person ? person.name : t("auto.person_new")} onClose=${onClose}>
    <${Field} label=${t("auto.person_name")}><input value=${name} maxlength="40" onInput=${e => setName(e.target.value)} /><//>
    <p class="small muted">${t("auto.person_help")}</p>
    <input placeholder=${t("auto.search")} value=${q} onInput=${e => setQ(e.target.value)} style="margin-bottom:8px" />
    <div class="picklist">${!devs ? html`<div class="faint">…</div>` : list.map(d => html`<label class="row small" key=${d.mac}>
      <input type="checkbox" checked=${macs.includes(d.mac)} onChange=${e => setMacs(e.target.checked ? [...macs, d.mac] : macs.filter(m => m !== d.mac))} />
      <span class="dot ${d.active ? "ok" : ""}"></span><span>${d.name}</span><span class="faint">${d.kind || ""}</span></label>`)}</div>
    <div class="row" style="margin-top:14px">${person ? html`<button class="btn danger" onClick=${remove}>${t("common.delete")}</button>` : null}<span class="spacer"></span>
      <button class="btn ghost" onClick=${onClose}>${t("sudo.cancel")}</button><button class="btn primary" disabled=${!name.trim()} onClick=${save}>${t("common.save")}</button></div>
  <//>`;
}

// Frise de présence : 7 jours ou une journée, navigation jusqu'à un mois en arrière.
const DAY = 86400;
const midnight = ts => { const d = new Date(ts * 1000); d.setHours(0, 0, 0, 0); return d.getTime() / 1000; };
const addDays = (ts, n) => { const d = new Date(ts * 1000); d.setDate(d.getDate() + n); return d.getTime() / 1000; };   // heure d'été comprise

function PresenceTimeline({ persons, refresh }) {
  const [mode, setMode] = useState("week");                  // week | day
  const [day, setDay] = useState(() => midnight(Date.now() / 1000));   // jour affiché (ou dernier jour de la semaine)
  const [data, setData] = useState(null);
  const today = midnight(Date.now() / 1000), oldest = addDays(today, -30);
  const start = mode === "day" ? day : addDays(day, -6), end = addDays(day, 1);
  useEffect(() => {
    api(`auto/presence/history?start=${Math.max(Math.floor(start), Math.floor(oldest))}&end=${Math.floor(end)}`)
      .then(setData).catch(() => setData({ log: [], before: {} }));
  }, [mode, day, refresh]);
  const now = Date.now() / 1000, stop = Math.min(end, now), span = end - start;
  const pos = ts => ((ts - start) / span) * 100;
  const shown = persons.filter(p => p.devices?.length || p.macs?.length);
  const canBack = (mode === "day" ? day : addDays(day, -6)) > oldest, canFwd = day < today;
  const go = n => setDay(d => Math.min(today, Math.max(mode === "day" ? oldest : addDays(oldest, 6), addDays(d, n * (mode === "day" ? 1 : 7)))));
  const zoom = ts => { setMode("day"); setDay(midnight(ts)); };
  const fmtDay = ts => new Date(ts * 1000).toLocaleDateString(getLang() === "en" ? "en-GB" : "fr-FR", { weekday: "short", day: "numeric", month: "short" });
  const label = mode === "day" ? fmtDay(day) : `${fmtDay(start)} → ${fmtDay(day)}`;
  const ticks = mode === "day" ? [0, 3, 6, 9, 12, 15, 18, 21].map(h => [start + h * 3600, `${h} h`])
    : Array.from({ length: 7 }, (_, i) => { const d = addDays(start, i); return [d, new Date(d * 1000).toLocaleDateString(getLang() === "en" ? "en-GB" : "fr-FR", { weekday: "short", day: "numeric" })]; });
  const segsOf = p => {
    if (!data) return [];
    const rows = data.log.filter(l => l.person === p.id);
    let cur = p.id in data.before ? data.before[p.id] : null, from = start;
    const segs = [];
    for (const r of rows) { if (r.ts > from) segs.push([from, r.ts, cur]); from = Math.max(from, r.ts); cur = !!r.home; }
    if (stop > from) segs.push([from, stop, cur]);
    return segs;
  };
  const changes = mode === "day" && data ? data.log.map(l => ({ ...l, name: shown.find(p => p.id === l.person)?.name })).filter(l => l.name) : [];
  return html`<div class="card">
    <div class="card-title" style="flex-wrap:wrap"><h2>${t("auto.timeline")}</h2><span class="spacer"></span>
      <div class="seg">${["week", "day"].map(m => html`<button class=${mode === m ? "on" : ""} onClick=${() => setMode(m)}>${t("auto.tl_" + m)}</button>`)}</div></div>
    <div class="row small" style="gap:6px;margin-bottom:10px">
      <button class="btn small ghost" disabled=${!canBack} aria-label=${t("auto.tl_prev")} onClick=${() => go(-1)}>‹</button>
      <b style="min-width:0;text-align:center;flex:1">${label}</b>
      <button class="btn small ghost" disabled=${!canFwd} aria-label=${t("auto.tl_next")} onClick=${() => go(1)}>›</button>
      ${day !== today ? html`<button class="btn small" onClick=${() => setDay(today)}>${t("auto.today_btn")}</button>` : null}</div>
    ${!data ? html`<div class="faint small">…</div>` : html`<div class="tl">
      ${shown.map(p => html`<div class="tlrow"><span class="small">${p.name}</span>
        <div class="tlbar" style=${mode === "week" ? "cursor:zoom-in" : ""} onClick=${mode === "week" ? (e => { const r = e.currentTarget.getBoundingClientRect(); zoom(start + (e.clientX - r.left) / r.width * span); }) : null}>
          ${segsOf(p).map(([a, b, h]) => html`<i class=${h ? "home" : h === null ? "unk" : ""} style=${`left:${pos(a)}%;width:${pos(b) - pos(a)}%`}
            title=${`${p.name} : ${h ? t("auto.tl_home") : h === null ? "?" : t("auto.tl_away")} — ${fmtDate(a)} → ${b >= now - 60 ? t("auto.tl_now") : fmtDate(b)}`}></i>`)}
          ${end > now ? html`<i class="future" style=${`left:${pos(now)}%;width:${100 - pos(now)}%`}></i>` : null}
          ${ticks.slice(1).map(([ts]) => html`<b class="tick" style=${`left:${pos(ts)}%`}></b>`)}</div></div>`)}
      <div class="tlaxis2 small faint">${ticks.map(([ts, lab]) => mode === "week"
        ? html`<button class="linklike" style=${`left:${pos(ts)}%;width:${100 / 7}%`} onClick=${() => zoom(ts)} title=${t("auto.tl_zoom")}>${lab}</button>`
        : html`<span style=${`left:${pos(ts)}%`}>${lab}</span>`)}</div></div>`}
    ${mode === "day" && data ? html`<div class="chips small" style="margin-top:12px">${changes.length ? changes.map(c => html`<span class="chip">
        <span class="dot ${c.home ? "ok" : ""}"></span> ${fmtTime(c.ts)} · ${c.name} ${c.home ? t("auto.tl_arrives") : t("auto.tl_leaves")}</span>`)
      : html`<span class="faint">${t("auto.tl_no_change")}</span>`}</div>` : null}
    ${mode === "week" ? html`<p class="small faint" style="margin:10px 0 0">${t("auto.tl_hint")}</p>` : null}
  </div>`;
}

export function Presence({ admin, compact }) {
  const [st, setSt] = useState(null);
  const [edit, setEdit] = useState(null);
  const last = useStore(s => s.events.find(e => e.type.startsWith("presence."))?.id);
  const load = () => { api("auto/presence").then(setSt).catch(() => {}); };
  useEffect(load, [last]);
  if (!st) return html`<div class="faint">…</div>`;
  const ps = st.persons;
  if (compact) return html`<a class="card cardlink tile-body" href="#/auto/presence"><div class="card-title"><${Icon} name="home" /><h2>${t("auto.presence")}</h2></div>
    ${!ps.length ? html`<p class="small muted">${t("auto.no_persons")}</p>` : html`<div class="people">${ps.map(p => html`<span class="person ${p.home ? "home" : ""}" title=${p.since ? ago(p.since) : ""}>
      <span class="av">${p.name.slice(0, 1).toUpperCase()}</span>${p.name}</span>`)}</div>`}</a>`;
  return html`<div class="stack">
    <div class="card"><div class="card-title"><${Icon} name="home" /><h2>${t("auto.presence")}</h2><span class="spacer"></span>
        ${st.anyone_home === null ? null : html`<span class="pill ${st.anyone_home ? "ok" : ""}">${st.anyone_home ? t("auto.someone_home") : t("auto.nobody_home")}</span>`}
        ${admin ? html`<button class="btn small" onClick=${() => setEdit({})}><${Icon} name="plus" />${t("auto.person_new")}</button>` : null}</div>
      <p class="small muted">${t("auto.presence_help", { n: st.away_minutes })}</p>
      ${admin ? html`<label class="row small" style="gap:8px;margin:-4px 0 12px">${t("auto.away_delay")}
        <select value=${st.away_minutes} onChange=${async e => { const v = +e.target.value;
          try { await api("auto/presence/settings", { method: "PUT", body: { minutes: v } }); toast(t("common.saved")); load(); } catch (x) { toast(errMsg(x), "err"); } }}>
          ${[...new Set([3, 5, 8, 10, 15, 20, 30, 45, 60, st.away_minutes])].sort((a, b) => a - b).map(m => html`<option value=${m}>${t("auto.away_min", { n: m })}</option>`)}</select>
        <span class="faint">${t("auto.away_hint")}</span></label>` : null}
      ${!ps.length ? html`<div class="empty">${t("auto.no_persons")}</div>` : html`<div class="grid">${ps.map(p => html`<div class="card flat person-card">
        <div class="row" style="gap:10px"><span class="av big ${p.home ? "home" : ""}">${p.name.slice(0, 1).toUpperCase()}</span>
          <div style="flex:1"><b>${p.name}</b><div class="small muted">${p.home === null ? t("auto.unknown_yet") : (p.home ? t("auto.home_since", { when: ago(p.since) }) : t("auto.away_since", { when: ago(p.since) }))}</div></div>
          ${admin ? html`<button class="btn small ghost" aria-label=${t("common.edit")} onClick=${() => setEdit(p)}><${Icon} name="edit" /></button>` : null}</div>
        <div class="chips" style="margin-top:8px">${(p.devices || []).map(d => html`<span class="chip"><span class="dot ${d.active ? "ok" : ""}"></span> ${d.name}</span>`)}</div></div>`)}</div>`}
    </div>
    ${ps.length ? html`<${PresenceTimeline} persons=${ps} refresh=${last} />` : null}
    ${edit ? html`<${PersonEditor} person=${edit.id ? edit : null} onClose=${() => setEdit(null)} onSaved=${() => { setEdit(null); refs = null; load(); }} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ page
export function Auto({ user, tab }) {
  const admin = user.role === "admin";
  const tabs = admin ? [["rules", "auto.rules"], ["journal", "auto.journal"], ["presence", "auto.presence"]] : [["presence", "auto.presence"]];
  const cur = tabs.some(([k]) => k === tab) ? tab : tabs[0][0];
  const pending = usePending(admin);
  return html`<div>
    <div class="head"><div><h1>${t("nav.auto")}</h1><div class="muted">${t("auto.sub")}</div></div></div>
    <nav class="tabs">${tabs.map(([k, l]) => html`<a href="#/auto/${k}" class=${cur === k ? "on" : ""} aria-current=${cur === k ? "page" : null}>${t(l)}${k === "journal" && pending ? html` <b class="badge">${pending}</b>` : null}</a>`)}</nav>
    ${cur === "rules" ? html`<${Rules} />` : cur === "journal" ? html`<${Journal} />` : html`<${Presence} admin=${admin} />`}
  </div>`;
}

export function usePending(admin) {
  const [n, setN] = useState(0);
  const last = useStore(s => s.events.find(e => e.type === "auto.decision")?.id);
  useEffect(() => { if (admin) api("auto/decisions?status=pending").then(r => setN(r.pending)).catch(() => {}); }, [last, admin]);
  return n;
}

// ------------------------------------------------------------------ réglages › notifications
export function NotifySettings({ user }) {
  const admin = user.role === "admin";
  const [st, setSt] = useState(null);
  const [link, setLink] = useState(null);
  const [token, setToken] = useState("");
  const load = () => api("auto/telegram").then(setSt).catch(() => {});
  useEffect(() => { load(); }, []);
  useEffect(() => { if (!link) return; const h = setInterval(load, 3000); return () => clearInterval(h); }, [link]);
  useEffect(() => { if (st?.me && link) setLink(null); }, [st?.me?.linked]);
  async function saveToken(e) {
    e.preventDefault();
    const r = await act(() => api("auto/telegram/config", { method: "PUT", body: { token } }), t("common.saved"));
    if (r) { setToken(""); load(); }
  }
  if (!st) return html`<div class="faint">…</div>`;
  return html`<div class="stack">
    <div class="card"><div class="card-title"><${Icon} name="send" /><h2>${t("tgs.mine")}</h2><span class="spacer"></span>
        ${st.me ? html`<span class="pill ok">${t("tgs.linked")}</span>` : null}</div>
      ${!st.configured ? html`<p class="muted small">${admin ? t("tgs.configure_first") : t("tgs.ask_admin")}</p>`
      : st.me ? html`<p class="small">${t("tgs.linked_as", { name: st.me.tg_name || "Telegram", when: fmtDate(st.me.linked) })}</p>
          <${Field} label=${t("tgs.level")}><div class="seg">${["all", "important", "off"].map(l => html`<button class=${st.me.level === l ? "on" : ""} aria-pressed=${st.me.level === l}
            onClick=${async () => { if (await act(() => api("auto/telegram/me", { method: "PUT", body: { level: l } }))) load(); }}>${t("tgs.level." + l)}</button>`)}</div><//>
          <div class="row" style="gap:8px"><button class="btn small" onClick=${() => act(() => api("auto/telegram/test", { method: "POST" }), t("tgs.test_sent"))}>${t("tgs.test")}</button>
            <button class="btn small ghost" onClick=${async () => { if (confirm(t("tgs.unlink_confirm")) && await act(() => api("auto/telegram/me", { method: "DELETE" }))) load(); }}>${t("tgs.unlink")}</button></div>`
      : link ? html`<p class="small">${t("tgs.link_steps", { bot: "@" + (link.bot || "?") })}</p>
          ${link.url ? html`<p><a class="btn primary" href=${link.url} target="_blank" rel="noopener">${t("tgs.open_telegram")}</a></p>` : null}
          <p class="small muted">${t("tgs.or_send")} <code class="mono">/start ${link.code}</code> <button class="btn small ghost" onClick=${() => copy("/start " + link.code)}><${Icon} name="copy" /></button></p>
          <p class="small faint">${t("tgs.waiting")}</p>`
      : html`<p class="small muted">${t("tgs.link_help")}</p><button class="btn primary" onClick=${async () => setLink(await act(() => api("auto/telegram/link", { method: "POST" })))}>${t("tgs.link")}</button>`}
    </div>
    ${admin ? html`<div class="card"><div class="card-title"><h2>${t("tgs.bot")}</h2><span class="spacer"></span>
        ${st.state ? html`<span class="pill ${st.state.status === "running" ? "ok" : st.state.status === "error" ? "crit" : ""}">${t("tgs.state." + st.state.status)}</span>` : null}</div>
      ${st.bot ? html`<p class="small">${t("tgs.bot_is", { bot: "@" + st.bot })}</p>` : null}
      ${st.state?.error ? html`<p class="small crit-ink">${st.state.error}</p>` : null}
      <p class="small muted">${t("tgs.bot_help")}</p>
      <form class="row wrap" onSubmit=${saveToken}><input type="password" autocomplete="off" style="max-width:360px" placeholder=${st.configured ? t("tgs.token_keep") : "123456789:AA…"} value=${token} onInput=${e => setToken(e.target.value)} />
        <button class="btn primary" disabled=${!token.trim()}>${t("common.save")}</button>
        ${st.configured ? html`<button type="button" class="btn ghost" onClick=${async () => { if (confirm(t("tgs.remove_confirm")) && await act(() => api("auto/telegram/config", { method: "PUT", body: { token: "" } }))) load(); }}>${t("tgs.remove")}</button>` : null}</form>
      ${st.linked?.length ? html`<h3 class="small muted" style="margin:14px 0 6px">${t("tgs.linked_accounts")}</h3>
        <table class="small"><tbody>${st.linked.map(l => html`<tr><td>${l.username}</td><td>${t("role." + l.role)}</td><td>${l.tg_name}</td><td>${t("tgs.level." + l.level)}</td></tr>`)}</tbody></table>` : null}
    </div>` : null}
  </div>`;
}

// ------------------------------------------------------------------ habitudes d'un appareil
export function HabitsCard({ mac }) {
  const [p, setP] = useState(null);
  useEffect(() => { api(`auto/habits/${mac}`).then(setP).catch(() => {}); }, [mac]);
  if (!p || (!p.weekday.some(v => v !== null) && !p.weekend.some(v => v !== null))) return null;
  const bars = vals => html`<div class="hbars">${vals.map((v, h) => html`<i style=${`height:${Math.max(2, (v || 0) * 100)}%`} class=${v === null ? "none" : ""} title=${`${h} h : ${v === null ? "—" : Math.round(v * 100) + " %"}`}></i>`)}</div>`;
  return html`<div class="card"><div class="card-title"><h2>${t("auto.habits")}</h2><span class="spacer"></span>
      <span class="pill ${p.learned ? "ok" : ""}">${p.learned ? t("auto.learned") : t("auto.learning", { days: p.days })}</span></div>
    <div class="small muted">${t("auto.weekdays")}</div>${bars(p.weekday)}
    <div class="small muted" style="margin-top:8px">${t("auto.weekend")}</div>${bars(p.weekend)}
    <div class="haxis small faint"><span>0 h</span><span>6 h</span><span>12 h</span><span>18 h</span><span>23 h</span></div>
    <p class="small faint" style="margin:8px 0 0">${t("auto.habits_help")}</p></div>`;
}
