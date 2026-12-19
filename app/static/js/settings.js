// Réglages : profil, sécurité, comptes, Freebox, journal, système.
import { html, useState, useEffect, t, api, errMsg, store, useStore, setLang, loadAuth, applyPrefs,
         Field, Alert, Modal, fmtDate, ago, fmtBytes, toast, copy, Icon } from "./core.js";
import { MfaSetup } from "./auth.js";
import { MaisonSettings } from "./maison.js";
import { NotifySettings } from "./auto.js";
import { AssistantSettings } from "./assistant.js";
import { AlexaSettings } from "./alexa.js";
import { BackupSettings, HealthCard } from "./reliability.js";

const ACCENTS = { blue: "#1f5fbf", teal: "#0f766e", green: "#1a7f37", amber: "#b45309", rose: "#be185d", violet: "#6d28d9", slate: "#334155" };

export function Settings({ user, tab }) {
  const admin = user.role === "admin";
  const tabs = [["profile", "set.profile"], ["security", "set.security"], ["notify", "set.notify"],
    ...(admin ? [["accounts", "set.accounts"], ["freebox", "set.freebox"], ["maison", "nav.maison"], ["assistant", "nav.assistant"], ["alexa", "set.alexa"], ["backup", "set.backup"], ["import", "set.import"], ["audit", "set.audit"], ["system", "set.system"]] : [])];
  const cur = tabs.some(([k]) => k === tab) ? tab : "profile";
  const View = { profile: Profile, security: Security, accounts: Accounts, freebox: FreeboxTab, maison: MaisonSettings, notify: NotifySettings, assistant: AssistantSettings, alexa: AlexaSettings, backup: BackupSettings, import: ImportTab, audit: Audit, system: System }[cur];
  return html`<div>
    <div class="head"><h1>${t("set.title")}</h1></div>
    <nav class="tabs">${tabs.map(([k, l]) => html`<a href="#/settings/${k}" class=${cur === k ? "on" : ""} aria-current=${cur === k ? "page" : null}>${t(l)}</a>`)}</nav>
    <${View} user=${user} />
  </div>`;
}

async function action(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}

// ------------------------------------------------------------------ profil
function Profile({ user }) {
  const lang = useStore(s => s.lang);
  const prefs = user.prefs || {};
  async function save(patch) {
    const r = await action(() => api("me/prefs", { method: "PUT", body: patch }));
    if (!r) return;
    if (patch.lang) await setLang(patch.lang);
    store.set(s => ({ auth: { ...s.auth, user: { ...s.auth.user, prefs: r.prefs, lang: r.lang } } }));
  }
  const seg = (key, values) => html`<div class="seg">${values.map(v => html`<button class=${(prefs[key] || values[0]) === v ? "on" : ""}
      aria-pressed=${(prefs[key] || values[0]) === v} onClick=${() => save({ [key]: v })}>${t(`set.${key}.${v}`)}</button>`)}</div>`;
  return html`<div class="stack">
    <div class="card"><h2>${t("set.profile")}</h2>
      <dl class="kv" style="margin-bottom:16px"><dt>${t("auth.username")}</dt><dd>${user.username}</dd><dt>${t("common.role")}</dt><dd>${t("role." + user.role)}</dd></dl>
      <${Field} label=${t("set.language")}><div class="seg">${["fr", "en"].map(l => html`<button class=${lang === l ? "on" : ""} aria-pressed=${lang === l} onClick=${() => save({ lang: l })}>${l === "fr" ? "Français" : "English"}</button>`)}</div><//>
      <${Field} label=${t("set.theme")}>${seg("theme", ["auto", "light", "dark"])}<//>
      <${Field} label=${t("set.density")}>${seg("density", ["comfortable", "compact"])}<//>
      <${Field} label=${t("set.accent")}><div class="swatches">${Object.entries(ACCENTS).map(([k, c]) => html`<button class="swatch ${(prefs.accent || "blue") === k ? "on" : ""}"
          style=${"background:" + c} aria-label=${k} aria-pressed=${(prefs.accent || "blue") === k} onClick=${() => save({ accent: k })}></button>`)}</div><//>
    </div>
    <${PasswordCard} />
  </div>`;
}

function PasswordCard() {
  const [f, setF] = useState({ current: "", new: "" });
  const [err, setErr] = useState("");
  async function submit(e) {
    e.preventDefault(); setErr("");
    try { await api("me/password", { method: "POST", body: f }); toast(t("set.pw_changed")); setF({ current: "", new: "" }); }
    catch (x) { setErr(errMsg(x)); }
  }
  return html`<div class="card"><h2>${t("set.password")}</h2><${Alert}>${err}<//>
    <form onSubmit=${submit} style="max-width:420px">
      <${Field} label=${t("set.pw_current")}><input type="password" autocomplete="current-password" required value=${f.current} onInput=${e => setF({ ...f, current: e.target.value })} /><//>
      <${Field} label=${t("set.pw_new")} hint=${t("auth.pw_rule")}><input type="password" autocomplete="new-password" required minlength="10" value=${f.new} onInput=${e => setF({ ...f, new: e.target.value })} /><//>
      <button class="btn primary">${t("set.pw_change")}</button>
    </form></div>`;
}

// ------------------------------------------------------------------ sécurité
function Security({ user }) {
  const [sessions, setSessions] = useState([]);
  const [tokens, setTokens] = useState([]);
  const [newToken, setNewToken] = useState(null);
  const [tokName, setTokName] = useState("");
  const [codes, setCodes] = useState(null);
  const [setup, setSetup] = useState(false);
  const load = () => { api("me/sessions").then(setSessions).catch(() => {}); api("me/tokens").then(setTokens).catch(() => {}); };
  useEffect(load, []);
  return html`<div class="stack">
    <div class="card"><div class="card-title"><${Icon} name="shield" /><h2>${t("set.mfa")}</h2><span class="spacer"></span>
      <span class="pill ${user.mfa_enabled ? "ok" : "warn"}">${user.mfa_enabled ? t("mfa.enabled") : t("mfa.disabled")}</span></div>
      ${!user.mfa_enabled ? (setup ? html`<div style="max-width:420px"><${MfaSetup} onDone=${() => setSetup(false)} /></div>`
                                  : html`<button class="btn primary" onClick=${() => setSetup(true)}>${t("mfa.start")}</button>`)
        : html`<div class="row">
            <button class="btn" onClick=${async () => { const r = await action(() => api("me/recovery-codes", { method: "POST" })); if (r) setCodes(r.recovery_codes); }}>${t("mfa.regenerate")}</button>
            ${user.role !== "admin" ? html`<button class="btn danger" onClick=${async () => { if (await action(() => api("me/totp/disable", { method: "POST" }), t("set.saved"))) loadAuth(); }}>${t("mfa.disable")}</button>` : null}
          </div>`}
      ${codes ? html`<div style="margin-top:14px"><p class="small muted">${t("mfa.codes_help")}</p><div class="codes mono">${codes.map(c => html`<span>${c}</span>`)}</div>
        <button class="btn small" style="margin-top:8px" onClick=${() => copy(codes.join("\n"))}>${t("mfa.copy")}</button></div>` : null}
    </div>

    <div class="card"><h2>${t("set.sessions")}</h2><div class="tbl"><table>
      <tbody>${sessions.map(s => html`<tr><td><div>${(s.ua || "?").replace(/\(.*?\)/, "").slice(0, 60)}</div>
          <div class="small faint">${s.ip || ""} · ${ago(s.last_seen)}</div></td>
        <td style="text-align:right">${s.current ? html`<span class="pill info">${t("set.current_session")}</span>`
          : html`<button class="btn small" onClick=${async () => { await action(() => api("me/sessions/" + s.id, { method: "DELETE" })); load(); }}>${t("set.revoke")}</button>`}</td></tr>`)}</tbody>
    </table></div></div>

    <div class="card"><div class="card-title"><${Icon} name="key" /><h2>${t("set.tokens")}</h2></div>
      <p class="small muted">${t("set.tokens_help")}</p>
      ${newToken ? html`<div class="alert ok">${t("set.token_shown")}<div class="row" style="margin-top:6px"><code style="word-break:break-all">${newToken}</code>
        <button class="btn small" onClick=${() => copy(newToken)}>${t("mfa.copy")}</button></div></div>` : null}
      <form class="row" style="margin-bottom:10px" onSubmit=${async e => { e.preventDefault(); const r = await action(() => api("me/tokens", { method: "POST", body: { name: tokName } })); if (r) { setNewToken(r.token); setTokName(""); load(); } }}>
        <input type="text" style="max-width:260px" placeholder=${t("set.token_name")} aria-label=${t("set.token_name")} required maxlength="40" value=${tokName} onInput=${e => setTokName(e.target.value)} />
        <button class="btn"><${Icon} name="plus" />${t("set.token_create")}</button></form>
      ${tokens.length ? html`<div class="tbl"><table><tbody>${tokens.map(k => html`<tr><td><b>${k.name}</b><div class="small faint">${t("set.last_used")} ${k.last_used ? ago(k.last_used) : t("set.never")}</div></td>
        <td style="text-align:right"><button class="btn small danger" onClick=${async () => { await action(() => api("me/tokens/" + k.id, { method: "DELETE" })); load(); }}>${t("set.delete")}</button></td></tr>`)}</tbody></table></div>` : null}
    </div>
  </div>`;
}

// ------------------------------------------------------------------ comptes (admin)
function Accounts({ user }) {
  const [data, setData] = useState({ users: [], invites: [] });
  const [role, setRole] = useState("member");
  const [invite, setInvite] = useState(null);
  const load = () => api("accounts").then(setData).catch(e => toast(errMsg(e), "err"));
  useEffect(load, []);
  const signup = location.origin + location.pathname + "#signup";
  return html`<div class="stack">
    <div class="card"><h2>${t("acc.invite")}</h2>
      <div class="row"><span class="muted small">${t("acc.invite_role")}</span>
        <div class="seg">${["member", "admin"].map(r => html`<button class=${role === r ? "on" : ""} aria-pressed=${role === r} onClick=${() => setRole(r)}>${t("role." + r)}</button>`)}</div>
        <button class="btn primary" onClick=${async () => { const r = await action(() => api("accounts/invite", { method: "POST", body: { role } })); if (r) { setInvite(r); load(); } }}>${t("acc.invite")}</button></div>
      ${invite ? html`<div class="alert info" style="margin-top:12px">${t("acc.invite_code")} <b class="mono" style="font-size:16px">${invite.code}</b>
        <button class="btn small" style="margin-left:8px" onClick=${() => copy(invite.code)}>${t("mfa.copy")}</button>
        <div class="small" style="margin-top:6px">${t("acc.invite_link")} <code>${signup}</code></div></div>` : null}
      ${data.invites.length ? html`<p class="small muted" style="margin:12px 0 0">${t("acc.pending_invites")} ${data.invites.length}
        <button class="btn small ghost" onClick=${async () => { await action(() => api("accounts/invites", { method: "DELETE" })); load(); }}>${t("acc.clear_invites")}</button></p>` : null}
    </div>
    <div class="card"><h2>${t("acc.users")}</h2><div class="tbl"><table>
      <thead><tr><th>${t("auth.username")}</th><th>${t("common.role")}</th><th>${t("set.mfa")}</th><th>${t("acc.last_login")}</th><th></th></tr></thead>
      <tbody>${data.users.map(u => html`<tr>
        <td><b>${u.username}</b>${u.self ? html` <span class="faint small">(${t("acc.you")})</span>` : null}</td>
        <td>${t("role." + u.role)}</td>
        <td><span class="pill ${u.mfa_enabled ? "ok" : "warn"}">${u.mfa_enabled ? t("mfa.enabled") : t("mfa.disabled")}</span></td>
        <td class="small muted">${u.last_login ? ago(u.last_login) : "—"}</td>
        <td style="text-align:right">${u.self ? null : html`<div class="row" style="justify-content:flex-end">
          <button class="btn small" onClick=${async () => { await action(() => api(`accounts/${u.id}/role`, { method: "PUT", body: { role: u.role === "admin" ? "member" : "admin" } }), t("set.saved")); load(); }}>${u.role === "admin" ? t("acc.make_member") : t("acc.make_admin")}</button>
          ${u.mfa_enabled ? html`<button class="btn small" onClick=${async () => { if (confirm(t("acc.reset_confirm", { name: u.username }))) { await action(() => api(`accounts/${u.id}/reset-mfa`, { method: "POST" }), t("set.saved")); load(); } }}>${t("acc.reset_mfa")}</button>` : null}
          <button class="btn small danger" onClick=${async () => { if (confirm(t("acc.delete_confirm", { name: u.username }))) { await action(() => api(`accounts/${u.id}`, { method: "DELETE" })); load(); } }}>${t("set.delete")}</button></div>`}</td>
      </tr>`)}</tbody></table></div></div>
  </div>`;
}

// ------------------------------------------------------------------ Freebox (admin)
function FreeboxTab() {
  const fb = useStore(s => s.freebox);
  useEffect(() => { api("freebox/status").then(x => store.set({ freebox: x })).catch(() => {}); }, []);
  if (!fb) return html`<div class="card faint">…</div>`;
  const perms = Object.entries(fb.permissions || {}).filter(([, v]) => v).map(([k]) => k);
  return html`<div class="stack"><div class="card">
    <div class="card-title"><${Icon} name="router" /><h2>Freebox</h2><span class="spacer"></span>
      <span class="pill ${fb.state === "connected" ? "ok" : fb.state === "unpaired" || fb.state === "pairing" ? "warn" : "crit"}">${t("fbx.state." + fb.state)}</span></div>
    <dl class="kv">
      <dt>${t("fbx.model")}</dt><dd>${fb.model || "—"}</dd>
      <dt>${t("fbx.api")}</dt><dd>${fb.api_version || "—"}</dd>
      <dt>${t("fbx.url")}</dt><dd class="mono">${fb.url}</dd>
      <dt>${t("home.realtime")}</dt><dd><span class="dot ${fb.realtime ? "ok live" : "warn"}"></span> ${fb.realtime ? t("home.realtime_on") : t("home.realtime_off")}</dd>
      ${fb.last_realtime_message ? html`<dt>${t("fbx.last_rt")}</dt><dd>${ago(fb.last_realtime_message)}</dd>` : null}
      ${perms.length ? html`<dt>${t("fbx.permissions")}</dt><dd class="small">${perms.join(", ")}</dd>` : null}
    </dl>
    ${fb.state === "connected" && !(fb.permissions || {}).settings ? html`<div class="alert warn" style="margin-top:12px">${t("fbx.perm_hint")}</div>` : null}
    ${fb.state === "pairing" ? html`<div class="alert info" style="margin-top:12px">${t("fbx.pair_wait")}</div>` : null}
    ${fb.error && fb.state !== "connected" ? html`<div class="alert err" style="margin-top:12px">${fb.error}</div>` : null}
    <div class="row" style="margin-top:14px">
      ${!fb.paired ? html`<button class="btn primary" disabled=${fb.state === "pairing"} onClick=${() => action(() => api("freebox/pair", { method: "POST" }))}>${t("fbx.pair")}</button>`
        : html`<button class="btn danger" onClick=${async () => { if (confirm(t("fbx.unpair_confirm"))) await action(() => api("freebox/pair", { method: "DELETE" })); }}>${t("fbx.unpair")}</button>`}
    </div>
    ${!fb.paired ? html`<p class="small muted" style="margin:12px 0 0">${t("fbx.pair_hint")}</p>` : null}
  </div></div>`;
}

// ------------------------------------------------------------------ journal (admin)
function Audit() {
  const [rows, setRows] = useState([]);
  useEffect(() => { api("audit?limit=200").then(setRows).catch(e => toast(errMsg(e), "err")); }, []);
  return html`<div class="card"><div class="tbl"><table>
    <thead><tr><th>${t("audit.when")}</th><th>${t("audit.who")}</th><th>${t("audit.action")}</th><th>${t("audit.target")}</th><th>${t("audit.result")}</th></tr></thead>
    <tbody>${rows.map(r => html`<tr><td class="small" title=${fmtDate(r.ts)}>${ago(r.ts)}</td><td>${r.actor}<div class="small faint">${r.source}${r.ip ? " · " + r.ip : ""}</div></td>
      <td class="mono small">${r.action}</td><td>${r.target || ""}</td>
      <td><span class="pill ${r.result === "ok" ? "ok" : "crit"}">${r.result}</span></td></tr>`)}</tbody></table></div></div>`;
}

// ------------------------------------------------------------------ système (admin)
function System() {
  const [s, setS] = useState(null);
  const [probe, setProbe] = useState(null);
  useEffect(() => { api("system/status").then(setS).catch(e => toast(errMsg(e), "err")); api("devices/status").then(setProbe).catch(() => {}); }, []);
  if (!s) return html`<div class="card faint">…</div>`;
  return html`<div class="stack">
  <${HealthCard} />
  ${probe ? html`<div class="card"><h2>${t("sys.probe_title")}</h2>
    <label class="check"><input type="checkbox" checked=${probe.probe_enabled} onChange=${async e => { const v = e.target.checked; if (await action(() => api("devices/settings/probe", { method: "PUT", body: { enabled: v } }), t("set.saved"))) setProbe({ ...probe, probe_enabled: v }); }} /> ${t("sys.probe_toggle")}</label>
    <p class="small muted" style="margin:0">${t("sys.probe_help")}</p>
    ${probe.probing || probe.queued ? html`<p class="small" style="margin:8px 0 0">${t("sys.probe_queue", { n: probe.queued })}</p>` : null}</div>` : null}
  <div class="card"><dl class="kv">
    <dt>${t("sys.version")}</dt><dd>${s.version}</dd>
    <dt>${t("sys.started")}</dt><dd>${fmtDate(s.started)}</dd>
    <dt>${t("sys.db")}</dt><dd>${fmtBytes(s.db_bytes)}</dd>
    <dt>${t("sys.counts")}</dt><dd class="small">${Object.entries(s.counts).map(([k, v]) => `${k} ${v}`).join(" · ")}</dd>
  </dl></div></div>`;
}

// ------------------------------------------------------------------ import (admin)
function ImportTab() {
  const [pv, setPv] = useState(null);
  const [sel, setSel] = useState({ home_hub: true, freebox_audit: true });
  const [report, setReport] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = () => api("import/preview").then(setPv).catch(e => toast(errMsg(e), "err"));
  useEffect(load, []);
  if (!pv) return html`<div class="card faint">…</div>`;
  const hh = pv.home_hub, fa = pv.freebox_audit;
  const line = (k, v) => v ? html`<li>${t(k, typeof v === "object" ? v : { n: v })}</li>` : null;
  return html`<div class="stack">
    <div class="card"><h2>${t("imp.title")}</h2><p class="muted small">${t("imp.help")}</p>
      ${pv.done ? html`<div class="alert info">${t("imp.done_at", { when: fmtDate(pv.done.ts), by: pv.done.by })}</div>` : null}
      ${!hh && !fa ? html`<div class="alert warn">${t("imp.no_source")}</div>` : null}</div>
    ${hh ? html`<div class="card"><label class="check" style="font-weight:600;color:var(--ink)"><input type="checkbox" checked=${sel.home_hub} onChange=${e => setSel({ ...sel, home_hub: e.target.checked })} /> home-hub</label>
      <ul class="small">
        ${line("imp.hh.accounts", { list: hh.accounts.filter(a => !hh.accounts_existing.includes(a)).join(", ") || "—" })}
        ${hh.accounts_existing.length ? html`<li class="muted">${t("imp.hh.existing", { list: hh.accounts_existing.join(", ") })}</li>` : null}
        ${line("imp.hh.devices", hh.devices_named)}${line("imp.hh.tuya", hh.tuya_keys)}${line("imp.hh.links", hh.links)}
        ${hh.home_assistant ? html`<li>${t("imp.hh.ha")}</li>` : null}${hh.checkup ? html`<li>${t("imp.hh.checkup")}</li>` : null}
      </ul><p class="small faint" style="margin:0">${t("imp.hh.note")}</p></div>` : null}
    ${fa ? html`<div class="card"><label class="check" style="font-weight:600;color:var(--ink)"><input type="checkbox" checked=${sel.freebox_audit} onChange=${e => setSel({ ...sel, freebox_audit: e.target.checked })} /> freebox-audit</label>
      <ul class="small">${line("imp.fa.known", fa.known)}${line("imp.fa.blocked", fa.blocked)}${line("imp.fa.labels", fa.labels)}${line("imp.fa.probes", fa.probes)}</ul></div>` : null}
    ${hh || fa ? html`<div class="row"><button class="btn primary" disabled=${busy || (!sel.home_hub && !sel.freebox_audit)} onClick=${async () => {
        setBusy(true); const r = await action(() => api("import/run", { method: "POST", body: sel }), t("imp.ok")); setBusy(false); if (r) { setReport(r); load(); } }}>${busy ? "…" : t("imp.run")}</button></div>` : null}
    ${report ? html`<div class="card"><h2>${t("imp.report")}</h2><ul class="small">
        ${report.home_hub.accounts ? html`<li>${t("imp.r.accounts", { n: report.home_hub.accounts.length, list: report.home_hub.accounts.join(", ") || "—" })}</li>` : null}
        ${line("imp.r.devices", report.home_hub.devices)}${line("imp.r.tuya", report.home_hub.tuya_keys)}${line("imp.r.links", report.home_hub.links)}
        ${report.home_hub.home_assistant ? html`<li>${t("imp.hh.ha")}</li>` : null}
        ${line("imp.r.trust", report.freebox_audit.trust)}${line("imp.r.labels", report.freebox_audit.labels)}${line("imp.r.probes", report.freebox_audit.probes)}
      </ul>
      <p class="small muted" style="margin:10px 0 0">${t("imp.after")}</p></div>` : null}
  </div>`;
}
