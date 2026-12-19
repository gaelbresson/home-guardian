// Capteurs (lot 9) : objets qui émettent des mesures, reconnus seuls, connectés en un clic.
import { html, useState, useEffect, t, api, errMsg, Icon, Modal, Field, Alert, ago, toast } from "./core.js";

const PRESENCE = ["presence", "occupancy", "motion", "moving"];
const STATUS_PILL = { online: "ok", offline: "crit", auth: "warn", pending: "", error: "warn" };

export function sensorValue(s) {
  const v = s.value;
  if (v === null || v === undefined) return "—";
  if (s.kind === "binary") return PRESENCE.includes(s.device_class) ? t(v ? "sens.present" : "sens.absent") : t(v ? "sens.yes" : "sens.no");
  if (s.kind === "number") {
    const n = Number(v).toLocaleString(document.documentElement.lang === "en" ? "en-GB" : "fr-FR",
      { maximumFractionDigits: s.decimals ?? 2 });
    return s.unit ? `${n} ${s.unit}` : n;
  }
  return String(v);
}

function ConnectModal({ cand, dev, onClose, onDone }) {
  const [key, setKey] = useState(""), [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  const name = cand?.name || dev?.display_name;
  async function submit(ev) {
    ev.preventDefault(); setErr(""); setBusy(true);
    try {
      if (cand) {
        const r = await api("sensors/devices", { method: "POST", body: { mac: cand.mac, key: key.trim() || null } });
        toast(t("sens.connected", { name: r.name || name, n: r.visible })); onDone(r.view);
      } else {
        onDone(await api(`sensors/devices/${dev.mac}`, { method: "PUT", body: { key: key.trim() } }));
        toast(t("common.saved"));
      }
      onClose();
    } catch (e) { if (e.message !== "cancelled") setErr(errMsg(e)); }
    setBusy(false);
  }
  return html`<${Modal} title=${t("sens.connect_title", { name })} onClose=${onClose}>
    <form onSubmit=${submit}>
      <${Alert}>${err}<//>
      ${cand ? html`<p class="small muted">${cand.label} · ${cand.ip || "—"}</p>` : null}
      <${Field} label=${t("sens.key")} hint=${t("sens.key_help", { hint: cand?.key_hint || "api: encryption: key" })}>
        <input value=${key} onInput=${e => setKey(e.target.value)} autocomplete="off" spellcheck="false" placeholder="xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx=" /><//>
      <div class="row"><span class="spacer"></span><button class="btn primary" disabled=${busy || (!cand && !key.trim())}>${busy ? "…" : cand ? t("sens.connect") : t("sens.save_key")}</button></div>
    </form><//>`;
}

function SensorRow({ s, admin, onChanged }) {
  async function toggleHidden() {
    try { await api(`sensors/${s.id}`, { method: "PATCH", body: { hidden: !s.hidden } }); onChanged(); }
    catch (e) { toast(errMsg(e), "err"); }
  }
  const active = s.kind === "binary" && s.value === true;
  return html`<div class="row small" style="gap:8px;padding:4px 0;${s.hidden ? "opacity:.6" : ""}">
    <span>${s.display_name}</span><span class="spacer"></span>
    <span class=${s.kind === "binary" ? `pill ${active ? "ok" : ""}` : "mono"} title=${s.changed_ts ? t("sens.since", { when: ago(s.changed_ts) }) : ""}>${sensorValue(s)}</span>
    ${admin ? html`<button class="btn small ghost" title=${s.hidden ? t("sens.show") : t("sens.hide") + " — " + t("sens.hidden_note")} onClick=${toggleHidden}>${s.hidden ? t("sens.show") : t("sens.hide")}</button>` : null}
  </div>`;
}

function SensorDevice({ d, admin, reload, setView }) {
  const [all, setAll] = useState(false), [keyFor, setKeyFor] = useState(false);
  const shown = d.sensors.filter(s => all || !s.hidden), hidden = d.sensors.filter(s => s.hidden).length;
  const st = d.enabled ? d.status : "paused";
  async function put(body) { try { setView(await api(`sensors/devices/${d.mac}`, { method: "PUT", body })); } catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); } }
  async function remove() {
    if (!confirm(t("sens.remove_confirm", { name: d.display_name }))) return;
    try { setView(await api(`sensors/devices/${d.mac}`, { method: "DELETE" })); } catch (e) { toast(errMsg(e), "err"); }
  }
  return html`<div class="card"><div class="card-title"><${Icon} name="activity" /><h2>${d.display_name}</h2><span class="spacer"></span>
      <span class="pill ${d.enabled ? STATUS_PILL[d.status] ?? "" : ""}" title=${d.error ? t("err.sensor_" + d.error) : ""}>${d.enabled ? t("sens.st." + st) : t("sens.paused")}</span></div>
    <div class="small faint" style="margin-bottom:6px">${[d.kind === "esphome" ? "ESPHome" : d.kind, d.model, d.version, d.host].filter(Boolean).join(" · ")}</div>
    ${d.enabled && d.status === "auth" && d.error ? html`<${Alert} kind="warn">${t("err.sensor_" + d.error)}<//>` : null}
    ${shown.map(s => html`<${SensorRow} key=${s.id} s=${s} admin=${admin} onChanged=${reload} />`)}
    ${admin ? html`<div class="row wrap small" style="gap:8px;margin-top:8px;border-top:1px solid var(--line);padding-top:8px">
      ${hidden ? html`<button class="btn small ghost" onClick=${() => setAll(!all)}>${all ? t("sens.show_less") : t("sens.show_all", { n: hidden })}</button>` : null}
      <span class="spacer"></span>
      <button class="btn small ghost" onClick=${() => setKeyFor(true)}><${Icon} name="key" />${t("sens.change_key")}</button>
      <button class="btn small ghost" onClick=${() => put({ enabled: !d.enabled })}>${d.enabled ? t("sens.pause") : t("sens.resume")}</button>
      <button class="btn small ghost" onClick=${remove}>${t("sens.remove")}</button></div>` : null}
    ${keyFor ? html`<${ConnectModal} dev=${d} onClose=${() => setKeyFor(false)} onDone=${setView} />` : null}
  </div>`;
}

export function SensorsSection({ admin }) {
  const [v, setV] = useState(null), [connect, setConnect] = useState(null);
  const load = () => api("sensors").then(setV).catch(() => {});
  useEffect(() => { load(); const id = setInterval(() => { if (!document.hidden) load(); }, 5000); return () => clearInterval(id); }, []);
  if (!v || (!v.devices.length && !v.candidates.length && !admin)) return null;
  return html`<section class="sect"><h2>${t("sens.title")}</h2>
    <p class="small muted">${t("sens.intro")}</p>
    ${v.devices.length ? html`<div class="grid2">${v.devices.map(d => html`<${SensorDevice} key=${d.mac} d=${d} admin=${admin} reload=${load} setView=${setV} />`)}</div>`
      : !v.candidates.length ? html`<div class="card"><div class="empty small">${t("sens.empty")}</div></div>` : null}
    ${admin && v.candidates.length ? html`<div class="card" style="margin-top:12px"><div class="card-title"><${Icon} name="plus" /><h2>${t("sens.detected")}</h2></div>
      <p class="small faint">${t("sens.detected_help")}</p>
      ${v.candidates.map(c => html`<div class="row small" key=${c.mac} style="gap:8px;padding:6px 0;border-top:1px solid var(--line)">
        <b>${c.name}</b><span class="pill info">${c.label}</span><span class="faint">${c.ip || "—"}</span><span class="spacer"></span>
        <button class="btn small primary" disabled=${!c.active} onClick=${() => setConnect(c)}>${t("sens.connect")}</button></div>`)}</div>` : null}
    ${connect ? html`<${ConnectModal} cand=${connect} onClose=${() => setConnect(null)} onDone=${setV} />` : null}
  </section>`;
}
