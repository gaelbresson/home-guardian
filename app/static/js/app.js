// Point d'entrée : démarrage, coquille (navigation), accueil, fil d'activité, temps réel.
import { html, render, useState, useEffect, t, api, errMsg, store, useStore, setLang, loadAuth, applyPrefs,
         Icon, Logo, Modal, Field, Alert, fmtDate, ago, toast } from "./core.js";
import { AuthScreen, MfaSetup } from "./auth.js";
import { Settings } from "./settings.js";
import { Devices } from "./devices.js";
import { Maison, Dashboard } from "./maison.js";
import { Network, NetworkTile, TrafficCard } from "./network.js";
import { Auto, Presence, usePending } from "./auto.js";
import { Assistant, ReportTile } from "./assistant.js";
import { AlexaLink } from "./alexa.js";
import { CarCard } from "./car.js";

// ------------------------------------------------------------------ routes (#/...)
const parseRoute = () => (location.hash.replace(/^#\/?/, "").split("?")[0] || "home").split("/");
addEventListener("hashchange", () => store.set({ route: location.hash }));
export const go = path => { location.hash = "#/" + path; };

// ------------------------------------------------------------------ temps réel (SSE)
let source = null;
function startStream() {
  if (source) return;
  source = new EventSource("api/stream");
  source.onmessage = m => {
    const msg = JSON.parse(m.data);
    if (msg.kind === "event") store.set(s => ({ events: [{ ...msg.event, fresh: true }, ...s.events].slice(0, 300) }));
    if (msg.kind === "freebox") store.set({ freebox: msg.status });
  };
  source.onerror = () => { /* EventSource se reconnecte seul */ };
}
function stopStream() { if (source) { source.close(); source = null; } }

import { eventText } from "./events_text.js";
export { eventText };
const SEV = { info: "", notice: "ok", warning: "warn", critical: "crit" };

export function Feed({ items, empty }) {
  if (!items.length) return html`<div class="empty">${empty || t("act.empty")}</div>`;
  return html`<ul class="feed">${items.map(e => html`<li key=${e.id} class=${e.fresh ? "fresh" : ""}>
    <span class="dot sev ${SEV[e.severity]}"></span>
    <div><div class="t">${eventText(e)}</div>${e.device ? html`<div class="d mono">${e.device}${e.data?.ip ? " · " + e.data.ip : ""}</div>` : null}</div>
    <span class="when" title=${fmtDate(e.ts)}>${ago(e.ts)}</span></li>`)}</ul>`;
}

// ------------------------------------------------------------------ accueil
function FreeboxCard({ admin }) {
  const fb = useStore(s => s.freebox);
  if (!fb) return html`<div class="card tile-body"><h2>${t("home.freebox")}</h2><div class="faint">…</div></div>`;
  const ok = fb.state === "connected";
  return html`<div class="card tile-body">
    <div class="card-title"><${Icon} name="router" /><h2>${t("home.freebox")}</h2><span class="spacer"></span>
      <span class="pill ${ok ? "ok" : fb.state === "unpaired" ? "warn" : "crit"}">${t("fbx.state." + fb.state)}</span></div>
    ${fb.model ? html`<p class="muted small">${fb.model}${fb.api_version ? ` · API ${fb.api_version}` : ""}</p>` : null}
    <div class="row small"><span class="dot ${fb.realtime ? "ok live" : "warn"}"></span>
      ${fb.realtime ? t("home.realtime_on") : t("home.realtime_off")}</div>
    ${fb.state === "unpaired" && admin ? html`<p style="margin:12px 0 0"><a class="btn small primary" href="#/settings/freebox">${t("home.pair_go")}</a></p>` : null}
  </div>`;
}

function DevicesCard({ admin }) {
  const [d, setD] = useState(null);
  const events = useStore(s => s.events);
  useEffect(() => { api("devices").then(r => setD(r.devices)).catch(() => {}); }, [events.length && events[0].id]);
  if (!d) return html`<div class="card tile-body"><h2>${t("nav.devices")}</h2><div class="faint">…</div></div>`;
  const online = d.filter(x => x.active).length, unknown = d.filter(x => x.trust === "unknown" && x.active).length,
    blocked = d.filter(x => x.trust === "blocked").length, risks = d.reduce((n, x) => n + (x.risk_count ? 1 : 0), 0);
  return html`<a class="card cardlink tile-body" href="#/devices">
    <div class="card-title"><${Icon} name="devices" /><h2>${t("nav.devices")}</h2></div>
    <div class="stats"><div class="stat"><b>${online}</b><span class="small muted">${t("home.dev_online")}</span></div>
      <div class="stat"><b class=${unknown ? "warn-ink" : ""}>${unknown}</b><span class="small muted">${t("home.dev_unknown")}</span></div>
      <div class="stat"><b class=${blocked ? "crit-ink" : ""}>${blocked}</b><span class="small muted">${t("home.dev_blocked")}</span></div>
      ${admin ? html`<div class="stat"><b class=${risks ? "warn-ink" : ""}>${risks}</b><span class="small muted">${t("home.dev_risks")}</span></div>` : null}</div>
  </a>`;
}

function ActivityCard() {
  const items = useStore(s => s.events);
  return html`<div class="card tile-body">
    <div class="card-title"><${Icon} name="activity" /><h2>${t("home.recent")}</h2><span class="spacer"></span><a class="small" href="#/activity">${t("home.all_activity")}</a></div>
    <${Feed} items=${items.slice(0, 8)} /></div>`;
}

function Home({ user }) {
  const admin = user.role === "admin";
  const widgets = {
    freebox: () => html`<${FreeboxCard} admin=${admin} />`,
    devices: () => html`<${DevicesCard} admin=${admin} />`,
    activity: () => html`<${ActivityCard} />`,
    network: () => html`<${NetworkTile} />`,
    presence: () => html`<${Presence} compact />`,
    report: () => html`<${ReportTile} />`,
    car: () => html`<${CarCard} admin=${admin} tile />`,
    ...(admin ? { traffic: () => html`<${TrafficCard} tile />` } : {}),
  };
  return html`<div>
    <div class="head"><div><h1>${t("home.hello", { name: user.username })}</h1><div class="muted">${t("home.sub")}</div></div></div>
    <${Dashboard} user=${user} widgets=${widgets} /></div>`;
}

// ------------------------------------------------------------------ fil d'activité
function Activity() {
  const live = useStore(s => s.events);
  const [filter, setFilter] = useState("");
  const [older, setOlder] = useState([]);
  const [end, setEnd] = useState(false);
  const rank = { info: 0, notice: 1, warning: 2, critical: 3 };
  const min = { "": 0, notice: 1, warning: 2 }[filter];
  const all = [...live, ...older.filter(o => !live.some(l => l.id === o.id))].filter(e => rank[e.severity] >= min);
  async function more() {
    const last = [...live, ...older].reduce((m, e) => Math.min(m, e.id), Infinity);
    const rows = await api(`events?limit=100&before=${last === Infinity ? "" : last}`);
    if (rows.length < 100) setEnd(true);
    setOlder(o => [...o, ...rows]);
  }
  return html`<div>
    <div class="head"><div><h1>${t("act.title")}</h1><div class="muted">${t("act.sub")}</div></div><span class="spacer"></span>
      <span class="pill ok"><span class="dot ok live"></span>${t("act.live")}</span></div>
    <div class="row" style="margin-bottom:12px"><div class="seg">
      ${[["", "act.all"], ["notice", "act.notice"], ["warning", "act.warning"]].map(([v, k]) =>
        html`<button class=${filter === v ? "on" : ""} aria-pressed=${filter === v} onClick=${() => setFilter(v)}>${t(k)}</button>`)}
    </div></div>
    <div class="card"><${Feed} items=${all} />
      ${!end ? html`<div class="row" style="justify-content:center;margin-top:10px"><button class="btn small" onClick=${more}>${t("act.more")}</button></div>` : null}
    </div></div>`;
}

// ------------------------------------------------------------------ ré-authentification (sudo)
function SudoModal() {
  const sudo = useStore(s => s.sudo);
  const user = useStore(s => s.auth?.user);
  const [v, setV] = useState("");
  const [err, setErr] = useState("");
  if (!sudo || !user) return null;
  const close = ok => { const s = store.get().sudo; store.set({ sudo: null }); setV(""); setErr(""); ok ? s.resolve() : s.reject(new Error("cancelled")); };
  async function submit(e) {
    e.preventDefault(); setErr("");
    try {
      const r = await api("auth/sudo", { method: "POST", body: user.mfa_enabled ? { code: v } : { password: v }, retrySudo: false });
      store.set(s => ({ auth: { ...s.auth, user: { ...s.auth.user, sudo_until: r.sudo_until } } }));
      close(true);
    } catch (x) { setErr(errMsg(x)); }
  }
  return html`<${Modal} title=${t("sudo.title")} onClose=${() => close(false)}>
    <p class="muted small">${user.mfa_enabled ? t("sudo.help_code") : t("sudo.help_pw")}</p>
    <${Alert}>${err}<//>
    <form onSubmit=${submit}>
      ${user.mfa_enabled
        ? html`<input class="code" inputmode="text" autocomplete="one-time-code" maxlength="20" autofocus aria-label=${t("sudo.title")} value=${v} onInput=${e => setV(e.target.value)} />`
        : html`<input type="password" autocomplete="current-password" autofocus aria-label=${t("auth.password")} value=${v} onInput=${e => setV(e.target.value)} />`}
      <div class="row" style="margin-top:14px"><span class="spacer"></span>
        <button type="button" class="btn ghost" onClick=${() => close(false)}>${t("sudo.cancel")}</button>
        <button class="btn primary" disabled=${!v}>${t("sudo.confirm")}</button></div>
    </form><//>`;
}

function Toasts() {
  const toasts = useStore(s => s.toasts);
  return html`<div class="toasts" aria-live="polite">${toasts.map(x => html`<div key=${x.id} class="toast ${x.kind}">${x.msg}</div>`)}</div>`;
}

// ------------------------------------------------------------------ coquille
function Shell({ user }) {
  useStore(s => s.route);
  useStore(s => s.lang);
  const [page, ...rest] = parseRoute();
  useEffect(() => {
    startStream();
    api("events?limit=60").then(rows => store.set({ events: rows })).catch(() => {});
    api("freebox/status").then(fb => store.set({ freebox: fb })).catch(() => {});
    return stopStream;
  }, []);
  const nav = [["home", "home", "nav.home"], ["maison", "bulb", "nav.maison"], ["devices", "devices", "nav.devices"], ["network", "shield", "nav.network"], ["auto", "bolt", "nav.auto"], ["assistant", "sparkle", "nav.assistant"], ["activity", "activity", "nav.activity"], ["settings", "settings", "nav.settings"]];
  const logout = async () => { await api("auth/logout", { method: "POST" }).catch(() => {}); stopStream(); store.set({ events: [] }); loadAuth(); };
  const pending = usePending(user.role === "admin");
  const links = cls => nav.map(([p, icon, k]) => html`<a class="nav ${page === p ? "on" : ""}" href="#/${p}" aria-current=${page === p ? "page" : null}><${Icon} name=${icon} /><span>${t(k)}</span>${p === "auto" && pending ? html`<b class="badge" aria-label=${t("auto.f_pending")}>${pending}</b>` : null}</a>`);
  const view = page === "activity" ? html`<${Activity} />` : page === "settings" ? html`<${Settings} user=${user} tab=${rest[0]} />`
    : page === "devices" ? html`<${Devices} user=${user} mac=${rest[0]} />` : page === "maison" ? html`<${Maison} user=${user} />` : page === "network" ? html`<${Network} user=${user} />` : page === "auto" ? html`<${Auto} user=${user} tab=${rest[0]} />` : page === "assistant" ? html`<${Assistant} user=${user} tab=${rest[0]} />` : html`<${Home} user=${user} />`;
  return html`<div class="shell">
    <aside class="side"><div class="brand"><${Logo} /><span>home-guardian</span></div>
      ${links()}
      <div class="who"><div><b>${user.username}</b></div><div class="faint small">${t("role." + user.role)}</div>
        <button class="nav" style="margin-top:6px;padding-left:0" onClick=${logout}><${Icon} name="logout" /><span>${t("nav.logout")}</span></button></div>
    </aside>
    <main class="main">${view}</main>
    <nav class="tabbar">${links()}</nav>
  </div>`;
}

function App() {
  const st = useStore(s => s.auth);
  useStore(s => s.lang);
  useStore(s => s.route);
  if (!st) return html`<div class="boot">home-guardian</div>`;
  const u = st.user;
  let body;
  if (!u) body = html`<${AuthScreen} setupNeeded=${st.setup_needed} />`;
  else if (u.mfa_setup_required) body = html`<${MfaSetup} forced=${true} />`;
  else if (location.hash.startsWith("#/alexa-link")) body = html`<${AlexaLink} user=${u} />`;   // ouvert par l'application Alexa
  else body = html`<${Shell} user=${u} />`;
  return html`${body}<${SudoModal} /><${Toasts} />`;
}

// ------------------------------------------------------------------ démarrage
(async () => {
  let st;
  try { st = await loadAuth(); } catch { st = { default_lang: "fr", user: null }; }
  await setLang(st.user?.lang || localStorage.getItem("hg_lang") || st.default_lang || "fr");
  applyPrefs(st.user?.prefs);
  store.subscribe(s => {
    applyPrefs(s.auth?.user?.prefs);
    try { localStorage.setItem("hg_lang", s.lang); } catch { /* stockage indisponible */ }
  });
  render(html`<${App} />`, document.getElementById("root"));
})();

// Appli installable (écran d'accueil) : le service worker ne garde que l'interface, jamais les données.
if ("serviceWorker" in navigator && location.protocol === "https:") {
  addEventListener("load", () => navigator.serviceWorker.register("sw.js").catch(() => {}));
  // nouvelle version du service worker : recharger une fois pour afficher la nouvelle interface
  if (navigator.serviceWorker.controller) navigator.serviceWorker.addEventListener("controllerchange", () => location.reload(), { once: true });
}
