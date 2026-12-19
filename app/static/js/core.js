// Noyau de l'interface : rendu, langue, magasin d'état, appels au serveur, ré-authentification.
import { html, render, useState, useEffect, useRef, useMemo, useCallback } from "../vendor/preact-htm.js";
export { html, render, useState, useEffect, useRef, useMemo, useCallback };

// ---------------------------------------------------------------- langue
let dict = {}, lang = "fr";
const cache = {};
export async function setLang(l) {
  lang = l === "en" ? "en" : "fr";
  dict = cache[lang] || (cache[lang] = await fetch(`static/i18n/${lang}.json`).then(r => r.json()));
  document.documentElement.lang = lang;
  store.set({ lang });
}
export const getLang = () => lang;
export function t(key, vars = {}) {
  const s = dict[key];
  if (s === undefined) return key;
  return s.replace(/\{(\w+)\}/g, (_, v) => (vars[v] ?? ""));
}
const locale = () => (lang === "fr" ? "fr-FR" : "en-GB");
export const fmtDate = ts => ts ? new Date(ts * 1000).toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" }) : "—";
export const fmtTime = ts => ts ? new Date(ts * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" }) : "—";
export function ago(ts) {
  if (!ts) return "—";
  const s = Math.round(ts - Date.now() / 1000), rtf = new Intl.RelativeTimeFormat(locale(), { numeric: "auto" });
  const a = Math.abs(s);
  if (a < 60) return rtf.format(Math.round(s), "second");
  if (a < 3600) return rtf.format(Math.round(s / 60), "minute");
  if (a < 86400) return rtf.format(Math.round(s / 3600), "hour");
  if (a < 7 * 86400) return rtf.format(Math.round(s / 86400), "day");
  return fmtDate(ts);
}
export const fmtBytes = n => n < 1024 ? `${n} o` : n < 1048576 ? `${(n / 1024).toFixed(0)} Ko` : `${(n / 1048576).toFixed(1)} Mo`;

// ---------------------------------------------------------------- magasin d'état
function createStore(initial) {
  let state = initial;
  const subs = new Set();
  return {
    get: () => state,
    set(patch) { state = { ...state, ...(typeof patch === "function" ? patch(state) : patch) }; subs.forEach(f => f(state)); },
    subscribe(f) { subs.add(f); return () => subs.delete(f); },
  };
}
export const store = createStore({ auth: null, lang: "fr", events: [], freebox: null, toasts: [], sudo: null, route: location.hash });
export function useStore(sel) {
  const [v, setV] = useState(() => sel(store.get()));
  useEffect(() => store.subscribe(s => setV(sel(s))), []);
  return v;
}

// ---------------------------------------------------------------- notifications
let toastId = 0;
export function toast(msg, kind = "") {
  const id = ++toastId;
  store.set(s => ({ toasts: [...s.toasts, { id, msg, kind }] }));
  setTimeout(() => store.set(s => ({ toasts: s.toasts.filter(x => x.id !== id) })), kind === "err" ? 7000 : 3800);
}

// ---------------------------------------------------------------- appels au serveur
export class ApiError extends Error {
  constructor(status, detail) { super(detail?.code || `http_${status}`); this.status = status; this.detail = detail || {}; this.code = this.detail.code || "unknown"; }
}
export function errMsg(e) {
  if (!(e instanceof ApiError)) return t("err.network");
  const k = "err." + e.code, s = t(k, e.detail);
  return s === k ? t("err.unknown", { code: e.code }) : s;
}

export async function api(path, { method = "GET", body, retrySudo = true } = {}) {
  let r;
  try {
    const raw = body instanceof Blob || body instanceof ArrayBuffer;     // fichier envoyé tel quel
    r = await fetch("api/" + path, {
      method, credentials: "same-origin",
      headers: body !== undefined ? { "Content-Type": raw ? "application/octet-stream" : "application/json" } : {},
      body: body !== undefined ? (raw ? body : JSON.stringify(body)) : undefined,
    });
  } catch { throw new ApiError(0, { code: "network" }); }
  let data = null;
  try { data = await r.json(); } catch { /* corps vide */ }
  if (r.ok) return data;
  const detail = typeof data?.detail === "object" ? data.detail : { code: "unknown" };
  if (detail.code === "sudo_required" && retrySudo) {
    await askSudo();                       // rejette si l'utilisateur annule
    return api(path, { method, body, retrySudo: false });
  }
  if (r.status === 401 && ["not_authenticated"].includes(detail.code) && store.get().auth?.user) {
    store.set(s => ({ auth: { ...s.auth, user: null } }));
  }
  throw new ApiError(r.status, detail);
}

export function askSudo() {
  return new Promise((resolve, reject) => store.set({ sudo: { resolve, reject } }));
}

export async function loadAuth() {
  const st = await api("auth/state");
  store.set({ auth: st });
  return st;
}

// ---------------------------------------------------------------- préférences d'affichage
export function applyPrefs(prefs = {}) {
  const d = document.documentElement;
  d.dataset.theme = prefs.theme || "auto";
  d.dataset.accent = prefs.accent || "blue";
  d.dataset.density = prefs.density || "comfortable";
}

// ---------------------------------------------------------------- icônes (traits 1.75)
const P = {
  home: "M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z",
  activity: "M3 12h4l3 8 4-16 3 8h4",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm7.4-3a7.4 7.4 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7.5 7.5 0 0 0-2-1.2L14.5 3h-5l-.4 2.6a7.5 7.5 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a7.4 7.4 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a7.5 7.5 0 0 0 2 1.2l.4 2.6h5l.4-2.6a7.5 7.5 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z",
  logout: "M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 16l4-4-4-4M14 12H3",
  router: "M4 14h16a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1zM7 17h.01M11 17h.01M8 10a6 6 0 0 1 8 0M5.5 7.5a9.5 9.5 0 0 1 13 0",
  shield: "M12 3 4 6v6c0 5 3.4 8.6 8 9.9 4.6-1.3 8-4.9 8-9.9V6z",
  mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14",
  copy: "M9 9h10v12H9zM5 15H4V3h12v1",
  plus: "M12 5v14M5 12h14",
  key: "M15 7a4 4 0 1 1-3.9 5H3v3h3v3h3v-3h2.1A4 4 0 0 1 15 7z",
  devices: "M3 5h13v9H3zM7 18h5M9.5 14v4M18 8h3v11h-3z",
  sparkle: "M12 3l1.8 4.6L18.5 9.5l-4.7 1.9L12 16l-1.8-4.6L5.5 9.5l4.7-1.9zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z",
  bolt: "M13 2 4 14h7l-1 8 9-12h-7z",
  send: "M22 2 11 13M22 2l-7 20-4-9-9-4z",
  wifi: "M2 8.8a15 15 0 0 1 20 0M5.5 12.4a10 10 0 0 1 13 0M9 16a5 5 0 0 1 6 0M12 19.5h.01",
  bulb: "M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2V16h5v-.1c0-.8.4-1.5 1-2A6 6 0 0 0 12 3z",
  car: "M5 16h14M3 16v-3l2-5h14l2 5v3h-2M5 16v2h2v-2M17 16v2h2v-2M6.5 12.5h.01M17.5 12.5h.01",
  plug: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4",
  play: "M7 4.5v15l12-7.5z",
  edit: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4",
  link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  cloud: "M7 18h10a4 4 0 0 0 .6-8A6 6 0 0 0 6 9.5 4.3 4.3 0 0 0 7 18z",
};
export const Icon = ({ name }) => html`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d=${P[name]} /></svg>`;
export const Logo = () => html`<svg viewBox="0 0 32 32" aria-hidden="true"><path d="M16 2 4 7v8c0 7.5 5.1 13.4 12 15 6.9-1.6 12-7.5 12-15V7L16 2z" fill="var(--accent)"/><path d="M10 16.5 16 11l6 5.5V23h-4v-4h-4v4h-4v-6.5z" fill="#fff"/></svg>`;

// ---------------------------------------------------------------- petits composants
export function Field({ label, children, hint }) {
  return html`<label class="field"><span>${label}</span>${children}${hint ? html`<small class="faint">${hint}</small>` : null}</label>`;
}
export function Alert({ kind = "err", children }) {
  return children ? html`<div class="alert ${kind}" role=${kind === "err" ? "alert" : "status"}>${children}</div>` : null;
}
export function LangSwitch({ onChange }) {
  const l = useStore(s => s.lang);
  return html`<div class="seg" role="group" aria-label="Langue / Language">
    ${["fr", "en"].map(x => html`<button type="button" class=${l === x ? "on" : ""} aria-pressed=${l === x}
      onClick=${async () => { await setLang(x); onChange && onChange(x); }}>${x.toUpperCase()}</button>`)}
  </div>`;
}
export function Modal({ title, children, onClose }) {
  useEffect(() => {
    const k = e => e.key === "Escape" && onClose && onClose();
    addEventListener("keydown", k); return () => removeEventListener("keydown", k);
  }, []);
  return html`<div class="overlay" onClick=${e => e.target === e.currentTarget && onClose && onClose()}>
    <div class="modal" role="dialog" aria-modal="true" aria-label=${title}><h2>${title}</h2>${children}</div></div>`;
}
export async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(t("common.copied")); } catch { /* navigateur sans presse-papiers */ }
}
