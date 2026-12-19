// Voiture : batterie, charge, kilométrage et position relevés sur le compte My Dacia.
import { html, useState, useEffect, t, api, errMsg, Icon, Modal, Field, Alert, ago, toast } from "./core.js";

const num = (v, d = 0) => Number(v).toLocaleString(document.documentElement.lang === "en" ? "en-GB" : "fr-FR", { maximumFractionDigits: d });
const when = iso => iso ? ago(Date.parse(iso) / 1000) : "—";

function ConfigModal({ v, onClose, onDone }) {
  const [email, setEmail] = useState(v.email || ""), [pw, setPw] = useState("");
  const [err, setErr] = useState(""), [busy, setBusy] = useState(false);
  async function submit(ev) {
    ev.preventDefault(); setErr(""); setBusy(true);
    try {
      onDone(await api("home/car/config", { method: "PUT", body: { email: email.trim(), password: pw || null } }));
      toast(t("common.saved")); onClose();
    } catch (e) { if (e.message !== "cancelled") setErr(errMsg(e)); }
    setBusy(false);
  }
  async function forget() {
    if (!confirm(t("car.forget_confirm"))) return;
    try { onDone(await api("home/car/config", { method: "PUT", body: { email: "", password: null } })); onClose(); }
    catch (e) { if (e.message !== "cancelled") setErr(errMsg(e)); }
  }
  return html`<${Modal} title=${t("car.config_title")} onClose=${onClose}>
    <form onSubmit=${submit}>
      <p class="small muted">${t("car.config_help")}</p>
      <${Alert}>${err}<//>
      <${Field} label=${t("car.email")}><input type="email" value=${email} onInput=${e => setEmail(e.target.value)} autocomplete="off" required /><//>
      <${Field} label=${t("car.password")} hint=${v.configured ? t("car.password_keep") : ""}>
        <input type="password" value=${pw} onInput=${e => setPw(e.target.value)} autocomplete="new-password" required=${!v.configured} /><//>
      <div class="row">${v.configured ? html`<button type="button" class="btn ghost" onClick=${forget}>${t("car.forget")}</button>` : null}
        <span class="spacer"></span><button class="btn primary" disabled=${busy || !email.trim()}>${busy ? "…" : t("car.connect")}</button></div>
    </form><//>`;
}

function Stat({ label, value }) {
  return html`<div class="stat"><b>${value}</b><span class="small muted">${label}</span></div>`;
}

function History({ months, price }) {
  const loc = document.documentElement.lang === "en" ? "en-GB" : "fr-FR";
  const label = m => new Date(m + "-01T12:00:00").toLocaleDateString(loc, { month: "long", year: "numeric" });
  const dur = min => `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}`;
  const eur = v => v.toLocaleString(loc, { style: "currency", currency: "EUR" });
  return html`<details style="margin-top:10px;border-top:1px solid var(--line);padding-top:10px">
    <summary class="small"><b>${t("car.history")}</b></summary>
    ${months.length ? html`<table class="small" style="width:100%;margin-top:6px;border-collapse:collapse">
      <thead><tr class="faint" style="text-align:left"><th>${t("car.h_month")}</th><th>${t("car.h_count")}</th><th>kWh</th><th>${t("car.h_duration")}</th><th>${t("car.h_cost")}</th></tr></thead>
      <tbody>${months.map(m => html`<tr key=${m.month} style="border-top:1px solid var(--line)">
        <td>${label(m.month)}</td><td>${m.count}</td><td>${num(m.kwh, 1)}</td><td>${dur(m.minutes)}</td><td>${eur(m.kwh * price)}</td></tr>`)}</tbody>
    </table>` : html`<div class="small faint">${t("car.history_empty")}</div>`}
    <p class="small faint" style="margin:6px 0 0">${t("car.history_help", { price: eur(price) })}</p>
  </details>`;
}

function MonthEdit({ r, onDone, onClose }) {
  const [count, setCount] = useState(r.count ?? ""), [kwh, setKwh] = useState(r.kwh ?? ""), [err, setErr] = useState("");
  async function save(body) {
    try { onDone(await api(`home/car/ledger/${r.month}`, { method: "PUT", body })); onClose(); } catch (e) { setErr(errMsg(e)); }
  }
  return html`<${Modal} title=${t("car.ledger_edit", { month: r.month })} onClose=${onClose}>
    <form onSubmit=${e => { e.preventDefault(); save({ count: Number(count), kwh: Number(String(kwh).replace(",", ".")) }); }}>
      <${Alert}>${err}<//>
      <${Field} label=${t("car.h_count")}><input type="number" min="0" max="200" value=${count} onInput=${e => setCount(e.target.value)} required /><//>
      <${Field} label=${t("car.ledger_kwh")}><input inputmode="decimal" value=${kwh} onInput=${e => setKwh(e.target.value)} required /><//>
      <div class="row">${r.source === "manual" ? html`<button type="button" class="btn ghost" onClick=${() => save({ count: null, kwh: null })}>${t("car.ledger_reset")}</button>` : null}
        <span class="spacer"></span><button class="btn primary">${t("common.save")}</button></div>
    </form><//>`;
}

const eur = v => v == null ? "—" : Number(v).toLocaleString(document.documentElement.lang === "en" ? "en-GB" : "fr-FR", { style: "currency", currency: "EUR" });

function PaidEdit({ r, onDone, onClose }) {
  const [v, setV] = useState(r.paid ?? ""), [err, setErr] = useState("");
  async function save(amount) {
    try { onDone(await api(`home/car/ledger/paid/${r.month}`, { method: "PUT", body: { amount } })); onClose(); } catch (e) { setErr(errMsg(e)); }
  }
  return html`<${Modal} title=${t("car.paid_edit", { month: r.month })} onClose=${onClose}>
    <form onSubmit=${e => { e.preventDefault(); save(Number(String(v).replace(",", "."))); }}>
      <${Alert}>${err}<//>
      <${Field} label=${t("car.paid_amount")}><input inputmode="decimal" value=${v} onInput=${e => setV(e.target.value)} required autofocus /><//>
      <div class="row">${r.paid != null ? html`<button type="button" class="btn ghost" onClick=${() => save(null)}>${t("car.paid_clear")}</button>` : null}
        <span class="spacer"></span><button class="btn primary">${t("common.save")}</button></div>
    </form><//>`;
}

function Balance({ y, admin, onDone }) {
  const [prov, setProv] = useState("");
  async function fill() {
    try { onDone(await api(`home/car/ledger/paid-year/${y.end_year}`, { method: "PUT", body: { amount: Number(prov.replace(",", ".")), only_empty: true } })); setProv(""); toast(t("common.saved")); }
    catch (e) { toast(errMsg(e), "err"); }
  }
  const due = y.balance;
  return html`<div class="card flat" style="margin-top:8px;padding:10px 12px">
    <div class="row small" style="gap:14px;flex-wrap:wrap">
      <span>${t("car.bal_cost")} <b>${eur(y.total_cost)}</b></span>
      <span>${t("car.bal_paid")} <b>${eur(y.total_paid)}</b></span>
      <span class="spacer"></span>
      <span class=${due > 0 ? "warn-ink" : due < 0 ? "" : "faint"}><b>${due > 0 ? t("car.bal_due", { v: eur(due) }) : due < 0 ? t("car.bal_over", { v: eur(-due) }) : t("car.bal_even")}</b></span></div>
    ${!y.complete ? html`<p class="small faint" style="margin:4px 0 0">${t("car.bal_partial")}</p>` : null}
    ${admin ? html`<form class="row wrap small" style="gap:6px;margin-top:8px" onSubmit=${e => { e.preventDefault(); fill(); }}>
      ${t("car.prov_label")}<input inputmode="decimal" style="width:80px" value=${prov} onInput=${e => setProv(e.target.value)} required /> €
      <button class="btn small">${t("car.prov_apply")}</button></form>` : null}
  </div>`;
}

function HeaderEdit({ l, onDone }) {
  const [v, setV] = useState(l.header || "");
  async function save(e) {
    e.preventDefault();
    try { onDone(await api("home/car/ledger/header", { method: "PUT", body: { header: v } })); toast(t("common.saved")); } catch (x) { toast(errMsg(x), "err"); }
  }
  return html`<form class="row wrap small" style="gap:6px;margin-top:8px" onSubmit=${save}>${t("car.pdf_header")}
    <input style="flex:1;min-width:200px" maxlength="200" placeholder=${t("car.pdf_header_ph")} value=${v} onInput=${e => setV(e.target.value)} />
    <button class="btn small" disabled=${v === (l.header || "")}>${t("common.save")}</button></form>`;
}

function Prices({ l, admin, onDone, label }) {
  const [m, setM] = useState(""), [p, setP] = useState("");
  async function put(month, price) {
    try { onDone(await api(`home/car/ledger/prices/${month}`, { method: "PUT", body: { price } })); setM(""); setP(""); toast(t("common.saved")); }
    catch (e) { toast(errMsg(e), "err"); }
  }
  return html`<details style="margin-top:8px"><summary class="small">${t("car.prices")}</summary>
    <table class="small" style="width:100%;border-collapse:collapse;margin-top:6px"><tbody>
      ${l.prices.slice().reverse().map(x => html`<tr style="border-top:1px solid var(--line)"><td>${t("car.price_from", { when: label(x.from) })}</td>
        <td><b>${num(x.price, 4)} €</b></td><td class="faint">${x.source === "manual" ? t("car.price_manual") : t("car.price_builtin")}</td>
        ${admin ? html`<td>${x.source === "manual" ? html`<button class="btn small ghost" onClick=${() => put(x.from, null)}>${t("car.price_remove")}</button>` : null}</td>` : null}</tr>`)}
    </tbody></table>
    ${admin ? html`<form class="row wrap small" style="gap:6px;margin-top:8px" onSubmit=${e => { e.preventDefault(); put(m, Number(p.replace(",", "."))); }}>
      <input type="month" value=${m} onInput=${e => setM(e.target.value)} required style="width:150px" />
      <input inputmode="decimal" placeholder="0,2001" value=${p} onInput=${e => setP(e.target.value)} required style="width:90px" /> €/kWh
      <button class="btn small">${t("car.price_add")}</button></form>` : null}
    <p class="small faint" style="margin:6px 0 0">${t("car.prices_help")}</p></details>`;
}

function Ledger({ admin }) {
  const [l, setL] = useState(null), [year, setYear] = useState(null), [edit, setEdit] = useState(null), [up, setUp] = useState(""), [paidEdit, setPaidEdit] = useState(null);
  const [range, setRange] = useState({ start: "", end: "" });       // mois retenus pour le PDF / CSV (vide = tout l'exercice)
  useEffect(() => { api("home/car/ledger").then(r => { setL(r); setUp(String(r.uplift)); }).catch(() => {}); }, []);
  if (!l || !l.years.length) return null;
  const loc = document.documentElement.lang === "en" ? "en-GB" : "fr-FR";
  const label = m => new Date(m + "-01T12:00:00").toLocaleDateString(loc, { month: "long", year: "numeric" });
  const y = l.years.find(x => x.end_year === year) || l.years[0];
  const qs = (range.start && range.start !== y.months[0].month) || (range.end && range.end !== y.months[11].month)
    ? `?start=${range.start || y.months[0].month}&end=${range.end || y.months[11].month}` : "";
  async function saveUplift() {
    try { const r = await api("home/car/ledger", { method: "PUT", body: { uplift: Number(up.replace(",", ".")) } }); setL(r); toast(t("common.saved")); }
    catch (e) { toast(errMsg(e), "err"); }
  }
  const src = r => r.source === "manual" ? t("car.src_manual") : r.source === "renault" ? (r.empty ? t("car.src_empty") : t("car.src_renault", { kwh: num(r.battery_kwh, 2) })) : t("car.src_none");
  return html`<details open style="margin-top:10px;border-top:1px solid var(--line);padding-top:10px">
    <summary class="small"><b>${t("car.ledger")}</b></summary>
    <div class="row wrap small" style="gap:8px;margin:6px 0">
      <div class="seg">${l.years.map(x => html`<button class=${x === y ? "on" : ""} aria-pressed=${x === y} onClick=${() => { setYear(x.end_year); setRange({ start: "", end: "" }); }}>${x.end_year - 1}–${x.end_year}</button>`)}</div>
      <span class="spacer"></span>
      <label class="row" style="gap:4px">${t("car.range_from")}<select value=${range.start || y.months[0].month} onChange=${e => setRange(r => ({ start: e.target.value, end: r.end && r.end < e.target.value ? e.target.value : r.end }))}>
        ${y.months.map(r => html`<option value=${r.month}>${label(r.month)}</option>`)}</select></label>
      <label class="row" style="gap:4px">${t("car.range_to")}<select value=${range.end || y.months[11].month} onChange=${e => setRange(r => ({ end: e.target.value, start: r.start && r.start > e.target.value ? e.target.value : r.start }))}>
        ${y.months.map(r => html`<option value=${r.month}>${label(r.month)}</option>`)}</select></label>
      <a class="btn small" href=${`api/home/car/ledger/${y.end_year}.pdf${qs}`} download><${Icon} name="download" />${t("car.pdf")}</a>
      <a class="btn small ghost" href=${`api/home/car/ledger/${y.end_year}.csv${qs}`} download><${Icon} name="download" />CSV</a></div>
    <table class="small" style="width:100%;border-collapse:collapse">
      <thead><tr class="faint" style="text-align:left"><th>${t("car.h_month")}</th><th>${t("car.h_count")}</th><th>${t("car.ledger_kwh")}</th><th>${t("car.h_price")}</th><th>${t("car.h_cost")}</th><th>${t("car.h_paid")}</th><th>${t("car.ledger_src")}</th>${admin ? html`<th></th>` : null}</tr></thead>
      <tbody>${y.months.map(r => html`<tr key=${r.month} style="border-top:1px solid var(--line)">
        <td>${label(r.month)}</td><td>${r.count ?? "—"}</td><td>${r.kwh == null ? "—" : num(r.kwh, 2)}</td>
        <td class=${r.price_stale ? "warn-ink" : "faint"} title=${r.price_stale ? t("car.price_stale") : ""}>${r.price == null ? "—" : num(r.price, 4) + (r.price_stale ? " *" : "")}</td>
        <td>${eur(r.cost)}</td>
        <td>${admin ? html`<button class="btn small ghost" style="padding:2px 6px" title=${t("car.paid_edit", { month: r.month })} onClick=${() => setPaidEdit(r)}>${r.paid == null ? "+" : eur(r.paid)}</button>` : eur(r.paid)}</td>
        <td class=${r.empty || r.source === null ? "warn-ink" : "faint"}>${src(r)}</td>
        ${admin ? html`<td><button class="btn small ghost" aria-label=${t("car.ledger_edit", { month: r.month })} onClick=${() => setEdit(r)}><${Icon} name="edit" /></button></td>` : null}</tr>`)}
        <tr style="border-top:2px solid var(--line-strong)"><td><b>${t("car.ledger_total")}</b></td><td><b>${y.total_count}</b></td><td><b>${num(y.total_kwh, 2)}</b></td>
          <td class="faint">${y.avg_price ? t("car.avg_price", { p: num(y.avg_price, 4) }) : ""}</td><td><b>${eur(y.total_cost)}</b></td><td><b>${eur(y.total_paid)}</b></td>
          <td class="faint" colspan=${admin ? 2 : 1}>${y.complete ? t("car.ledger_complete") : t("car.ledger_partial")}</td></tr></tbody>
    </table>
    <${Balance} y=${y} admin=${admin} onDone=${setL} />
    ${y.months.some(r => r.price_stale && r.kwh != null) ? html`<p class="small warn-ink" style="margin:6px 0 0">* ${t("car.price_stale")}</p>` : null}
    <p class="small faint" style="margin:6px 0 0">${t("car.ledger_help", { pct: num(l.uplift, 2), from: label(l.auto_from) })} ${t("car.cost_help")}</p>
    <${Prices} l=${l} admin=${admin} onDone=${setL} label=${label} />
    ${admin ? html`<${HeaderEdit} l=${l} onDone=${setL} />` : null}
    ${admin ? html`<div class="row small" style="gap:8px"><label class="row" style="gap:6px">${t("car.ledger_uplift")}
      <input inputmode="decimal" style="width:70px" value=${up} onInput=${e => setUp(e.target.value)} /> %</label>
      <button class="btn small" onClick=${saveUplift}>${t("common.save")}</button></div>` : null}
    ${edit ? html`<${MonthEdit} r=${edit} onDone=${setL} onClose=${() => setEdit(null)} />` : null}
    ${paidEdit ? html`<${PaidEdit} r=${paidEdit} onDone=${setL} onClose=${() => setPaidEdit(null)} />` : null}
  </details>`;
}

function Commands({ i }) {
  const [temp, setTemp] = useState(21), [busy, setBusy] = useState("");
  async function send(action) {
    setBusy(action);
    try { await api(`home/car/${i}/command`, { method: "POST", body: { action, temperature: temp } }); toast(t("car.cmd_sent")); }
    catch (e) { toast(errMsg(e), "err"); }
    setBusy("");
  }
  const btn = (action, label) => html`<button class="btn small" disabled=${!!busy} onClick=${() => send(action)}>${busy === action ? "…" : t(label)}</button>`;
  return html`<div style="display:grid;gap:8px;margin-top:10px;border-top:1px solid var(--line);padding-top:10px">
    <div class="row wrap small" style="gap:8px"><b>${t("car.hvac")}</b><span class="spacer"></span>
      <label class="row" style="gap:4px">${t("car.target")}
        <select value=${temp} onChange=${e => setTemp(Number(e.target.value))} aria-label=${t("car.target")}>
          ${[16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26].map(x => html`<option value=${x}>${x} °C</option>`)}</select></label>
      ${btn("hvac_on", "car.hvac_on")}${btn("hvac_off", "car.hvac_off")}</div>
    <div class="row wrap small" style="gap:8px"><b>${t("car.charge")}</b><span class="spacer"></span>
      ${btn("charge_start", "car.charge_start")}${btn("charge_stop", "car.charge_stop")}</div>
    <div class="small faint">${t("car.cmd_help")}</div>
  </div>`;
}

function Vehicle({ c, i, tile, price }) {
  const charge = c.charging ? t("car.charging") : c.plugged ? t("car.plugged") : c.plugged === false ? t("car.unplugged") : "—";
  return html`<div>
    ${!tile ? html`<div class="small faint" style="margin-bottom:6px">${[c.name, c.model].filter(Boolean).join(" · ")}</div>` : null}
    <div class="stats">
      <${Stat} label=${t("car.battery")} value=${c.battery == null ? "—" : `${c.battery} %`} />
      <${Stat} label=${t("car.autonomy")} value=${c.autonomy == null ? "—" : `${num(c.autonomy)} km`} />
      <${Stat} label=${t("car.charge")} value=${charge} />
      ${!tile ? html`<${Stat} label=${t("car.mileage")} value=${c.mileage == null ? "—" : `${num(c.mileage)} km`} />` : null}
    </div>
    ${c.battery != null ? html`<div aria-hidden="true" style="height:6px;margin:8px 0;background:var(--line);border-radius:3px">
      <div style="height:100%;width:${Math.max(0, Math.min(100, c.battery))}%;border-radius:3px;background:var(--${c.battery < 20 ? "crit" : c.battery < 40 ? "warn" : "ok"})"></div></div>` : null}
    ${!tile ? html`<div class="small muted" style="display:grid;gap:4px">
      ${c.charging && c.remaining_min != null ? html`<div>${t("car.remaining", { h: Math.floor(c.remaining_min / 60), m: c.remaining_min % 60 })}${c.power_kw ? ` · ${num(c.power_kw, 1)} kW` : ""}</div>` : null}
      ${c.hvac ? html`<div>${t("car.hvac")} : ${c.hvac === "on" ? t("car.on") : t("car.off")}</div>` : null}
      ${c.ext_temp != null ? html`<div>${t("car.ext_temp", { v: num(c.ext_temp, 1) })}</div>` : null}
      ${c.lat != null ? html`<div>${t("car.location")} : <a href=${`https://www.openstreetmap.org/?mlat=${c.lat}&mlon=${c.lon}#map=17/${c.lat}/${c.lon}`} target="_blank" rel="noopener noreferrer">${t("car.see_map")}</a> · ${when(c.location_ts)}</div>` : null}
      <div class="faint">${t("car.battery_ts", { when: when(c.battery_ts) })}</div>
    </div>` : null}
    ${!tile && c.months ? html`<${History} months=${c.months} price=${price} />` : null}
    ${!tile ? html`<${Commands} i=${i} />` : null}
  </div>`;
}

export function CarCard({ admin, tile }) {
  const [v, setV] = useState(null), [cfg, setCfg] = useState(false), [busy, setBusy] = useState(false);
  const load = () => api("home/car").then(setV).catch(() => {});
  useEffect(() => { load(); const id = setInterval(() => { if (!document.hidden) load(); }, 60000); return () => clearInterval(id); }, []);
  if (!v) return tile ? html`<div class="card tile-body"><h2>${t("car.title")}</h2><div class="faint">…</div></div>` : null;
  if (!v.configured && !admin) return tile ? html`<div class="card tile-body"><h2>${t("car.title")}</h2><div class="faint small">${t("car.not_configured")}</div></div>` : null;
  async function refresh() {
    setBusy(true);
    try { setV(await api("home/car/refresh", { method: "POST" })); } catch (e) { toast(errMsg(e), "err"); load(); }
    setBusy(false);
  }
  return html`<div class="card ${tile ? "tile-body" : ""}">
    <div class="card-title"><${Icon} name="car" /><h2>${tile && v.vehicles.length === 1 ? v.vehicles[0].name : t("car.title")}</h2><span class="spacer"></span>
      ${v.error ? html`<span class="pill warn" title=${t("err." + v.error)}>${t("car.stale")}</span>` : v.ts ? html`<span class="small faint">${ago(v.ts)}</span>` : null}
      ${v.configured && !tile ? html`<button class="btn small ghost" disabled=${busy} onClick=${refresh}>${busy ? "…" : t("car.refresh")}</button>` : null}
      ${admin && !tile ? html`<button class="btn small ghost" onClick=${() => setCfg(true)}><${Icon} name="key" />${t(v.configured ? "car.change" : "car.setup")}</button>` : null}</div>
    ${!v.configured ? html`<div class="empty small">${t("car.intro")}</div>` : null}
    ${v.error && !tile ? html`<${Alert} kind="warn">${t("err." + v.error)}<//>` : null}
    ${v.vehicles.map((c, i) => html`<${Vehicle} key=${i} c=${c} i=${i} tile=${tile} price=${v.price} />`)}
    ${v.configured && !tile ? html`<${Ledger} admin=${admin} />` : null}
    ${cfg ? html`<${ConfigModal} v=${v} onClose=${() => setCfg(false)} onDone=${setV} />` : null}
  </div>`;
}
