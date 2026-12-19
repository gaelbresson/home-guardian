// Maison (lot 8) : mode vacances, consommation électrique, capteurs de présence Alexa, assistant sur Telegram.
import { html, useState, useEffect, t, api, errMsg, Icon, Modal, Field, Alert, fmtDate, fmtTime, ago, toast } from "./core.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}
const eur = v => (v ?? 0).toLocaleString(document.documentElement.lang === "en" ? "en-GB" : "fr-FR", { style: "currency", currency: "EUR" });
const kwh = v => `${(v ?? 0).toLocaleString(undefined, { maximumFractionDigits: v < 10 ? 2 : 1 })} kWh`;

// ------------------------------------------------------------------ mode vacances
function VacationSettingsModal({ v, onClose, onSaved }) {
  const [f, setF] = useState({ lights: v.lights, auto: v.auto, auto_hours: v.auto_hours, report: v.report, report_hour: v.report_hour });
  const toggle = k => setF({ ...f, lights: f.lights.includes(k) ? f.lights.filter(x => x !== k) : [...f.lights, k] });
  async function save() { const r = await act(() => api("vacation/settings", { method: "PUT", body: f }), t("common.saved")); if (r) { onSaved(r); onClose(); } }
  return html`<${Modal} title=${t("vac.settings")} onClose=${onClose}>
    <h3 class="small muted">${t("vac.lights")}</h3><p class="small faint">${t("vac.lights_help")}</p>
    <div class="pick-list" style="max-height:220px">${v.candidates.map(c => html`<label class="row small" style="gap:8px;padding:6px 10px">
      <input type="checkbox" checked=${f.lights.includes(c.key)} onChange=${() => toggle(c.key)} />${c.name}${c.light ? "" : html` <span class="faint">(${t("vac.not_light")})</span>`}</label>`)}</div>
    <label class="row small" style="gap:8px;margin:6px 0"><input type="checkbox" checked=${f.auto} onChange=${e => setF({ ...f, auto: e.target.checked })} />${t("vac.auto")}</label>
    <${Field} label=${t("vac.auto_hours")}><input type="number" min="2" max="240" disabled=${!f.auto} value=${f.auto_hours} onInput=${e => setF({ ...f, auto_hours: +e.target.value || 24 })} /><//>
    <label class="row small" style="gap:8px;margin:6px 0"><input type="checkbox" checked=${f.report} onChange=${e => setF({ ...f, report: e.target.checked })} />${t("vac.report")}</label>
    <${Field} label=${t("vac.report_hour")}><select disabled=${!f.report} value=${f.report_hour} onChange=${e => setF({ ...f, report_hour: +e.target.value })}>
      ${Array.from({ length: 24 }, (_, h) => html`<option value=${h}>${String(h).padStart(2, "0")}:00</option>`)}</select><//>
    <div class="row"><span class="spacer"></span><button class="btn primary" onClick=${save}>${t("common.save")}</button></div>
  <//>`;
}

export function VacationCard({ admin }) {
  const [v, setV] = useState(null);
  const [edit, setEdit] = useState(false);
  const load = () => api("vacation").then(setV).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); const id = setInterval(load, 60000); return () => clearInterval(id); }, []);
  if (!v) return html`<div class="card faint">…</div>`;
  async function toggle() {
    if (!v.active && !confirm(t("vac.confirm_on"))) return;
    const r = await act(() => api("vacation", { method: "POST", body: { active: !v.active } }), v.active ? t("vac.off_done") : t("vac.on_done"));
    if (r) setV(r);
  }
  const now = Date.now() / 1000;
  return html`<div class="card"><div class="card-title"><span aria-hidden="true">🏖️</span><h2>${t("vac.title")}</h2><span class="spacer"></span>
      <span class="pill ${v.active ? "info" : ""}">${v.active ? t("vac.on_since", { when: ago(v.since) }) : t("vac.off")}</span></div>
    <p class="small muted">${v.active ? t("vac.active_help", { n: v.lights.length, s: v.switches }) : t("vac.help", { h: v.auto_hours })}</p>
    ${v.active && v.plan.length ? html`<table class="tbl small"><tbody>${v.plan.map(p => html`<tr><td>${p.name}</td><td class="muted">
      ${p.slots.length ? p.slots.map(([a, b]) => html`<span class="pill ${a <= now && now < b ? "ok" : ""}" style="margin-right:4px">${fmtTime(a)}–${fmtTime(b)}</span>`) : t("vac.rest")}</td></tr>`)}</tbody></table>` : null}
    ${!v.active && v.auto && v.empty_since ? html`<p class="small">${t("vac.auto_in", { when: fmtDate(v.empty_since + v.auto_hours * 3600) })}</p>` : null}
    <div class="row wrap" style="gap:8px;margin-top:8px">
      <button class="btn small ${v.active ? "" : "primary"}" onClick=${toggle}>${v.active ? t("vac.stop") : t("vac.start")}</button>
      <span class="spacer"></span>${admin ? html`<button class="btn small ghost" onClick=${() => setEdit(true)}><${Icon} name="settings" />${t("vac.settings")}</button>` : null}</div>
    ${edit ? html`<${VacationSettingsModal} v=${v} onClose=${() => setEdit(false)} onSaved=${setV} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ consommation électrique
function DailyBars({ daily, height = 40 }) {
  const max = Math.max(...daily.map(d => d.kwh), 0.001), w = 100 / daily.length;
  return html`<svg viewBox="0 0 100 ${height}" preserveAspectRatio="none" style="width:100%;height:${height}px;display:block">
    ${daily.map((d, i) => html`<rect x=${i * w + w * 0.15} width=${w * 0.7} y=${height - Math.max(0.5, d.kwh / max * height)} height=${Math.max(0.5, d.kwh / max * height)}
      fill="var(--accent)" opacity=${i === daily.length - 1 ? 1 : 0.55}><title>${new Date(d.day * 1000).toLocaleDateString()} — ${kwh(d.kwh)}</title></rect>`)}</svg>`;
}

function AlertsModal({ dev, onClose, onSaved, all }) {
  const a = dev.alerts || {};
  const [f, setF] = useState({ idle: { enabled: !!a.idle, watts: a.idle?.watts ?? 5, minutes: a.idle?.minutes ?? 120 },
                               away_on: { enabled: !!a.away_on, watts: a.away_on?.watts ?? 20, minutes: a.away_on?.minutes ?? 15 } });
  const set = (k, patch) => setF({ ...f, [k]: { ...f[k], ...patch } });
  async function save() {
    const alerts = Object.fromEntries(all.map(d => [d.id, d.alerts || {}]));
    alerts[dev.id] = f;
    const r = await act(() => api("energy/settings", { method: "PUT", body: { alerts } }), t("common.saved"));
    if (r) { onSaved(r); onClose(); }
  }
  const block = k => html`<div class="card" style="margin-bottom:10px;padding:12px">
    <label class="row small" style="gap:8px;font-weight:600"><input type="checkbox" checked=${f[k].enabled} onChange=${e => set(k, { enabled: e.target.checked })} />${t("en.alert." + k)}</label>
    <p class="small faint" style="margin:4px 0 8px">${t("en.alert." + k + "_help")}</p>
    <div class="grid2"><${Field} label=${t("en.watts")}><input type="number" min="0" max="5000" step="0.5" disabled=${!f[k].enabled} value=${f[k].watts} onInput=${e => set(k, { watts: +e.target.value })} /><//>
      <${Field} label=${t("en.minutes")}><input type="number" min="5" max="2880" disabled=${!f[k].enabled} value=${f[k].minutes} onInput=${e => set(k, { minutes: +e.target.value || 5 })} /><//></div></div>`;
  return html`<${Modal} title=${t("en.alerts_for", { name: dev.name })} onClose=${onClose}>
    ${block("idle")}${block("away_on")}
    <div class="row"><span class="spacer"></span><button class="btn primary" onClick=${save}>${t("common.save")}</button></div><//>`;
}

export function EnergyCard({ admin }) {
  const [e, setE] = useState(null);
  const [alertsFor, setAlertsFor] = useState(null);
  const [price, setPrice] = useState("");
  const load = () => api("energy").then(r => { setE(r); setPrice(String(r.price)); }).catch(x => toast(errMsg(x), "err"));
  useEffect(() => { load(); const id = setInterval(load, 60000); return () => clearInterval(id); }, []);
  if (!e) return html`<div class="card faint">…</div>`;
  if (!e.devices.length) return null;
  async function savePrice() {
    const v = parseFloat(String(price).replace(",", "."));
    if (!(v >= 0)) return toast(t("err.invalid_value"), "err");
    const r = await act(() => api("energy/settings", { method: "PUT", body: { price: v } }), t("common.saved"));
    if (r) setE(r);
  }
  return html`<div class="card"><div class="card-title"><${Icon} name="plug" /><h2>${t("en.title")}</h2><span class="spacer"></span>
      <span class="small muted">${t("en.month_total", { kwh: kwh(e.total_kwh), eur: eur(e.total_eur) })}</span></div>
    ${e.devices.map(d => html`<div style="padding:8px 0;border-top:1px solid var(--line)">
      <div class="row small" style="gap:8px"><b>${d.name}</b>
        <span class="pill ${d.watts > 0 ? "ok" : ""}">${d.watts == null ? "—" : `${d.watts} W`}</span>
        ${d.alerts?.idle || d.alerts?.away_on ? html`<span class="faint" title=${t("en.alerts_on")}>🔔</span>` : null}
        <span class="spacer"></span>
        ${admin ? html`<button class="btn small ghost" onClick=${() => setAlertsFor(d)}>${t("en.alerts")}</button>` : null}</div>
      <div class="small muted" style="margin:2px 0 4px">${t("en.line", { today: kwh(d.today_kwh), te: eur(d.today_eur), week: kwh(d.week_kwh), we: eur(d.week_eur), month: kwh(d.month_kwh), me: eur(d.month_eur) })}</div>
      <${DailyBars} daily=${d.daily} /></div>`)}
    ${admin ? html`<div class="row small" style="gap:8px;margin-top:10px;border-top:1px solid var(--line);padding-top:10px">${t("en.price")}
      <input style="width:90px" inputmode="decimal" value=${price} onInput=${x => setPrice(x.target.value)} /> €/kWh
      <button class="btn small" disabled=${String(e.price) === price} onClick=${savePrice}>${t("common.save")}</button></div>` : null}
    <p class="small faint" style="margin:8px 0 0">${t("en.help")}</p>
    ${alertsFor ? html`<${AlertsModal} dev=${alertsFor} all=${e.devices} onClose=${() => setAlertsFor(null)} onSaved=${setE} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ Alexa : capteurs de présence
export function AlexaPresenceCard() {
  const [s, setS] = useState(null);
  const [cid, setCid] = useState(""), [sec, setSec] = useState("");
  const load = () => api("alexa/presence").then(setS).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); }, []);
  if (!s) return html`<div class="card faint">…</div>`;
  const put = async body => { const r = await act(() => api("alexa/presence", { method: "PUT", body }), t("common.saved")); if (r) setS(r); };
  async function saveClient(ev) {
    ev.preventDefault();
    const r = await act(() => api("alexa/presence/client", { method: "PUT", body: { client_id: cid.trim(), client_secret: sec.trim() } }), t("common.saved"));
    if (r) { setS(r); setCid(""); setSec(""); }
  }
  const status = !s.enabled ? ["", t("ap.st_off")] : !s.client_set ? ["warn", t("ap.st_client")] : !s.granted ? ["warn", t("ap.st_grant")] : ["ok", t("ap.st_ok")];
  return html`<div class="card"><div class="card-title"><${Icon} name="mic" /><h2>${t("ap.title")}</h2><span class="spacer"></span><span class="pill ${status[0]}">${status[1]}</span></div>
    <p class="small muted">${t("ap.intro")}</p>
    <label class="row small" style="gap:8px;margin:4px 0"><input type="checkbox" checked=${s.enabled} onChange=${e => put({ enabled: e.target.checked })} />${t("ap.enable")}</label>
    <label class="row small" style="gap:8px;margin:4px 0 10px"><input type="checkbox" disabled=${!s.enabled} checked=${s.persons} onChange=${e => put({ persons: e.target.checked })} />${t("ap.persons")}</label>
    ${s.enabled && s.sensors.length ? html`<div class="small" style="margin-bottom:10px">${s.sensors.map(x => html`<span class="pill ${x.detected ? "ok" : ""}" style="margin:0 4px 4px 0">${x.name}</span>`)}</div>` : null}
    ${s.enabled ? html`<ol class="small steps">
      <li>${t("ap.s1")}</li><li>${t("ap.s2")}</li>
      <li><form class="row wrap" style="gap:6px;margin:6px 0" onSubmit=${saveClient}>
        <input style="flex:1;min-width:200px" placeholder="Alexa Client Id (amzn1.application-oa2-client.…)" value=${cid} onInput=${e => setCid(e.target.value)} autocomplete="off" />
        <input style="flex:1;min-width:160px" type="password" placeholder="Alexa Client Secret" value=${sec} onInput=${e => setSec(e.target.value)} autocomplete="new-password" />
        <button class="btn small primary" disabled=${!cid.trim() || !sec.trim()}>${t("common.save")}</button></form>
        ${s.client_set ? html`<span class="faint">${t("ap.client_saved")}</span>` : null}</li>
      <li>${t("ap.s4")}</li><li>${t("ap.s5")}</li></ol>` : null}
    ${s.granted ? html`<div class="row small" style="gap:8px"><span class="muted">${s.last_report ? t("ap.last", { when: ago(s.last_report) }) : t("ap.granted", { when: ago(s.granted_at) })}</span><span class="spacer"></span>
      <button class="btn small" onClick=${async () => { const r = await act(() => api("alexa/presence/test", { method: "POST" })); if (r) { toast(t("ap.sent", { n: r.sent }), r.sent ? "" : "err"); load(); } }}>${t("ap.test")}</button></div>` : null}
    ${s.last_error ? html`<${Alert} kind="warn">${t("ap.error", { msg: s.last_error })}<//>` : null}
  </div>`;
}

// ------------------------------------------------------------------ assistant sur Telegram
export function TelegramAssistantCard() {
  const [s, setS] = useState(null);
  useEffect(() => { api("auto/telegram").then(setS).catch(() => {}); }, []);
  if (!s) return null;
  return html`<div class="card"><div class="card-title"><${Icon} name="send" /><h2>${t("tgai.title")}</h2></div>
    <label class="row small" style="gap:8px"><input type="checkbox" checked=${s.assistant} disabled=${!s.configured}
      onChange=${async e => { const v = e.target.checked; if (await act(() => api("auto/telegram/assistant", { method: "PUT", body: { enabled: v } }), t("common.saved"))) setS({ ...s, assistant: v }); }} />${t("tgai.enable")}</label>
    <p class="small muted" style="margin:6px 0 0">${s.configured ? t("tgai.help") : t("tgai.no_bot")}</p></div>`;
}
