// Fiabilité : sauvegardes chiffrées, journal des coupures Internet, auto-surveillance.
import { html, useState, useEffect, t, api, errMsg, ApiError, Field, Alert, Modal, fmtDate, ago, fmtBytes, toast, Icon } from "./core.js";
import { fmtDur } from "./events_text.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}

async function getFile(path, fallbackName) {
  const r = await fetch("api/" + path, { credentials: "same-origin" });
  if (!r.ok) {
    let d = {}; try { d = (await r.json()).detail || {}; } catch { /* vide */ }
    throw new ApiError(r.status, typeof d === "object" ? d : { code: "unknown" });
  }
  const m = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob()); a.download = m ? m[1] : fallbackName; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  return true;
}

function dateOfName(n) {
  const m = /(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(n || "");
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]).getTime() / 1000 : null;
}

// ------------------------------------------------------------------ redémarrage après restauration
function Restarting() {
  const [msg, setMsg] = useState(t("bk.restarting"));
  useEffect(() => {
    let stop = false, seenDown = false, tries = 0;
    const poll = async () => {
      if (stop) return;
      tries++;
      try { const r = await fetch("healthz", { cache: "no-store" }); if (r.ok && (seenDown || tries > 8)) { location.reload(); return; } if (!r.ok) seenDown = true; }
      catch { seenDown = true; }
      if (tries > 60) setMsg(t("bk.restart_slow"));
      setTimeout(poll, 2000);
    };
    setTimeout(poll, 2500);
    return () => { stop = true; };
  }, []);
  return html`<${Modal} title=${t("bk.restore_title")} onClose=${() => {}}><p>${msg}</p><div class="progress"><span style="width:100%" class="indeterminate"></span></div><//>`;
}

// ------------------------------------------------------------------ choix du dossier sur la Freebox
function FolderPicker({ initial, onPick, onClose }) {
  const [path, setPath] = useState("/");
  const [dirs, setDirs] = useState(null);
  const [err, setErr] = useState("");
  const [sub, setSub] = useState("home-guardian");
  const open = p => { setDirs(null); setErr(""); api("backup/folders?path=" + encodeURIComponent(p)).then(r => { setPath(r.path); setDirs(r.dirs); }).catch(e => setErr(errMsg(e))); };
  useEffect(() => open("/"), []);
  const parts = path.split("/").filter(Boolean);
  const join = n => (path === "/" ? "" : path) + "/" + n;
  const target = sub.trim() ? join(sub.trim().replace(/[\/\\]/g, "")) : path;
  return html`<${Modal} title=${t("bk.pick_title")} onClose=${onClose}>
    <div class="row wrap small" style="gap:4px;margin-bottom:8px">
      <button class="btn small ghost" onClick=${() => open("/")}>${t("bk.root")}</button>
      ${parts.map((p, i) => html`<span class="faint">›</span><button class="btn small ghost" onClick=${() => open("/" + parts.slice(0, i + 1).join("/"))}>${p}</button>`)}</div>
    ${err ? html`<${Alert}>${err}<//>` : null}
    ${!dirs && !err ? html`<div class="faint">…</div>` : null}
    ${dirs ? html`<div class="pick-list">${dirs.length ? dirs.map(d => html`<button class="pick" onClick=${() => open(join(d))}>📁 ${d}</button>`) : html`<div class="small faint">${t("bk.no_dirs")}</div>`}</div>` : null}
    ${path !== "/" ? html`<${Field} label=${t("bk.subfolder")} hint=${t("bk.subfolder_help")}><input value=${sub} onInput=${e => setSub(e.target.value)} /><//>
      <p class="small">${t("bk.will_use")} <code>${target}</code></p>
      <div class="row"><span class="spacer"></span><button class="btn primary" onClick=${() => onPick(target)}>${t("bk.pick_this")}</button></div>`
      : html`<p class="small muted">${t("bk.pick_disk")}</p>`}
  <//>`;
}

// ------------------------------------------------------------------ réglages › sauvegarde
export function BackupSettings() {
  const [st, setSt] = useState(null);
  const [f, setF] = useState(null);
  const [pick, setPick] = useState(false);
  const [busy, setBusy] = useState("");
  const [restarting, setRestarting] = useState(false);
  const load = () => api("backup").then(r => { setSt(r); setF(f => f || r.settings); }).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); }, []);
  if (!st || !f) return html`<div class="faint">…</div>`;
  const dirty = JSON.stringify(f) !== JSON.stringify(st.settings);
  async function save(next = f) {
    const r = await act(() => api("backup/settings", { method: "PUT", body: next }), t("common.saved"));
    if (r) { setF(r); load(); }
  }
  async function runNow() {
    setBusy("run"); const r = await act(() => api("backup/run", { method: "POST" })); setBusy("");
    if (r) { toast(r.status === "ok" ? t("bk.done", { size: fmtBytes(r.bytes || 0) }) : t("err." + r.error), r.status === "ok" ? "" : "err"); load(); }
  }
  async function restore(name) {
    const when = dateOfName(name);
    if (!confirm(t("bk.restore_confirm", { when: when ? fmtDate(when) : name }))) return;
    setBusy("restore:" + name);
    const r = await act(() => api("backup/restore", { method: "POST", body: { name } }));
    setBusy("");
    if (r) setRestarting(true);
  }
  async function restoreFile(file) {
    if (!file || !confirm(t("bk.restore_confirm", { when: file.name }))) return;
    setBusy("file"); const r = await act(() => api("backup/restore-file", { method: "POST", body: file })); setBusy("");
    if (r) setRestarting(true);
  }
  const last = st.last_ok;
  return html`<div class="stack">
    ${restarting ? html`<${Restarting} />` : null}
    <div class="card"><div class="card-title"><${Icon} name="shield" /><h2>${t("bk.title")}</h2><span class="spacer"></span>
        <span class="pill ${last && Date.now() / 1000 - last.ts < 36 * 3600 ? "ok" : st.settings.enabled ? "warn" : ""}">${last ? t("bk.last", { when: ago(last.ts) }) : t("bk.never")}</span></div>
      <p class="small muted">${t("bk.intro")}</p>
      ${st.permission === false ? html`<${Alert} kind="warn">${t("bk.need_permission")}<//>` : null}
      ${st.freebox !== "connected" ? html`<${Alert} kind="warn">${t("bk.freebox_off")}<//>` : null}
      <label class="row small" style="gap:8px;margin:6px 0 12px"><input type="checkbox" checked=${f.enabled} disabled=${!f.folder}
        onChange=${e => setF({ ...f, enabled: e.target.checked })} />${t("bk.enable")}</label>
      <${Field} label=${t("bk.folder")} hint=${t("bk.folder_help")}>
        <div class="row" style="gap:8px"><input readonly value=${f.folder || ""} placeholder=${t("bk.folder_none")} style="flex:1" />
          <button class="btn small" disabled=${st.freebox !== "connected"} onClick=${() => setPick(true)}>${t("bk.choose")}</button></div><//>
      <div class="grid2">
        <${Field} label=${t("bk.hour")}><select value=${f.hour} onChange=${e => setF({ ...f, hour: +e.target.value })}>
          ${Array.from({ length: 24 }, (_, h) => html`<option value=${h}>${String(h).padStart(2, "0")}:00</option>`)}</select><//>
        <${Field} label=${t("bk.keep")} hint=${t("bk.keep_help")}><input type="number" min="1" max="90" value=${f.keep} onInput=${e => setF({ ...f, keep: +e.target.value || 1 })} /><//>
      </div>
      <div class="row wrap" style="gap:8px">
        <button class="btn primary small" disabled=${!dirty} onClick=${() => save()}>${t("common.save")}</button>
        <span class="spacer"></span>
        <button class="btn small" disabled=${!st.settings.folder || busy === "run" || st.freebox !== "connected"} onClick=${runNow}>${busy === "run" ? "…" : t("bk.run_now")}</button>
        <button class="btn small ghost" onClick=${() => act(() => getFile("backup/now", "home-guardian.hgbak"))}><${Icon} name="download" />${t("bk.download_now")}</button>
      </div>
      <p class="small faint" style="margin:10px 0 0">${t("bk.key_note")}</p>
    </div>

    ${st.settings.folder ? html`<div class="card"><div class="card-title"><h2>${t("bk.on_freebox")}</h2><span class="spacer"></span><span class="small muted mono">${st.settings.folder}</span></div>
      ${st.remote_error ? html`<${Alert}>${t("err." + st.remote_error)}<//>` : null}
      ${!st.remote.length && !st.remote_error ? html`<div class="small faint">${t("bk.none_yet")}</div>` : null}
      ${st.remote.length ? html`<table class="tbl small"><tbody>${st.remote.map(r => html`<tr>
        <td>${fmtDate(dateOfName(r.name))}</td><td class="muted">${fmtBytes(r.size)}</td><td style="text-align:right;white-space:nowrap">
        <button class="btn small ghost" aria-label=${t("bk.download")} onClick=${() => act(() => getFile("backup/file/" + encodeURIComponent(r.name), r.name))}><${Icon} name="download" /></button>
        <button class="btn small" disabled=${!!busy} onClick=${() => restore(r.name)}>${busy === "restore:" + r.name ? "…" : t("bk.restore")}</button></td></tr>`)}</tbody></table>` : null}
    </div>` : null}

    <div class="card"><h2>${t("bk.from_file")}</h2><p class="small muted">${t("bk.from_file_help")}</p>
      <input type="file" accept=".hgbak" disabled=${!!busy} onChange=${e => { restoreFile(e.target.files[0]); e.target.value = ""; }} /></div>

    ${st.history.length ? html`<div class="card"><h2>${t("bk.history")}</h2><table class="tbl small"><tbody>
      ${st.history.slice(0, 12).map(h => html`<tr><td>${fmtDate(h.ts)}</td><td class="muted">${t("bk.trig." + h.trigger)}${h.actor && h.trigger === "manual" ? " · " + h.actor : ""}</td>
        <td>${h.status === "ok" ? html`<span class="pill ok">${fmtBytes(h.bytes || 0)}</span>` : html`<span class="pill crit" title=${h.error}>${t("err." + h.error)}</span>`}</td>
        <td class="faint">${h.duration != null ? h.duration + " s" : ""}</td></tr>`)}</tbody></table></div>` : null}

    ${pick ? html`<${FolderPicker} onClose=${() => setPick(false)} onPick=${p => { setPick(false); const n = { ...f, folder: p, enabled: true }; setF(n); save(n); }} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ réglages › système : auto-surveillance
const DOT = { ok: "ok", off: "", warn: "warn", fail: "crit" };
export function HealthCard() {
  const [h, setH] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("system/health").then(setH).catch(e => toast(errMsg(e), "err")); }, []);
  if (!h) return html`<div class="card faint">…</div>`;
  const text = c => {
    const v = { ...c.values };
    if (v.ts) v.when = ago(v.ts);
    if (v.since) v.when = ago(v.since);
    if (v.error) { const k = "err." + v.error, s = t(k); if (s !== k) v.error = s; }
    const k = `health.${c.id}.${c.code}`, out = t(k, v);
    return out === k ? t("health.any." + c.code, v) : out;
  };
  return html`<div class="card"><div class="card-title"><${Icon} name="activity" /><h2>${t("health.title")}</h2><span class="spacer"></span>
      <span class="pill ${DOT[h.status]}">${t("health.st." + h.status)}</span></div>
    <p class="small muted">${t("health.intro")}</p>
    <table class="tbl small"><tbody>${h.checks.map(c => html`<tr><td style="width:1%"><span class="pill ${DOT[c.status]}" style="min-width:0;padding:2px 7px">${c.status === "ok" ? "✓" : c.status === "off" ? "–" : "!"}</span></td>
      <td style="white-space:nowrap"><b>${t("health.name." + c.id)}</b></td><td class=${c.status === "ok" || c.status === "off" ? "muted" : ""}>${text(c)}</td></tr>`)}</tbody></table>
    <div class="row" style="margin-top:8px"><span class="small faint">${h.checked ? t("health.checked", { when: ago(h.checked) }) : ""}</span><span class="spacer"></span>
      <button class="btn small" disabled=${busy} onClick=${async () => { setBusy(true); const r = await act(() => api("system/health", { method: "POST" })); setBusy(false); if (r) setH(r); }}>${t("health.check_now")}</button></div>
  </div>`;
}

// ------------------------------------------------------------------ réseau : journal des coupures
function Bars({ speeds, height = 44 }) {
  const vals = speeds.map(s => s.mbps ?? 0);
  if (vals.length < 2) return null;
  const max = Math.max(...vals) || 1, w = 100 / vals.length;
  return html`<svg viewBox="0 0 100 ${height}" preserveAspectRatio="none" style="width:100%;height:${height}px;display:block">
    ${speeds.map((s, i) => html`<rect x=${i * w + w * 0.15} width=${w * 0.7} y=${height - Math.max(1, (s.mbps ?? 0) / max * height)} height=${Math.max(1, (s.mbps ?? 0) / max * height)}
      fill=${s.slow ? "var(--warn, #b45309)" : "var(--accent)"} opacity=${s.slow ? 1 : 0.55}><title>${fmtDate(s.ts)} — ${s.mbps ?? "?"} Mbit/s</title></rect>`)}</svg>`;
}

export function OutagesCard({ admin }) {
  const [days, setDays] = useState(30);
  const [j, setJ] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = (d = days) => api("network/outages?days=" + d).then(setJ).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); const id = setInterval(() => load(), 60000); return () => clearInterval(id); }, [days]);
  if (!j) return html`<div class="card faint">…</div>`;
  const now = j.now || {};
  const live = j.ongoing ? html`<span class="pill crit">${t("out.now_down", { when: ago(j.ongoing.began) })}</span>`
    : now.status === "ok" ? html`<span class="pill ok">${t("out.now_ok")}</span>` : now.status ? html`<span class="pill warn">${t("out.kind." + now.status)}</span>` : null;
  async function measure() {
    setBusy(true); const r = await act(() => api("network/outages/speed", { method: "POST" })); setBusy(false);
    if (r) { toast(r.mbps != null ? t("out.measured", { mbps: r.mbps }) : t("out.measure_failed"), r.mbps != null ? "" : "err"); load(); }
  }
  return html`<div class="card"><div class="card-title"><${Icon} name="wifi" /><h2>${t("out.title")}</h2><span class="spacer"></span>${live}</div>
    <div class="kpis small" style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:4px 0 10px">
      <div><b>${j.availability.toFixed(j.availability >= 99.99 ? 2 : 3).replace(/\.?0+$/, "")} %</b><div class="faint">${t("out.availability")}</div></div>
      <div><b>${j.count}</b><div class="faint">${t("out.count")}</div></div>
      <div><b>${j.down_seconds ? fmtDur(j.down_seconds) : "0"}</b><div class="faint">${t("out.total")}</div></div>
      <div><b>${j.speed_median ?? "—"}</b><div class="faint">${t("out.median")}</div></div></div>
    ${j.speeds.length > 1 ? html`<div class="small faint" style="margin-bottom:2px">${t("out.speeds")}${j.slow_count ? " · " + t("out.slow_n", { n: j.slow_count }) : ""}</div><${Bars} speeds=${j.speeds} />` : null}
    ${j.outages.length ? html`<table class="tbl small" style="margin-top:10px"><tbody>${j.outages.slice(0, 8).map(o => html`<tr>
        <td>${fmtDate(o.began)}</td><td>${t("out.kind." + o.kind)}</td>
        <td style="text-align:right">${o.ended ? fmtDur(o.duration) : html`<span class="pill crit">${t("out.ongoing")}</span>`}${o.detail?.note === "interrupted" ? html` <span class="faint" title=${t("out.interrupted")}>*</span>` : null}</td></tr>`)}</tbody></table>`
      : html`<p class="small muted" style="margin:10px 0 0">${t("out.none", { n: days })}</p>`}
    <div class="row wrap" style="gap:8px;margin-top:10px">
      <select class="small" value=${days} onChange=${e => setDays(+e.target.value)}>${[7, 30, 90, 365].map(d => html`<option value=${d}>${t("out.days", { n: d })}</option>`)}</select>
      <span class="spacer"></span>
      <button class="btn small ghost" onClick=${() => act(() => getFile("network/outages.csv?days=" + Math.max(days, 90), "coupures-internet.csv"))}><${Icon} name="download" />${t("out.export")}</button>
      ${admin ? html`<button class="btn small" disabled=${busy} onClick=${measure}>${busy ? "…" : t("out.measure")}</button>` : null}
    </div>
    ${admin && j.settings ? html`<label class="row small muted" style="gap:8px;margin-top:8px">${t("out.every")}
      <select value=${j.settings.speed_every_h} onChange=${async e => { const v = +e.target.value; if (await act(() => api("network/outages/settings", { method: "PUT", body: { speed_every_h: v } }), t("common.saved"))) load(); }}>
        ${[0, 1, 2, 3, 6, 12, 24].map(h => html`<option value=${h}>${h ? t("out.every_h", { n: h }) : t("out.never")}</option>`)}</select></label>` : null}
    <p class="small faint" style="margin:8px 0 0">${t("out.help")}</p>
  </div>`;
}
