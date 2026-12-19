// Appareils : liste filtrable et fiche unique (identité, réseau, services, risques, chronologie, actions).
import { PilotCard } from "./maison.js";
import { DeviceTraffic, DeviceWifiCard } from "./network.js";
import { HabitsCard } from "./auto.js";
import { html, useState, useEffect, useRef, t, api, errMsg, store, useStore, toast, fmtDate, ago, Field, Alert } from "./core.js";
import { eventText } from "./events_text.js";

// ------------------------------------------------------------------ icônes d'appareils
const DP = {
  computer: "M3 5h18v11H3zM8 20h8M12 16v4", laptop: "M5 6h14v9H5zM2 18h20", phone: "M8 2h8a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM11 18h2",
  tablet: "M6 2h12a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM11 18h2", tv: "M3 6h18v11H3zM8 21h8M12 17v4",
  speaker: "M7 2h10a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM12 14m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0M12 6h.01",
  printer: "M6 9V3h12v6M6 18H4a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1h16a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1h-2M6 14h12v7H6z",
  nas: "M5 3h14v18H5zM8 7h8M8 11h8M9 17h.01", camera: "M3 8h4l2-3h6l2 3h4v11H3zM12 13m-3 0a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
  console: "M6 9h12a4 4 0 0 1 0 8c-1.5 0-2.3-1-3-2H9c-.7 1-1.5 2-3 2a4 4 0 0 1 0-8zM8 11v3M6.5 12.5h3M16 12h.01M18 14h.01",
  router: "M4 14h16v6H4zM7 17h.01M11 17h.01M8 10a6 6 0 0 1 8 0M5.5 7.5a9.5 9.5 0 0 1 13 0",
  bulb: "M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.3 1 2.1h5c0-.8.4-1.6 1-2.1A6 6 0 0 0 12 3z",
  neon: "M4 12h16M4 8h16M4 16h16", led: "M3 12c3-6 6 6 9 0s6 6 9 0",
  plug: "M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0zM12 18v4", switch: "M6 3h12v18H6zM12 7v6", switch2: "M5 3h14v18H5zM9 7v6M15 7v6",
  iot: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", other: "M12 12m-9 0a9 9 0 1 0 18 0a9 9 0 1 0-18 0M12 8v5M12 16h.01",
};
const TYPE_ICON = { workstation: "computer", laptop: "laptop", smartphone: "phone", tablet: "tablet", television: "tv",
  multimedia_device: "tv", cast: "tv", speaker: "speaker", printer: "printer", nas: "nas", ip_camera: "camera",
  vg_console: "console", networking_device: "router", freebox_player: "tv", freebox_hd: "tv", iot: "iot", server: "nas" };
export const ICON_CHOICES = Object.keys(DP);
export function DevIcon({ d, size = 20 }) {
  const name = d.icon || TYPE_ICON[d.type] || "other";
  return html`<svg class="devicon" width=${size} height=${size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d=${DP[name] || DP.other} /></svg>`;
}

const TRUST_PILL = { known: "ok", unknown: "warn", blocked: "crit" };
const trustPill = tr => html`<span class="pill ${TRUST_PILL[tr]}">${t("dev.trust." + tr)}</span>`;

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}

// Rafraîchissement automatique quand un événement d'appareil arrive
function useDeviceEvents(cb, deps = []) {
  const timer = useRef(null);
  const last = useRef(0);
  const events = useStore(s => s.events);
  useEffect(() => {
    const top = events[0];
    if (!top || top.id === last.current) return;
    last.current = top.id;
    if (top.type.startsWith("device")) { clearTimeout(timer.current); timer.current = setTimeout(cb, 400); }
  }, [events, ...deps]);
}

// ------------------------------------------------------------------ liste
export function Devices({ user, mac }) {
  if (mac) return html`<${DeviceDetail} user=${user} mac=${decodeURIComponent(mac)} />`;
  return html`<${DeviceList} user=${user} />`;
}

function DeviceList({ user }) {
  const admin = user.role === "admin";
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState(() => sessionStorage.getItem("hg_dev_filter") || "online");
  const [q, setQ] = useState("");
  const [byRoom, setByRoom] = useState(false);
  const load = () => api("devices").then(setData).catch(e => toast(errMsg(e), "err"));
  useEffect(load, []);
  useDeviceEvents(load);
  useEffect(() => { try { sessionStorage.setItem("hg_dev_filter", filter); } catch { /* indisponible */ } }, [filter]);
  if (!data) return html`<div class="faint">…</div>`;
  const all = data.devices;
  const counts = { online: all.filter(d => d.active).length, unknown: all.filter(d => d.trust === "unknown").length,
    blocked: all.filter(d => d.trust === "blocked").length, all: all.length };
  const rank = { blocked: 0, unknown: 1, known: 2 };
  const ql = q.toLowerCase();
  const items = all.filter(d => (filter === "all" || (filter === "online" ? d.active : d.trust === filter)) &&
      (!ql || [d.name, d.auto_name, d.mac, d.vendor, d.room, d.kind, ...(d.ips || [])].join(" ").toLowerCase().includes(ql)))
    .sort((a, b) => rank[a.trust] - rank[b.trust] || (b.active - a.active) || a.name.localeCompare(b.name));
  const groups = byRoom ? Object.entries(items.reduce((g, d) => ((g[d.room || ""] ||= []).push(d), g), {}))
    .sort(([a], [b]) => (a === "") - (b === "") || a.localeCompare(b)) : [["", items]];
  return html`<div>
    <div class="head"><div><h1>${t("dev.title")}</h1><div class="muted">${t("dev.sub", { online: counts.online, total: counts.all })}</div></div>
      <span class="spacer"></span>
      ${admin ? html`<button class="btn" onClick=${async () => { await act(() => api("devices/refresh", { method: "POST" })); load(); }}>${t("dev.refresh")}</button>` : null}
      ${admin && counts.unknown ? html`<button class="btn" onClick=${async () => { if (confirm(t("dev.approve_confirm"))) { const r = await act(() => api("devices/approve-online", { method: "POST" })); if (r) { toast(t("dev.approved", { n: r.count })); load(); } } }}>${t("dev.approve_online")}</button>` : null}
    </div>
    <div class="row" style="margin-bottom:12px">
      <div class="seg">${["online", "unknown", "blocked", "all"].map(f => html`<button class=${filter === f ? "on" : ""} aria-pressed=${filter === f} onClick=${() => setFilter(f)}>${t("dev.f." + f)} <span class="faint">${counts[f]}</span></button>`)}</div>
      <input type="text" style="max-width:280px" placeholder=${t("dev.search")} aria-label=${t("dev.search")} value=${q} onInput=${e => setQ(e.target.value)} />
      <label class="check" style="margin:0"><input type="checkbox" checked=${byRoom} onChange=${e => setByRoom(e.target.checked)} /> ${t("dev.by_room")}</label>
    </div>
    ${!items.length ? html`<div class="card"><div class="empty">${all.length ? t("dev.none_filter") : t("dev.none")}</div></div>` : null}
    ${groups.map(([room, list]) => html`<div class="card devlist" style="margin-bottom:var(--gap)">
      ${byRoom ? html`<h2>${room || t("dev.no_room")}</h2>` : null}
      ${list.map(d => html`<a class="devrow ${d.active ? "" : "off"}" href=${"#/devices/" + encodeURIComponent(d.mac)} key=${d.mac}>
        <span class="devic ${d.trust}"><${DevIcon} d=${d} /></span>
        <span class="devmain"><span class="devname">${d.name}${d.hidden ? html` <span class="faint small">(${t("dev.hidden")})</span>` : null}</span>
          <span class="small muted">${[d.kind, d.room].filter(Boolean).join(" · ") || d.vendor || "—"}</span></span>
        <span class="devip mono small muted">${(d.ips || [])[0] || ""}</span>
        <span class="devstate">${d.trust !== "known" ? trustPill(d.trust) : null}
          ${d.risk_count && admin ? html`<span class="pill warn">${t("dev.risks", { n: d.risk_count })}</span>` : null}
          ${d.isolated ? html`<span class="pill crit">${t("dev.isolated")}</span>` : null}</span>
        <span class="devseen small faint"><span class="dot ${d.active ? "ok" : ""}"></span> ${d.active ? t("dev.online") : ago(d.last_seen)}</span>
      </a>`)}
    </div>`)}
  </div>`;
}

// ------------------------------------------------------------------ fiche
function KV({ rows }) {
  const r = rows.filter(([, v]) => v !== null && v !== undefined && v !== "" && !(Array.isArray(v) && !v.length));
  return r.length ? html`<dl class="kv">${r.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>` : html`<div class="faint small">—</div>`;
}

function DeviceDetail({ user, mac }) {
  const admin = user.role === "admin";
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [rooms, setRooms] = useState([]);
  const load = () => api("devices/" + encodeURIComponent(mac)).then(setData).catch(e => setErr(errMsg(e)));
  useEffect(() => { load(); api("devices").then(r => setRooms(r.rooms)).catch(() => {}); }, [mac]);
  useDeviceEvents(load, [mac]);
  if (err) return html`<div><a href="#/devices">← ${t("dev.title")}</a><${Alert}>${err}<//></div>`;
  if (!data) return html`<div class="faint">…</div>`;
  const d = data.device, w = d.wifi || {};
  const run = async (key, fn, msg) => { setBusy(key); const r = await act(fn, msg); setBusy(""); if (r) load(); return r; };
  const save = patch => run("save", () => api("devices/" + encodeURIComponent(mac), { method: "PATCH", body: patch }), t("set.saved"));
  const report = r => r && r.report ? toast(Object.entries(r.report).map(([k, v]) => t("dev.rep_line", { what: t("dev.rep." + k), result: v === "ok" ? "✓" : v })).join("\n"), Object.values(r.report).every(v => v === "ok") ? "" : "err") : null;

  return html`<div>
    <p style="margin:0 0 8px"><a href="#/devices" class="small">← ${t("dev.title")}</a></p>
    <div class="head">
      <span class="devic big ${d.trust}"><${DevIcon} d=${{ icon: d.icon, type: d.type }} size=${28} /></span>
      <div><h1>${d.name}</h1><div class="muted">${[d.type ? d.type_label : null, d.os, d.model].filter(Boolean).join(" · ") || d.vendor || d.mac}</div></div>
      <span class="spacer"></span>
      <span class="row">${trustPill(d.trust)}<span class="pill ${d.active ? "ok" : "info"}"><span class="dot ${d.active ? "ok" : ""}"></span>${d.active ? t("dev.online") : t("dev.offline")}</span>
        ${d.isolated ? html`<span class="pill crit">${t("dev.isolated")}</span>` : null}${d.wifi_blocked ? html`<span class="pill crit">${t("dev.wifi_blocked")}</span>` : null}</span>
    </div>

    ${admin ? html`<div class="card" style="margin-bottom:var(--gap)"><div class="row">
      ${d.trust === "unknown" ? html`<button class="btn primary" disabled=${!!busy} onClick=${() => run("trust", () => api(`devices/${mac}/trust`, { method: "POST", body: { trust: "known" } }), t("dev.marked_known"))}>${t("dev.mark_known")}</button>` : null}
      ${d.trust === "known" ? html`<button class="btn" disabled=${!!busy} onClick=${() => run("trust", () => api(`devices/${mac}/trust`, { method: "POST", body: { trust: "unknown" } }))}>${t("dev.mark_unknown")}</button>` : null}
      ${d.trust !== "blocked"
        ? html`<button class="btn danger" disabled=${!!busy} onClick=${async () => { if (confirm(t("dev.block_confirm", { name: d.name }))) report(await run("block", () => api(`devices/${mac}/block`, { method: "POST" }))); }}>${busy === "block" ? "…" : t("dev.block")}</button>`
        : html`<button class="btn" disabled=${!!busy} onClick=${async () => report(await run("unblock", () => api(`devices/${mac}/unblock`, { method: "POST" })))}>${busy === "unblock" ? "…" : t("dev.unblock")}</button>`}
      ${d.trust !== "blocked" ? (d.isolated
        ? html`<button class="btn" disabled=${!!busy} onClick=${() => run("iso", () => api(`devices/${mac}/unisolate`, { method: "POST" }), t("dev.unisolated"))}>${t("dev.unisolate")}</button>`
        : html`<button class="btn" disabled=${!!busy} onClick=${() => { if (confirm(t("dev.isolate_confirm", { name: d.name }))) run("iso", () => api(`devices/${mac}/isolate`, { method: "POST" }), t("dev.isolated_ok")); }}>${t("dev.isolate")}</button>`) : null}
      <span class="spacer"></span>
      <button class="btn" disabled=${!!busy || !d.active} title=${d.active ? "" : t("dev.offline")} onClick=${() => run("probe", () => api(`devices/${mac}/probe`, { method: "POST" }), t("dev.probed"))}>${busy === "probe" ? t("dev.probing") : t("dev.probe")}</button>
    </div><p class="small faint" style="margin:10px 0 0">${t("dev.block_help")}</p></div>` : null}

    <div class="grid2">
      <div class="stack">
        <div class="card"><h2>${t("dev.identity")}</h2>
          <${KV} rows=${[
            [t("dev.type"), d.type ? html`${d.type_label} <span class="faint small">(${t("dev.confidence")} ${d.type_confidence}${d.type_reasons?.length ? t("common.colon") + d.type_reasons.join(", ") : ""})</span>` : t("dev.undetermined")],
            [t("dev.vendor"), d.vendor || (d.random_mac ? t("dev.vendor_hidden") : null)],
            [t("dev.model"), d.model], [t("dev.os"), d.os],
            [t("dev.versions"), d.versions?.length ? html`${d.versions.map(v => html`<div>${v}</div>`)}` : null],
          ]} />
          ${d.usages?.length ? html`<h3 style="margin-top:14px">${t("dev.usages")}</h3><div class="chips">${d.usages.map(u => html`<span class="chip">${u}</span>`)}</div>` : null}
        </div>
        <div class="card"><h2>${t("dev.network")}</h2>
          <${KV} rows=${[
            [t("dev.ips"), d.ips?.length ? html`<span class="mono">${d.ips.join(", ")}</span>` : null],
            ["MAC", html`<span class="mono">${d.mac}</span>${d.random_mac ? html` <span class="faint small">(${t("dev.private_mac")})</span>` : null}`],
            [t("dev.connection"), [d.connection, w.ap].filter(Boolean).join(" · ")],
            [t("dev.signal"), w.signal], [t("dev.standard"), w.standard],
            [t("dev.link_rate"), (w.rate_down || w.rate_up) ? [w.rate_down && "↓ " + w.rate_down, w.rate_up && "↑ " + w.rate_up].filter(Boolean).join(" · ") : null],
            [t("dev.first_seen"), d.first_seen ? fmtDate(d.first_seen) : null],
            [t("dev.last_seen"), d.active ? t("dev.online") : (d.last_seen ? fmtDate(d.last_seen) : null)],
          ]} />
        </div>
        ${d.names?.length ? html`<div class="card"><h2>${t("dev.names")}</h2><${KV} rows=${d.names.map(n => [n.source, n.name])} /></div>` : null}
      </div>
      <div class="stack">
        ${d.tuya_id ? html`<${PilotCard} tuyaId=${d.tuya_id} admin=${admin} />` : null}
        ${d.active && d.wifi?.ap ? html`<${DeviceWifiCard} mac=${mac} name=${d.name} />` : null}
        ${d.wifi?.ap || d.traffic_72h ? html`<${DeviceTraffic} mac=${mac} />` : null}
        <${HabitsCard} mac=${mac} />
        ${admin ? html`<div class="card"><h2>${t("dev.organize")}</h2><${Organize} d=${d} rooms=${rooms} onSave=${save} /></div>` : null}
        ${admin ? html`<div class="card"><h2>${t("dev.services")}</h2>
          ${d.probe ? html`<p class="small faint">${t("dev.probed_at", { when: ago(d.probe.ts) })}</p>` : html`<p class="small faint">${t("dev.never_probed")}</p>`}
          ${d.services?.length ? html`<table><tbody>${d.services.map(s => html`<tr><td class="mono">${s.port}</td><td>${s.service}${[s.banner, s.server, s.title].filter(Boolean).length ? html`<div class="small muted">${[s.banner, s.server, s.title].filter(Boolean).join(" · ")}</div>` : null}</td></tr>`)}</tbody></table>`
            : d.probe ? html`<div class="faint small">${t("dev.no_ports")}</div>` : null}
        </div>` : null}
        ${admin && d.risks?.length ? html`<div class="card"><h2>${t("dev.watch")}</h2>${d.risks.map(r => html`<div class="risk ${r.sev}">${r.text}</div>`)}</div>` : null}
        <div class="card"><h2>${t("dev.timeline")}</h2><${Timeline} items=${data.events} /></div>
      </div>
    </div>
  </div>`;
}

function Organize({ d, rooms, onSave }) {
  const [f, setF] = useState({ name: d.custom_name || "", room: d.room || "", icon: d.icon || "", hidden: d.hidden, note: d.note || "" });
  useEffect(() => setF({ name: d.custom_name || "", room: d.room || "", icon: d.icon || "", hidden: d.hidden, note: d.note || "" }), [d.mac]);
  const set = k => e => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  return html`<form onSubmit=${e => { e.preventDefault(); onSave(f); }}>
    <${Field} label=${t("dev.name")} hint=${d.auto_name ? t("dev.announced", { name: d.auto_name }) : null}><input type="text" maxlength="80" value=${f.name} onInput=${set("name")} placeholder=${d.auto_name || ""} /><//>
    <${Field} label=${t("dev.room")}><input type="text" maxlength="40" list="hg-rooms" value=${f.room} onInput=${set("room")} /><datalist id="hg-rooms">${rooms.map(r => html`<option value=${r} />`)}</datalist><//>
    <${Field} label=${t("dev.icon")}><div class="icons">${["", ...ICON_CHOICES].map(i => html`<button type="button" class="iconpick ${f.icon === i ? "on" : ""}" aria-pressed=${f.icon === i}
        title=${i ? t("dev.icon." + i) : t("dev.icon.auto")} onClick=${() => setF({ ...f, icon: i })}>${i ? html`<${DevIcon} d=${{ icon: i }} />` : html`<span class="small">${t("dev.icon.auto")}</span>`}</button>`)}</div><//>
    <${Field} label=${t("dev.note")}><textarea rows="2" maxlength="300" value=${f.note} onInput=${set("note")}></textarea><//>
    <label class="check"><input type="checkbox" checked=${f.hidden} onChange=${set("hidden")} /> ${t("dev.hide")}</label>
    <button class="btn primary">${t("dev.save")}</button>
  </form>`;
}

function Timeline({ items }) {
  if (!items?.length) return html`<div class="faint small">${t("act.empty")}</div>`;
  const SEV = { info: "", notice: "ok", warning: "warn", critical: "crit" };
  return html`<ul class="feed">${items.slice(0, 30).map(e => html`<li key=${e.id}><span class="dot sev ${SEV[e.severity]}"></span>
    <div class="t" style="font-weight:450">${eventText(e)}</div><span class="when" title=${fmtDate(e.ts)}>${ago(e.ts)}</span></li>`)}</ul>`;
}
