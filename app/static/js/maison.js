// Maison : objets Tuya, scènes, liaisons, cloud, Home Assistant, tableau de bord personnalisable.
import { VacationCard, EnergyCard } from "./comfort.js";
import { SensorsSection } from "./sensors.js";
import { CarCard } from "./car.js";
import { html, useState, useEffect, useRef, t, api, errMsg, store, useStore, Icon, Modal, Field, Alert, ago, toast } from "./core.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}

// ------------------------------------------------------------------ données partagées (rafraîchies par les événements home.*)
const cache = { tuya: null, scenes: null, ha: null, at: 0 };
const subs = new Set();
let loading = null;
export async function loadHome(force) {
  if (loading && !force) return loading;
  loading = Promise.all([
    api("home/tuya").catch(() => ({ devices: [], links: [], has_keys: false })),
    api("home/scenes").catch(() => []),
    api("home/ha/states").catch(() => ({ configured: false, entities: [] })),
  ]).then(([tu, sc, ha]) => { Object.assign(cache, { tuya: tu, scenes: sc, ha, at: Date.now() }); subs.forEach(f => f({ ...cache })); loading = null; });
  return loading;
}
function useHome() {
  const [d, setD] = useState({ ...cache });
  const last = useStore(s => s.events[0]?.id);
  const type = useStore(s => s.events[0]?.type || "");
  useEffect(() => {
    subs.add(setD); loadHome(!!cache.tuya);
    const iv = setInterval(() => document.visibilityState === "visible" && loadHome(true), 30000);
    return () => { subs.delete(setD); clearInterval(iv); };
  }, []);
  useEffect(() => {
    if (!last || !/^(home|scene)\./.test(type)) return;
    const h = setTimeout(() => loadHome(true), 400);
    return () => clearTimeout(h);
  }, [last]);
  return d;
}
// Mise à jour optimiste d'un point de donnée (l'interface répond tout de suite).
function patchDp(id, dp, value) {
  if (!cache.tuya) return;
  cache.tuya = { ...cache.tuya, devices: cache.tuya.devices.map(d => d.id === id ? { ...d, dps: { ...d.dps, [dp]: value } } : d) };
  subs.forEach(f => f({ ...cache }));
}
export async function setDp(dev, dp, value) {
  const prev = dev.dps?.[dp];
  patchDp(dev.id, dp, value);
  const r = await act(() => api(`home/tuya/${dev.id}`, { method: "POST", body: { dp, value } }));
  if (!r) patchDp(dev.id, dp, prev);
}

// ------------------------------------------------------------------ lecture du mapping Tuya
const LEVEL = /^(bright_value|bright_value_v2|bright_value_1|bright_value_2|temp_value|temp_value_v2)$/;
export function levels(dev) {
  return Object.entries(dev.mapping || {}).filter(([, m]) => m.type === "Integer" && LEVEL.test(m.code))
    .map(([dp, m]) => ({ dp, kind: m.code.startsWith("temp") ? "temp" : "bright", min: m.values?.min ?? 0, max: m.values?.max ?? 1000 }));
}
const chanName = (dev, dp, i) => Object.keys(dev.switches).length > 1 ? t("home.channel", { n: i + 1 }) : t("home.power");
const isOn = dev => Object.keys(dev.switches).some(dp => dev.dps?.[dp] === true);
const fmtDur = s => s >= 3600 ? `${+(s / 3600).toFixed(1)} h` : `${Math.round(s / 60)} min`;

function Switch({ on, disabled, label, onToggle }) {
  return html`<button class="switch ${on ? "on" : ""}" role="switch" aria-checked=${!!on} aria-label=${label} disabled=${disabled}
    onClick=${e => { e.preventDefault(); e.stopPropagation(); onToggle(!on); }}><span></span></button>`;
}

function Level({ dev, l }) {
  const cur = dev.dps?.[l.dp];
  const [v, setV] = useState(cur ?? l.min);
  useEffect(() => { if (cur !== undefined) setV(cur); }, [cur]);
  const pct = Math.round(((v - l.min) / Math.max(1, l.max - l.min)) * 100);
  return html`<label class="level ${l.kind}"><span class="small muted">${t("home." + l.kind)}</span>
    <input type="range" min=${l.min} max=${l.max} value=${v} disabled=${dev.online === false}
      onInput=${e => setV(+e.target.value)} onChange=${e => setDp(dev, l.dp, +e.target.value)} />
    <span class="small mono">${pct} %</span></label>`;
}

// Panneau complet d'un objet : voies, niveaux, auto-off.
export function TuyaControls({ dev, admin, compact }) {
  const [edit, setEdit] = useState(false);
  const sw = Object.entries(dev.switches || {});
  return html`<div class="tctl">
    ${sw.map(([dp], i) => html`<div class="row tchan">
      <span>${chanName(dev, dp, i)}</span>
      ${dev.auto_off?.[dp] ? html`<span class="pill info" title=${t("home.auto_off")}>⏱ ${fmtDur(dev.auto_off[dp])}</span>` : null}
      <span class="spacer"></span>
      <${Switch} on=${dev.dps?.[dp] === true} disabled=${dev.online === false} label=${`${dev.name} — ${chanName(dev, dp, i)}`} onToggle=${v => setDp(dev, dp, v)} />
    </div>`)}
    ${!compact ? levels(dev).map(l => html`<${Level} key=${l.dp} dev=${dev} l=${l} />`) : null}
    ${!compact && admin && Object.keys(dev.auto_off_pairs || {}).length ? html`<button class="btn small ghost" style="padding-left:0" onClick=${() => setEdit(true)}>⏱ ${t("home.auto_off_edit")}</button>` : null}
    ${edit ? html`<${AutoOffModal} dev=${dev} onClose=${() => setEdit(false)} />` : null}
  </div>`;
}

function AutoOffModal({ dev, onClose }) {
  const pairs = Object.keys(dev.auto_off_pairs || {});
  const [v, setV] = useState(Object.fromEntries(pairs.map(dp => [dp, dev.auto_off?.[dp] ? Math.round(dev.auto_off[dp] / 60) : ""])));
  async function save() {
    const body = {};
    for (const dp of pairs) if (+v[dp] > 0) body[dp] = Math.round(+v[dp] * 60);
    if (await act(() => api(`home/tuya/${dev.id}/auto_off`, { method: "PUT", body: { auto_off: body } }), t("common.saved"))) { loadHome(true); onClose(); }
  }
  return html`<${Modal} title=${t("home.auto_off") + " — " + dev.name} onClose=${onClose}>
    <p class="muted small">${t("home.auto_off_help")}</p>
    ${pairs.map(dp => html`<${Field} label=${chanName(dev, dp, Object.keys(dev.switches).indexOf(dp))}>
      <div class="row"><input type="number" min="0" max="1440" style="max-width:120px" value=${v[dp]} placeholder="—"
        onInput=${e => setV({ ...v, [dp]: e.target.value })} /><span class="muted small">${t("home.minutes")}</span></div><//>`)}
    <div class="row" style="margin-top:14px"><span class="spacer"></span>
      <button class="btn ghost" onClick=${onClose}>${t("sudo.cancel")}</button><button class="btn primary" onClick=${save}>${t("common.save")}</button></div>
  <//>`;
}

function DeviceCard({ dev, admin }) {
  return html`<div class="card tdev ${isOn(dev) ? "lit" : ""} ${dev.online === false ? "off" : ""}">
    <div class="card-title"><${Icon} name=${["bulb", "led"].includes(dev.icon) ? "bulb" : "plug"} />
      <h2 title=${dev.tuya_name}>${dev.name}</h2><span class="spacer"></span>
      ${dev.online !== false ? null : html`<span class="pill warn" title=${dev.last_error || ""}>${dev.bound ? t("home.offline") : t("home.unbound")}</span>`}</div>
    <${TuyaControls} dev=${dev} admin=${admin} />
    ${admin && dev.mac ? html`<a class="small faint" href="#/devices/${dev.mac}">${dev.ip || dev.mac}${dev.version ? " · v" + dev.version : ""}</a>` : null}
  </div>`;
}

// ------------------------------------------------------------------ scènes
function SceneButton({ s, admin, onEdit }) {
  const [busy, setBusy] = useState(false);
  async function run() {
    setBusy(true);
    const r = await act(() => api(`home/scenes/${s.id}/run`, { method: "POST" }));
    setBusy(false);
    if (r) toast(r.ok ? t("home.scene_done", { name: s.name }) : t("home.scene_partial", { name: s.name }), r.ok ? "" : "err");
  }
  return html`<div class="scene"><button class="btn" disabled=${busy} onClick=${run}><${Icon} name="play" />${s.name}</button>
    ${admin ? html`<button class="btn small ghost" aria-label=${t("common.edit")} onClick=${() => onEdit(s)}><${Icon} name="edit" /></button>` : null}</div>`;
}

function SceneEditor({ scene, devices, entities, onClose }) {
  const [name, setName] = useState(scene?.name || "");
  const [acts, setActs] = useState(scene?.actions || []);
  const [err, setErr] = useState("");
  const firstDev = devices[0];
  const add = kind => setActs([...acts, kind === "tuya" ? { kind, id: firstDev?.id, dp: Object.keys(firstDev?.switches || {})[0] || "1", value: true }
    : kind === "ha" ? { kind, domain: entities[0]?.entity_id.split(".")[0] || "light", service: "turn_on", data: { entity_id: entities[0]?.entity_id || "" } }
    : { kind: "delay", seconds: 5 }]);
  const upd = (i, patch) => setActs(acts.map((a, j) => j === i ? { ...a, ...patch } : a));
  const move = (i, d) => { const n = [...acts]; const [x] = n.splice(i, 1); n.splice(Math.max(0, Math.min(n.length, i + d)), 0, x); setActs(n); };
  async function save() {
    setErr("");
    try {
      await api(scene ? `home/scenes/${scene.id}` : "home/scenes", { method: scene ? "PUT" : "POST", body: { name, actions: acts } });
      loadHome(true); onClose();
    } catch (e) { setErr(errMsg(e)); }
  }
  async function del() {
    if (!confirm(t("home.scene_delete_confirm", { name: scene.name }))) return;
    if (await act(() => api(`home/scenes/${scene.id}`, { method: "DELETE" }))) { loadHome(true); onClose(); }
  }
  const devPoints = id => { const d = devices.find(x => x.id === id); return d ? Object.keys(d.switches) : []; };
  return html`<${Modal} title=${scene ? t("home.scene_edit") : t("home.scene_new")} onClose=${onClose}>
    <${Alert}>${err}<//>
    <${Field} label=${t("home.scene_name")}><input value=${name} maxlength="60" onInput=${e => setName(e.target.value)} /><//>
    <ol class="acts">${acts.map((a, i) => html`<li class="row">
      ${a.kind === "tuya" ? html`
        <select value=${a.id} onChange=${e => upd(i, { id: e.target.value, dp: devPoints(e.target.value)[0] || "1" })}>${devices.map(d => html`<option value=${d.id}>${d.name}</option>`)}</select>
        ${devPoints(a.id).length > 1 ? html`<select value=${a.dp} onChange=${e => upd(i, { dp: e.target.value })}>${devPoints(a.id).map((dp, k) => html`<option value=${dp}>${t("home.channel", { n: k + 1 })}</option>`)}</select>` : null}
        <div class="seg">${[true, false].map(v => html`<button class=${a.value === v ? "on" : ""} onClick=${() => upd(i, { value: v })}>${t(v ? "home.on" : "home.off")}</button>`)}</div>`
      : a.kind === "ha" ? html`
        <select value=${a.data?.entity_id} onChange=${e => upd(i, { domain: e.target.value.split(".")[0], data: { entity_id: e.target.value } })}>
          ${entities.map(x => html`<option value=${x.entity_id}>${x.attributes?.friendly_name || x.entity_id}</option>`)}</select>
        <select value=${a.service} onChange=${e => upd(i, { service: e.target.value })}>${["turn_on", "turn_off", "toggle"].map(s => html`<option value=${s}>${t("home.ha_" + s)}</option>`)}</select>`
      : html`<span>${t("home.wait")}</span><input type="number" min="1" max="600" style="max-width:90px" value=${a.seconds} onInput=${e => upd(i, { seconds: +e.target.value })} /><span class="small muted">s</span>`}
      <span class="spacer"></span>
      <button class="btn small ghost" aria-label="↑" onClick=${() => move(i, -1)}>↑</button>
      <button class="btn small ghost" aria-label="↓" onClick=${() => move(i, 1)}>↓</button>
      <button class="btn small ghost" aria-label=${t("common.remove")} onClick=${() => setActs(acts.filter((_, j) => j !== i))}>✕</button>
    </li>`)}</ol>
    <div class="row wrap">
      ${devices.length ? html`<button class="btn small" onClick=${() => add("tuya")}><${Icon} name="plus" />${t("home.act_tuya")}</button>` : null}
      ${entities.length ? html`<button class="btn small" onClick=${() => add("ha")}><${Icon} name="plus" />${t("home.act_ha")}</button>` : null}
      <button class="btn small" onClick=${() => add("delay")}><${Icon} name="plus" />${t("home.act_delay")}</button></div>
    <div class="row" style="margin-top:16px">${scene ? html`<button class="btn danger" onClick=${del}>${t("common.delete")}</button>` : null}<span class="spacer"></span>
      <button class="btn ghost" onClick=${onClose}>${t("sudo.cancel")}</button><button class="btn primary" disabled=${!name.trim()} onClick=${save}>${t("common.save")}</button></div>
  <//>`;
}

// ------------------------------------------------------------------ liaisons
function Links({ devices, links }) {
  const sw = devices.filter(d => Object.keys(d.switches).length);
  const pts = sw.flatMap(d => Object.keys(d.switches).map((dp, i) => ({ v: `${d.id}|${dp}`, label: d.name + (Object.keys(d.switches).length > 1 ? ` · ${t("home.channel", { n: i + 1 })}` : "") })));
  const [a, setA] = useState(""), [b, setB] = useState("");
  const label = (id, dp) => pts.find(p => p.v === `${id}|${dp}`)?.label || id;
  async function add() {
    const [a_id, a_dp] = a.split("|"), [b_id, b_dp] = b.split("|");
    if (await act(() => api("home/links", { method: "POST", body: { a_id, a_dp, b_id, b_dp } }), t("home.link_added"))) { setA(""); setB(""); loadHome(true); }
  }
  return html`<div class="card"><div class="card-title"><${Icon} name="link" /><h2>${t("home.links")}</h2></div>
    <p class="muted small">${t("home.links_help")}</p>
    ${links.length ? html`<ul class="plain">${links.map(l => html`<li class="row"><span>${label(l.a_id, l.a_dp)}</span><span class="faint">⇄</span><span>${label(l.b_id, l.b_dp)}</span>
      <span class="spacer"></span><button class="btn small ghost" aria-label=${t("common.remove")} onClick=${async () => { if (await act(() => api(`home/links/${l.id}`, { method: "DELETE" }))) loadHome(true); }}>✕</button></li>`)}</ul>` : null}
    ${pts.length > 1 ? html`<div class="row wrap" style="margin-top:10px">
      <select value=${a} aria-label=${t("home.link_a")} onChange=${e => setA(e.target.value)}><option value="">${t("home.link_a")}</option>${pts.map(p => html`<option value=${p.v}>${p.label}</option>`)}</select>
      <span class="faint">⇄</span>
      <select value=${b} aria-label=${t("home.link_b")} onChange=${e => setB(e.target.value)}><option value="">${t("home.link_b")}</option>${pts.filter(p => p.v !== a).map(p => html`<option value=${p.v}>${p.label}</option>`)}</select>
      <button class="btn small primary" disabled=${!a || !b || a === b} onClick=${add}>${t("home.link_add")}</button></div>` : null}
  </div>`;
}

// ------------------------------------------------------------------ cloud Tuya
export function CloudCard({ admin, tile }) {
  const [st, setSt] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => { api("home/cloud").then(setSt).catch(e => setErr(errMsg(e))); }, []);
  async function toggle() {
    const r = await act(() => api("home/cloud", { method: "PUT", body: { blocked: !st.blocked } }), !st.blocked ? t("home.cloud_cut_done") : t("home.cloud_open_done"));
    if (r) setSt(r);
  }
  return html`<div class="card ${tile ? "tile-body" : ""}"><div class="card-title"><${Icon} name="cloud" /><h2>${t("home.cloud")}</h2><span class="spacer"></span>
      ${st ? html`<span class="pill ${st.blocked ? "ok" : "warn"}">${st.blocked ? t("home.cloud_cut") : t("home.cloud_open")}</span>` : null}</div>
    ${err ? html`<p class="small muted">${err}</p>` : !st ? html`<div class="faint">…</div>` : html`
      <p class="small muted">${t("home.cloud_cover", { n: st.covered, total: st.total })}</p>
      ${admin ? html`<button class="btn small ${st.blocked ? "" : "primary"}" onClick=${toggle}>${st.blocked ? t("home.cloud_reopen") : t("home.cloud_block")}</button>` : null}`}
  </div>`;
}

// ------------------------------------------------------------------ Home Assistant
const HA_TOGGLE = ["light", "switch", "fan", "input_boolean", "media_player"];
export function HAEntity({ e }) {
  const dom = e.entity_id.split(".")[0], on = e.state === "on" || e.state === "playing" || e.state === "open";
  const call = service => act(() => api("home/ha/service", { method: "POST", body: { domain: dom, service, data: { entity_id: e.entity_id } } }))
    .then(r => r && setTimeout(() => loadHome(true), 600));
  return html`<div class="row tchan"><span>${e.attributes?.friendly_name || e.entity_id}</span><span class="spacer"></span>
    ${HA_TOGGLE.includes(dom) ? html`<${Switch} on=${on} disabled=${e.state === "unavailable"} label=${e.entity_id} onToggle=${v => call(v ? "turn_on" : "turn_off")} />`
    : dom === "cover" ? html`<div class="seg"><button onClick=${() => call("open_cover")}>▲</button><button onClick=${() => call("stop_cover")}>■</button><button onClick=${() => call("close_cover")}>▼</button></div>`
    : dom === "scene" || dom === "script" ? html`<button class="btn small" onClick=${() => call("turn_on")}><${Icon} name="play" /></button>`
    : html`<span class="small muted">${e.state}${e.attributes?.unit_of_measurement || ""}</span>`}</div>`;
}

// ------------------------------------------------------------------ page Maison
export function Maison({ user }) {
  const admin = user.role === "admin";
  const d = useHome();
  const [editing, setEditing] = useState(null);   // null | "new" | scène
  const [busy, setBusy] = useState(false);
  if (!d.tuya) return html`<div><div class="head"><h1>${t("nav.maison")}</h1></div><div class="faint">…</div></div>`;
  const devices = d.tuya.devices, ents = d.ha?.entities || [];
  const groups = {};
  for (const x of devices) (groups[x.room || ""] ||= []).push(x);
  const rooms = Object.keys(groups).sort((a, b) => !a ? 1 : !b ? -1 : a.localeCompare(b));
  async function discover() {
    setBusy(true);
    const r = await act(() => api("home/tuya/discover", { method: "POST" }));
    setBusy(false);
    if (r) { toast(t("home.discover_started")); loadHome(true); }
  }
  return html`<div>
    <div class="head"><div><h1>${t("nav.maison")}</h1><div class="muted">${t("home.maison_sub", { n: devices.length, on: devices.filter(x => x.online).length })}</div></div>
      <span class="spacer"></span>${admin && d.tuya.has_keys ? html`<button class="btn small" disabled=${busy || d.tuya.binding} onClick=${discover}>${busy || d.tuya.binding ? t("home.discovering") : t("home.discover")}</button>` : null}</div>

    ${!d.tuya.has_keys && !ents.length ? html`<div class="card"><div class="empty">${t("home.no_keys")}
      ${admin ? html`<p><a class="btn small primary" href="#/settings/maison">${t("home.setup")}</a></p>` : null}</div></div>` : null}

    ${(d.scenes.length || admin) ? html`<section class="sect"><div class="row"><h2>${t("home.scenes")}</h2><span class="spacer"></span>
      ${admin ? html`<button class="btn small" onClick=${() => setEditing("new")}><${Icon} name="plus" />${t("home.scene_new")}</button>` : null}</div>
      ${d.scenes.length ? html`<div class="scenes">${d.scenes.map(s => html`<${SceneButton} key=${s.id} s=${s} admin=${admin} onEdit=${setEditing} />`)}</div>`
        : html`<p class="muted small">${t("home.scenes_empty")}</p>`}</section>` : null}

    ${devices.length ? html`<section class="sect grid2"><${VacationCard} admin=${admin} /><${EnergyCard} admin=${admin} /></section>` : null}

    <${SensorsSection} admin=${admin} />

    <section class="sect"><${CarCard} admin=${admin} /></section>

    ${rooms.map(r => html`<section class="sect" key=${r}><h2>${r || t("dev.no_room")}</h2>
      <div class="grid">${groups[r].map(x => html`<${DeviceCard} key=${x.id} dev=${x} admin=${admin} />`)}</div></section>`)}

    ${ents.length ? html`<section class="sect"><h2>Home Assistant</h2><div class="card">${ents.map(e => html`<${HAEntity} key=${e.entity_id} e=${e} />`)}</div></section>` : null}

    ${admin && devices.length ? html`<section class="sect grid2"><${Links} devices=${devices} links=${d.tuya.links} /><${CloudCard} admin=${admin} /></section>` : null}
    ${admin && devices.length ? html`<section class="sect"><${ReactivityCard} /></section>` : null}
    ${editing ? html`<${SceneEditor} scene=${editing === "new" ? null : editing} devices=${devices} entities=${ents} onClose=${() => setEditing(null)} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ réactivité des objets (temps de réponse)
function MsSpark({ series, height = 30 }) {
  const vals = series.map(x => x.ms).filter(v => v != null);
  if (series.length < 2 || !vals.length) return null;
  const max = Math.max(...vals, 1), w = 100 / series.length;
  return html`<svg viewBox="0 0 100 ${height}" preserveAspectRatio="none" style="width:100%;height:${height}px;display:block">
    ${series.map((x, i) => x.ms == null ? html`<rect x=${i * w + w * 0.2} width=${w * 0.6} y="0" height=${height} fill="var(--crit)" opacity=".35"><title>${t("home.lat_fail")}</title></rect>`
      : html`<rect x=${i * w + w * 0.15} width=${w * 0.7} y=${height - Math.max(1, x.ms / max * height)} height=${Math.max(1, x.ms / max * height)}
        fill=${x.fails ? "var(--warn)" : "var(--accent)"} opacity=".7"><title>${new Date(x.ts * 1000).toLocaleString()} — ${x.ms} ms${x.fails ? " · " + t("home.lat_fails", { n: x.fails }) : ""}</title></rect>`)}</svg>`;
}

function ReactivityCard() {
  const [days, setDays] = useState(7);
  const [r, setR] = useState(null);
  useEffect(() => { api("home/tuya-latency?days=" + days).then(setR).catch(() => setR({ devices: [] })); }, [days]);
  if (!r) return html`<div class="card faint">…</div>`;
  const trend = d => d.first_day && d.median_24h ? Math.round((d.median_24h / d.first_day - 1) * 100) : null;
  return html`<div class="card"><div class="card-title"><${Icon} name="activity" /><h2>${t("home.lat_title")}</h2><span class="spacer"></span>
      <div class="seg">${[1, 7, 30].map(n => html`<button class=${days === n ? "on" : ""} onClick=${() => setDays(n)}>${n === 1 ? "24 h" : n + " j"}</button>`)}</div></div>
    <p class="small muted">${t("home.lat_help")}</p>
    ${!r.devices.length ? html`<p class="small faint">${t("home.lat_none")}</p>` : r.devices.map(d => {
      const tr = trend(d);
      return html`<div style="padding:8px 0;border-top:1px solid var(--line)">
        <div class="row small" style="gap:8px"><b>${d.name}</b>
          ${d.watched ? html`<span class="pill info" title=${t("home.lat_watched_help")}>${t("home.lat_watched")}</span>` : null}
          <span class="spacer"></span>
          <span class="pill ${!d.last.ok ? "crit" : d.last.ms > 1500 ? "warn" : "ok"}">${d.last.ok ? `${Math.round(d.last.ms)} ms` : t("home.lat_fail")}</span></div>
        <div class="small muted" style="margin:2px 0 4px">${t("home.lat_line", { m24: d.median_24h ?? "—", mp: d.median_period ?? "—", n: d.checks, f: d.fails_24h })}
          ${tr != null && days > 1 ? html` · <span class=${tr > 50 ? "warn-ink" : ""}>${t("home.lat_trend", { p: (tr > 0 ? "+" : "") + tr })}</span>` : null}</div>
        <${MsSpark} series=${d.series} /></div>`; })}
  </div>`;
}

// ------------------------------------------------------------------ carte « Pilotage » de la fiche appareil
export function PilotCard({ tuyaId, admin }) {
  const d = useHome();
  const dev = d.tuya?.devices.find(x => x.id === tuyaId);
  if (!dev) return null;
  return html`<div class="card"><div class="card-title"><${Icon} name="bulb" /><h2>${t("home.pilot")}</h2><span class="spacer"></span>
    ${dev.online !== null ? html`<span class="pill ${dev.online ? "ok" : "warn"}">${dev.online ? t("home.online") : t("home.offline")}</span>` : null}</div>
    <${TuyaControls} dev=${dev} admin=${admin} />
    ${admin ? html`<p class="small faint" style="margin:8px 0 0">${t("home.tuya_meta", { v: dev.version || "?", checks: dev.checks || 0, fails: dev.fails || 0 })}</p>` : null}
  </div>`;
}

// ------------------------------------------------------------------ tableau de bord personnalisable
const SIZES = ["S", "M", "L"];
export function Dashboard({ user, widgets }) {
  const admin = user.role === "admin";
  const d = useHome();
  const [tiles, setTiles] = useState(null);
  const [edit, setEdit] = useState(false);
  const [adding, setAdding] = useState(false);
  const saved = useRef(null);
  useEffect(() => { api("me/tiles").then(r => { setTiles(r.tiles); saved.current = r.tiles; }).catch(() => setTiles([])); }, []);
  if (!tiles) return html`<div class="faint">…</div>`;
  const devs = d.tuya?.devices || [], scenes = d.scenes || [], ents = d.ha?.entities || [];
  const avail = [
    ...["network", "presence", "report", "freebox", "devices", "activity", "car", ...(admin ? ["cloud", "traffic"] : [])].map(w => ({ id: "w:" + w, label: t("tile.w." + w), group: t("tile.g.widgets") })),
    ...scenes.map(s => ({ id: "s:" + s.id, label: s.name, group: t("home.scenes") })),
    ...devs.map(x => ({ id: "t:" + x.id, label: x.name, group: t("tile.g.devices") })),
    ...ents.map(e => ({ id: "h:" + e.entity_id, label: e.attributes?.friendly_name || e.entity_id, group: "Home Assistant" })),
  ].filter(a => !tiles.some(x => x.id === a.id));
  const mv = (i, dir) => { const n = [...tiles]; const [x] = n.splice(i, 1); n.splice(Math.max(0, Math.min(n.length, i + dir)), 0, x); setTiles(n); };
  const resize = i => setTiles(tiles.map((x, j) => j === i ? { ...x, size: SIZES[(SIZES.indexOf(x.size) + 1) % 3] } : x));
  async function done() {
    const r = await act(() => api("me/tiles", { method: "PUT", body: { tiles } }));
    if (r) { saved.current = tiles; setEdit(false); }
  }
  async function reset() {
    await act(() => api("me/tiles", { method: "PUT", body: { tiles: null } }));
    const r = await api("me/tiles"); setTiles(r.tiles); saved.current = r.tiles; setEdit(false);
  }
  const body = x => {
    const [k, id] = [x.id.slice(0, 1), x.id.slice(2)];
    if (k === "w") return id === "cloud" ? html`<${CloudCard} admin=${admin} tile />` : widgets[id] ? widgets[id]() : null;
    if (k === "s") { const s = scenes.find(y => y.id === id); return s ? html`<div class="card tile-body center"><${SceneButton} s=${s} /></div>` : null; }
    if (k === "t") {
      const dev = devs.find(y => y.id === id);
      if (!dev) return null;
      return html`<div class="card tile-body tdev ${isOn(dev) ? "lit" : ""} ${dev.online === false ? "off" : ""}">
        <div class="card-title"><${Icon} name=${dev.icon === "bulb" || dev.icon === "led" ? "bulb" : "plug"} /><h2>${dev.name}</h2></div>
        <${TuyaControls} dev=${dev} admin=${admin} compact=${x.size === "S"} /></div>`;
    }
    if (k === "h") { const e = ents.find(y => y.entity_id === id); return e ? html`<div class="card tile-body"><${HAEntity} e=${e} /></div>` : null; }
    return null;
  };
  const shown = tiles.map((x, i) => ({ x, i, b: body(x) })).filter(o => o.b || edit);
  return html`<div>
    <div class="row" style="margin-bottom:10px"><span class="spacer"></span>
      ${edit ? html`<button class="btn small" onClick=${() => setAdding(true)}><${Icon} name="plus" />${t("tile.add")}</button>
        <button class="btn small ghost" onClick=${reset}>${t("tile.reset")}</button>
        <button class="btn small ghost" onClick=${() => { setTiles(saved.current); setEdit(false); }}>${t("sudo.cancel")}</button>
        <button class="btn small primary" onClick=${done}>${t("tile.done")}</button>`
      : html`<button class="btn small ghost" onClick=${() => setEdit(true)}><${Icon} name="edit" />${t("tile.customize")}</button>`}</div>
    ${!shown.length ? html`<div class="card"><div class="empty">${t("tile.empty")}</div></div>` : null}
    <div class="tiles ${edit ? "editing" : ""}">${shown.map(({ x, i, b }) => html`<div class="tile size-${x.size}" key=${x.id}>
      ${b || html`<div class="card tile-body faint small">${t("tile.missing")}</div>`}
      ${edit ? html`<div class="tile-tools">
        <button aria-label=${t("tile.left")} onClick=${() => mv(i, -1)}>←</button>
        <button aria-label=${t("tile.size")} onClick=${() => resize(i)}>${x.size}</button>
        <button aria-label=${t("tile.right")} onClick=${() => mv(i, 1)}>→</button>
        <button aria-label=${t("common.remove")} onClick=${() => setTiles(tiles.filter((_, j) => j !== i))}>✕</button></div>` : null}
    </div>`)}</div>
    ${adding ? html`<${Modal} title=${t("tile.add")} onClose=${() => setAdding(false)}>
      ${!avail.length ? html`<p class="muted">${t("tile.all_added")}</p>` : null}
      ${[...new Set(avail.map(a => a.group))].map(g => html`<h3 class="small muted">${g}</h3><div class="row wrap" style="margin-bottom:10px">
        ${avail.filter(a => a.group === g).map(a => html`<button class="btn small" onClick=${() => setTiles([...tiles, { id: a.id, size: a.id.startsWith("w:") ? "M" : "S" }])}>${a.label}</button>`)}</div>`)}
      <div class="row"><span class="spacer"></span><button class="btn primary" onClick=${() => setAdding(false)}>${t("tile.done")}</button></div><//>` : null}
  </div>`;
}

// ------------------------------------------------------------------ réglages › Maison (administrateur)
export function MaisonSettings() {
  const [n, setN] = useState(null);
  const [code, setCode] = useState("");
  const [qr, setQr] = useState(null);
  const [err, setErr] = useState("");
  const [ha, setHa] = useState(null);
  const [haf, setHaf] = useState({ url: "", token: "" });
  const timer = useRef(null);
  const refresh = () => api("home/tuya").then(r => setN(r.devices.length)).catch(() => setN(0));
  useEffect(() => { refresh(); api("home/ha/config").then(c => { setHa(c); setHaf({ url: c.url || "", token: "" }); }).catch(() => {}); return () => clearInterval(timer.current); }, []);
  async function start(e) {
    e.preventDefault(); setErr("");
    try {
      const r = await api("home/tuya-login/start", { method: "POST", body: { user_code: code } });
      setQr(r);
      const until = Date.now() + 180000;
      clearInterval(timer.current);
      timer.current = setInterval(async () => {
        if (Date.now() > until) { clearInterval(timer.current); setQr(null); setErr(t("home.qr_expired")); return; }
        try {
          const p = await api("home/tuya-login/poll", { method: "POST", body: { user_code: code, token: r.token }, retrySudo: false });
          if (p.done) { clearInterval(timer.current); setQr(null); toast(t("home.keys_loaded", { n: p.count })); refresh(); loadHome(true); }
        } catch (x) { clearInterval(timer.current); setQr(null); setErr(errMsg(x)); }
      }, 3000);
    } catch (x) { if (x.message !== "cancelled") setErr(errMsg(x)); }
  }
  async function saveHa(e) {
    e.preventDefault();
    const body = { url: haf.url.trim() || null }; if (haf.token) body.token = haf.token;
    const r = await act(() => api("home/ha/config", { method: "PUT", body }));
    if (r) { setHa(r); setHaf({ url: r.url || "", token: "" }); toast(r.configured ? t("home.ha_ok", { msg: r.message || "ok" }) : t("common.saved")); loadHome(true); }
  }
  return html`<div class="stack">
    <div class="card"><div class="card-title"><${Icon} name="key" /><h2>${t("home.keys")}</h2><span class="spacer"></span>
      ${n !== null ? html`<span class="pill ${n ? "ok" : "warn"}">${t("home.keys_count", { n })}</span>` : null}</div>
      <p class="muted small">${t("home.keys_help")}</p><${Alert}>${err}<//>
      ${qr ? html`<div class="qrbox"><div class="qrimg" dangerouslySetInnerHTML=${{ __html: qr.svg }}></div>
          <p class="small">${t("home.qr_scan")}</p><p class="small faint">${t("home.qr_wait")}</p>
          <button class="btn small ghost" onClick=${() => { clearInterval(timer.current); setQr(null); }}>${t("sudo.cancel")}</button></div>`
        : html`<form class="row wrap" onSubmit=${start}><input style="max-width:220px" placeholder=${t("home.user_code")} aria-label=${t("home.user_code")} value=${code} onInput=${e => setCode(e.target.value)} />
          <button class="btn primary" disabled=${code.trim().length < 3}>${t("home.qr_start")}</button></form>`}
    </div>
    <div class="card"><div class="card-title"><h2>Home Assistant</h2><span class="spacer"></span>
      ${ha ? html`<span class="pill ${ha.configured ? "ok" : ""}">${ha.configured ? t("home.ha_on") : t("home.ha_off")}</span>` : null}</div>
      <p class="muted small">${t("home.ha_help")}</p>
      <form onSubmit=${saveHa} style="max-width:520px">
        <${Field} label=${t("home.ha_url")}><input placeholder="http://192.168.1.50:8123" value=${haf.url} onInput=${e => setHaf({ ...haf, url: e.target.value })} /><//>
        <${Field} label=${t("home.ha_token")} hint=${ha?.has_token ? t("home.ha_token_kept") : null}><input type="password" autocomplete="off" value=${haf.token} onInput=${e => setHaf({ ...haf, token: e.target.value })} /><//>
        <button class="btn primary">${t("common.save")}</button></form>
    </div></div>`;
}
