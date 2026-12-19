// Réseau : bilan noté, corrections, mises à jour, Wi-Fi (test par appareil), trafic, planification.
import { OutagesCard } from "./reliability.js";
import { html, useState, useEffect, useRef, t, api, errMsg, useStore, Icon, Modal, Field, Alert, fmtDate, fmtTime, ago, toast, getLang } from "./core.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}
const SEV = { critical: "crit", warning: "warn", info: "info", ok: "ok" };
const scoreClass = s => s >= 80 ? "ok" : s >= 45 ? "warn" : "crit";
export const fmtRate = bps => bps >= 1e9 ? `${(bps / 1e9).toFixed(1)} Gbit/s` : bps >= 1e6 ? `${(bps / 1e6).toFixed(1)} Mbit/s` : bps >= 1e3 ? `${Math.round(bps / 1e3)} kbit/s` : `${Math.round(bps)} bit/s`;
export const fmtVol = b => b >= 1073741824 ? `${(b / 1073741824).toFixed(1)} ${t("unit.gb")}` : b >= 1048576 ? `${Math.round(b / 1048576)} ${t("unit.mb")}` : `${Math.round(b / 1024)} ${t("unit.kb")}`;

// ------------------------------------------------------------------ jauge de score
export function Gauge({ score, size = 112 }) {
  const r = 44, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, score ?? 0));
  return html`<svg class="gauge ${scoreClass(v)}" viewBox="0 0 100 100" width=${size} height=${size} role="img" aria-label=${t("net.score_aria", { score: v })}>
    <circle cx="50" cy="50" r=${r} class="track" /><circle cx="50" cy="50" r=${r} class="val" stroke-dasharray=${`${(c * v) / 100} ${c}`} transform="rotate(-90 50 50)" />
    <text x="50" y="50" class="num">${score ?? "—"}</text><text x="50" y="68" class="lbl">/ 100</text></svg>`;
}

// ------------------------------------------------------------------ graphiques (SVG simple, sans bibliothèque)
export function RateChart({ points, height = 150, labels = ["up", "down"] }) {
  const ref = useRef(null);
  const [w, setW] = useState(600);
  const [hover, setHover] = useState(null);
  useEffect(() => {
    const ro = new ResizeObserver(e => setW(Math.max(100, Math.floor(e[0].contentRect.width))));
    ref.current && ro.observe(ref.current); return () => ro.disconnect();
  }, []);
  if (!points?.length) return html`<div ref=${ref} class="empty small">${t("net.no_data")}</div>`;
  const narrow = w < 260;                         // tuile étroite (mobile) : marges et graduations réduites
  const pad = { l: narrow ? 40 : 58, r: 6, t: 8, b: 22 }, H = height, W = w;
  const t0 = points[0][0], t1 = points[points.length - 1][0] || t0 + 1;
  const max = Math.max(1, ...points.map(p => Math.max(p[1], p[2])));
  const x = ts => pad.l + ((ts - t0) / Math.max(1, t1 - t0)) * (W - pad.l - pad.r);
  const y = v => H - pad.b - (v / max) * (H - pad.t - pad.b);
  const path = i => points.map((p, k) => `${k ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[i]).toFixed(1)}`).join("");
  const area = i => `${path(i)}L${x(t1).toFixed(1)},${y(0)}L${x(t0).toFixed(1)},${y(0)}Z`;
  const ticks = [];
  const day = 86400, start = Math.ceil(t0 / (6 * 3600)) * 6 * 3600;
  for (let s = start; s <= t1; s += (t1 - t0 > 2 * day ? 12 : 6) * 3600) ticks.push(s);
  const minGap = narrow ? 52 : 44;                 // pas d'étiquettes qui se chevauchent
  const shown = ticks.reduce((acc, s) => (acc.length && x(s) - x(acc[acc.length - 1]) < minGap ? acc : [...acc, s]), []);
  const yLabel = v => narrow ? fmtRate(v).replace(/\s?bit\/s$/, "").replace(/^0$/, "0") : fmtRate(v);
  const move = e => {
    const r = e.currentTarget.getBoundingClientRect(), px = e.clientX - r.left;
    let best = 0; points.forEach((p, k) => { if (Math.abs(x(p[0]) - px) < Math.abs(x(points[best][0]) - px)) best = k; });
    setHover(points[best]);
  };
  return html`<div ref=${ref} class="chart">
    <svg width=${W} height=${H} onMouseMove=${move} onMouseLeave=${() => setHover(null)} role="img" aria-label=${t("net.chart_aria")}>
      ${[0, 0.5, 1].map(f => html`<g><line x1=${pad.l} x2=${W - pad.r} y1=${y(max * f)} y2=${y(max * f)} class="grid" />
        <text x=${pad.l - 4} y=${y(max * f) + 4} class="axis" text-anchor="end" style=${narrow ? "font-size:9.5px" : ""}>${yLabel(max * f)}</text></g>`)}
      ${shown.map(s => html`<text x=${x(s)} y=${H - 6} class="axis" text-anchor="middle">${new Date(s * 1000).getHours() === 0
        ? new Date(s * 1000).toLocaleDateString(getLang() === "fr" ? "fr-FR" : "en-GB", { weekday: "short" }) : fmtTime(s)}</text>`)}
      <path d=${area(2)} class="a down" /><path d=${path(2)} class="l down" />
      <path d=${area(1)} class="a up" /><path d=${path(1)} class="l up" />
      ${hover ? html`<line x1=${x(hover[0])} x2=${x(hover[0])} y1=${pad.t} y2=${H - pad.b} class="cursor" />` : null}
    </svg>
    <div class="legend small"><span class="k up"></span>${t("net." + labels[0])}<span class="k down"></span>${t("net." + labels[1])}
      ${hover ? html`<span class="spacer"></span><span class="mono">${fmtDate(hover[0])} · ↑ ${fmtRate(hover[1])} · ↓ ${fmtRate(hover[2])}</span>` : null}</div>
  </div>`;
}

function Spark({ values, height = 36, max, invert }) {
  const vals = values.map(v => v ?? null);
  const ok = vals.filter(v => v !== null);
  if (ok.length < 2) return null;
  const W = 160, H = height, mx = max ?? Math.max(...ok), mn = invert ? Math.min(...ok) : 0;
  const pts = vals.map((v, i) => v === null ? null : [(i / (vals.length - 1)) * W, H - 3 - ((v - mn) / Math.max(1, mx - mn)) * (H - 6)]);
  const d = pts.reduce((s, p, i) => p ? s + `${s && pts[i - 1] ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}` : s, "");
  return html`<svg class="spark" viewBox=${`0 0 ${W} ${H}`} preserveAspectRatio="none" height=${H}><path d=${d} /></svg>`;
}

// ------------------------------------------------------------------ correction
function FixButton({ fix, onDone }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true);
    const r = await act(() => api("network/fix", { method: "POST", body: { id: fix.id } }), fix.reboot ? t("net.reboot_sent") : t("net.fix_done"));
    setBusy(false); setOpen(false);
    if (r) onDone && onDone(fix.id);
  }
  return html`<button class="btn small ${fix.reboot ? "" : "primary"}" onClick=${() => setOpen(true)}>${fix.label}</button>
    ${open ? html`<${Modal} title=${fix.label} onClose=${() => setOpen(false)}>
      <p>${fix.impact}</p>
      <div class="row" style="margin-top:14px"><span class="spacer"></span>
        <button class="btn ghost" onClick=${() => setOpen(false)}>${t("sudo.cancel")}</button>
        <button class=${"btn " + (fix.reboot ? "danger" : "primary")} disabled=${busy} onClick=${go}>${busy ? "…" : t("net.apply")}</button></div><//>` : null}`;
}

function Finding({ f, done, onFixed }) {
  return html`<li class="finding">
    <span class="dot sev ${SEV[f.severity]}" title=${t("sev." + f.severity)}></span>
    <div class="fbody"><div class="ftitle">${f.title}</div>
      ${f.detail ? html`<div class="small muted">${f.detail}</div>` : null}
      ${f.advice ? html`<div class="small advice">${f.advice}</div>` : null}
      ${f.device ? html`<a class="small" href="#/devices/${f.device}">${t("net.open_device")}</a>` : null}
      ${f.fix ? html`<div class="fixrow">${done ? html`<span class="pill ok">${t("net.fixed")}</span>` : html`<${FixButton} fix=${f.fix} onDone=${onFixed} />`}</div>` : null}</div>
  </li>`;
}

function Findings({ c }) {
  const [sec, setSec] = useState("");
  const [showOk, setShowOk] = useState(false);
  const [fixed, setFixed] = useState({});
  useEffect(() => setFixed({}), [c.id]);
  const list = c.findings.filter(f => (!sec || f.section === sec) && (showOk || f.severity !== "ok"));
  const hidden = c.findings.filter(f => (!sec || f.section === sec) && f.severity === "ok").length;
  return html`<div class="card">
    <div class="row wrap" style="margin-bottom:10px">
      <div class="chips"><button class=${!sec ? "on" : ""} onClick=${() => setSec("")}>${t("act.all")}</button>
        ${c.sections.map(s => html`<button class=${sec === s.id ? "on" : ""} onClick=${() => setSec(s.id)}>${s.name}
          ${s.counts.critical ? html`<b class="n crit">${s.counts.critical}</b>` : null}${s.counts.warning ? html`<b class="n warn">${s.counts.warning}</b>` : null}</button>`)}</div>
      <span class="spacer"></span>
      <label class="small row" style="gap:6px"><input type="checkbox" checked=${showOk} onChange=${e => setShowOk(e.target.checked)} />${t("net.show_ok", { n: hidden })}</label>
    </div>
    ${!list.length ? html`<div class="empty">${t("net.nothing")}</div>` : null}
    ${c.sections.filter(s => list.some(f => f.section === s.id)).map(s => html`<div class="fsect"><h3>${s.name}</h3>
      <ul class="findings">${list.filter(f => f.section === s.id).map((f, i) => html`<${Finding} key=${s.id + i} f=${f}
        done=${f.fix && fixed[f.fix.id]} onFixed=${id => setFixed({ ...fixed, [id]: true })} />`)}</ul></div>`)}
  </div>`;
}

// ------------------------------------------------------------------ test Wi-Fi
export function WifiTest({ mac, name, onClose }) {
  const [st, setSt] = useState(null);
  const timer = useRef(null);
  const poll = async () => {
    const r = await api(`network/wifi-test/${mac}`).catch(() => null);
    if (!r) return;
    setSt(r);
    if (r.job?.state !== "running") clearInterval(timer.current);
  };
  async function start() {
    const r = await act(() => api(`network/wifi-test/${mac}`, { method: "POST" }));
    if (!r) return;
    setSt(s => ({ ...(s || {}), job: { state: "running", progress: 0 } }));
    clearInterval(timer.current); timer.current = setInterval(poll, 1000);
  }
  useEffect(() => { poll(); return () => clearInterval(timer.current); }, []);
  const job = st?.job, last = st?.last, running = job?.state === "running";
  return html`<${Modal} title=${t("net.wifi_test") + " — " + name} onClose=${onClose}>
    <p class="small muted">${t("net.wifi_test_help")}</p>
    ${running ? html`<div class="progress"><span style=${`width:${job.progress || 3}%`}></span></div><p class="small muted">${t("net.testing")}</p>` : null}
    ${job?.state === "error" ? html`<${Alert}>${t("err." + job.error) !== "err." + job.error ? t("err." + job.error) : job.message || job.error}<//>` : null}
    ${last && !running ? html`<div class="row" style="gap:16px;margin:8px 0 12px"><${Gauge} score=${last.score} size=${84} />
        <div class="small"><div>${fmtDate(last.ts)}</div><div class="muted">${last.link.band ? last.link.band.replace("2d4g", "2,4 GHz").replace("5g", "5 GHz") : ""} · ${last.link.signal} dBm · ${last.link.standard ? "802.11" + last.link.standard : ""}</div>
        ${last.ping?.received ? html`<div class="muted">${t("net.latency")} ${last.ping.avg} ms · ${t("net.loss")} ${last.ping.loss_pct} %</div>` : null}</div>
        <span class="spacer"></span><div style="width:160px">${last.samples.length > 1 ? html`<div class="small faint">${t("net.signal")}</div><${Spark} values=${last.samples.map(s => s.signal)} invert />` : null}
          ${last.ping?.series ? html`<div class="small faint">${t("net.latency")}</div><${Spark} values=${last.ping.series} />` : null}</div></div>
      <ul class="findings">${last.findings.map((f, i) => html`<${Finding} key=${i} f=${f} />`)}</ul>` : null}
    <div class="row" style="margin-top:14px"><span class="spacer"></span><button class="btn ghost" onClick=${onClose}>${t("common.close")}</button>
      <button class="btn primary" disabled=${running} onClick=${start}>${last ? t("net.retest") : t("net.start_test")}</button></div>
  <//>`;
}

const bars = s => s >= -60 ? 4 : s >= -67 ? 3 : s >= -75 ? 2 : 1;
function Signal({ s }) {
  const n = bars(s);
  return html`<span class="sigbars s${n}" title=${s + " dBm"}>${[1, 2, 3, 4].map(i => html`<i class=${i <= n ? "on" : ""}></i>`)}</span>`;
}

function WifiCard() {
  const [list, setList] = useState(null);
  const [err, setErr] = useState("");
  const [test, setTest] = useState(null);
  const load = () => api("network/wifi").then(r => setList(r.devices)).catch(e => setErr(errMsg(e)));
  useEffect(load, []);
  return html`<div class="card"><div class="card-title"><${Icon} name="wifi" /><h2>${t("net.wifi_devices")}</h2>
      <span class="spacer"></span>${list ? html`<span class="small muted">${list.length}</span>` : null}</div>
    ${err ? html`<p class="small muted">${err}</p>` : !list ? html`<div class="faint">…</div>` : !list.length ? html`<div class="empty small">${t("net.no_wifi")}</div>` : html`
    <ul class="wlist">${list.map(d => html`<li class="row">
      <${Signal} s=${d.signal} /><span class="mono small sig">${d.signal}</span>
      <a class="wname" href="#/devices/${d.mac}">${d.name}</a>
      <span class="small faint">${(d.band || "").replace("2d4g", "2,4").replace("5g", "5").replace("6g", "6")} GHz${d.via === "repeater" ? " · " + t("net.via_repeater") : ""}</span>
      <span class="spacer"></span>
      ${d.last_test ? html`<span class="pill ${scoreClass(d.last_test.score)}" title=${fmtDate(d.last_test.ts)}>${d.last_test.score}</span>` : null}
      <button class="btn small" onClick=${() => setTest(d)}>${t("net.test")}</button></li>`)}</ul>`}
    ${test ? html`<${WifiTest} mac=${test.mac} name=${test.name} onClose=${() => { setTest(null); load(); }} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ trafic
export function TrafficCard({ tile }) {
  const [hours, setHours] = useState(72);
  const [wan, setWan] = useState(null);
  const [ports, setPorts] = useState(null);
  const [top, setTop] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    setErr("");
    api(`network/traffic/wan?hours=${hours}`).then(setWan).catch(e => setErr(errMsg(e)));
    if (!tile) {
      api(`network/traffic/ports?hours=${hours}`).then(setPorts).catch(() => setPorts({ ports: [] }));
      api(`network/traffic/top?hours=24`).then(r => setTop(r.devices)).catch(() => setTop([]));
    }
  }, [hours]);
  return html`<div class="card tile-body"><div class="card-title"><${Icon} name="activity" /><h2>${t("net.internet_traffic")}</h2><span class="spacer"></span>
      ${!tile ? html`<div class="seg">${[24, 72, 168].map(h => html`<button class=${hours === h ? "on" : ""} onClick=${() => setHours(h)}>${h === 168 ? t("net.7d") : h + " h"}</button>`)}</div>` : null}</div>
    ${err ? html`<p class="small muted">${err}</p>` : html`<${RateChart} points=${wan?.points} height=${tile ? 110 : 170} />`}
    ${!tile && ports?.ports?.length ? html`<h3 class="small muted" style="margin:14px 0 6px">${t("net.ports")}</h3>
      ${ports.ports.map(p => html`<div><div class="small">${t("net.port", { n: p.port })}</div><${RateChart} points=${p.points} height=${90} labels=${["in", "out"]} /></div>`)}` : null}
    ${!tile && top?.length ? html`<h3 class="small muted" style="margin:14px 0 6px">${t("net.top24")}</h3>
      <table class="tbl small"><tbody>${top.map(d => html`<tr><td><a href="#/devices/${d.mac}">${d.name}</a></td>
        <td class="num">↑ ${fmtVol(d.up)}</td><td class="num">↓ ${fmtVol(d.down)}</td></tr>`)}</tbody></table>` : null}
  </div>`;
}

export function DeviceTraffic({ mac }) {
  const [d, setD] = useState(null);
  const [hours, setHours] = useState(72);
  useEffect(() => { api(`network/traffic/device/${mac}?hours=${hours}`).then(setD).catch(() => setD({ points: [] })); }, [mac, hours]);
  return html`<div class="card"><div class="card-title"><h2>${t("net.device_traffic")}</h2><span class="spacer"></span>
      <div class="seg">${[24, 72, 168].map(h => html`<button class=${hours === h ? "on" : ""} onClick=${() => setHours(h)}>${h === 168 ? t("net.7d") : h + " h"}</button>`)}</div></div>
    ${d ? html`<${RateChart} points=${d.points} height=${130} labels=${["sent", "received"]} />
      ${d.points?.length ? html`<p class="small muted" style="margin:6px 0 0">${t("net.totals", { up: fmtVol(d.totals.up), down: fmtVol(d.totals.down) })}</p>` : html`<p class="small faint">${t("net.traffic_wifi_only")}</p>`}` : html`<div class="faint">…</div>`}
  </div>`;
}

export function DeviceWifiCard({ mac, name }) {
  const [last, setLast] = useState(undefined);
  const [open, setOpen] = useState(false);
  const load = () => api(`network/wifi-test/${mac}`).then(r => setLast(r.last)).catch(() => setLast(null));
  useEffect(load, [mac]);
  return html`<div class="card"><div class="card-title"><${Icon} name="wifi" /><h2>${t("net.wifi_test")}</h2><span class="spacer"></span>
      ${last ? html`<span class="pill ${scoreClass(last.score)}">${last.score} / 100</span>` : null}</div>
    ${last ? html`<p class="small muted">${t("net.last_test", { when: ago(last.ts) })}</p>
      <ul class="findings compact">${last.findings.filter(f => f.severity !== "ok").slice(0, 4).map((f, i) => html`<${Finding} key=${i} f=${f} />`)}</ul>`
      : html`<p class="small muted">${t("net.wifi_test_help")}</p>`}
    <button class="btn small" onClick=${() => setOpen(true)}>${last ? t("net.retest") : t("net.start_test")}</button>
    ${open ? html`<${WifiTest} mac=${mac} name=${name} onClose=${() => { setOpen(false); load(); }} />` : null}
  </div>`;
}

// ------------------------------------------------------------------ tuile d'accueil
export function NetworkTile() {
  const [c, setC] = useState(undefined);
  const last = useStore(s => s.events.find(e => e.type === "network.checkup")?.id);
  useEffect(() => { api("network/checkup").then(r => setC(r.checkup)).catch(() => setC(null)); }, [last]);
  return html`<a class="card cardlink tile-body" href="#/network"><div class="card-title"><${Icon} name="shield" /><h2>${t("nav.network")}</h2></div>
    ${c === undefined ? html`<div class="faint">…</div>` : !c ? html`<p class="small muted">${t("net.never")}</p>` : html`<div class="row" style="gap:14px">
      <${Gauge} score=${c.score} size=${70} /><div class="small"><div>${t("net.last", { when: ago(c.ts) })}</div>
      ${["critical", "warning"].map(s => { const n = c.findings.filter(f => f.severity === s).length; return n ? html`<div class=${SEV[s] + "-ink"}>${t("net.count_" + s, { n })}</div>` : null; })}</div></div>`}
  </a>`;
}

// ------------------------------------------------------------------ planification
function ScheduleCard({ data, onSaved }) {
  const [f, setF] = useState({ ...data.schedule, night_upload_mb: data.night_upload_mb });
  async function save() {
    const r = await act(() => api("network/schedule", { method: "PUT", body: f }), t("common.saved"));
    if (r) onSaved();
  }
  return html`<div class="card"><div class="card-title"><h2>${t("net.schedule")}</h2></div>
    <label class="row small" style="gap:8px;margin-bottom:10px"><input type="checkbox" checked=${f.enabled} onChange=${e => setF({ ...f, enabled: e.target.checked })} />${t("net.daily")}</label>
    <${Field} label=${t("net.hour")}><select value=${f.hour} disabled=${!f.enabled} onChange=${e => setF({ ...f, hour: +e.target.value })}>
      ${Array.from({ length: 24 }, (_, h) => html`<option value=${h}>${String(h).padStart(2, "0")}:00</option>`)}</select><//>
    <${Field} label=${t("net.night_threshold")} hint=${t("net.night_help")}><input type="number" min="10" max="100000" value=${f.night_upload_mb} onInput=${e => setF({ ...f, night_upload_mb: +e.target.value })} /><//>
    <button class="btn small primary" onClick=${save}>${t("common.save")}</button></div>`;
}

function Updates({ fw }) {
  if (!fw?.length) return null;
  const pill = { ok: "ok", rolling: "info", old: "warn", noref: "", unknown: "" };
  return html`<div class="card"><div class="card-title"><h2>${t("net.updates")}</h2></div>
    <table class="tbl small"><tbody>${fw.map(x => html`<tr><td>${x.name}</td><td class="mono">${x.current || "?"}</td>
      <td><span class="pill ${pill[x.status]}">${t("net.fw." + x.status, { v: x.latest || "" })}</span></td></tr>`)}</tbody></table>
    <p class="small faint" style="margin:8px 0 0">${t("net.updates_help")}</p></div>`;
}

// ------------------------------------------------------------------ page
export function Network({ user }) {
  const admin = user.role === "admin";
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const timer = useRef(null);
  const load = () => api("network/checkup").then(r => { setData(r); if (r.state.running) follow(); }).catch(e => setErr(errMsg(e)));
  const follow = () => {
    clearInterval(timer.current);
    timer.current = setInterval(async () => {
      const s = await api("network/checkup/state").catch(() => null);
      if (!s) return;
      setData(d => ({ ...d, state: s }));
      if (!s.running) { clearInterval(timer.current); if (s.error) toast(t("net.failed", { msg: s.error }), "err"); load(); }
    }, 1200);
  };
  useEffect(() => { load(); return () => clearInterval(timer.current); }, []);
  async function run() {
    const r = await act(() => api("network/checkup", { method: "POST" }));
    if (r) { setData(d => ({ ...d, state: r.state })); follow(); }
  }
  if (!data) return html`<div><div class="head"><h1>${t("nav.network")}</h1></div>${err ? html`<${Alert}>${err}<//>` : html`<div class="faint">…</div>`}</div>`;
  const c = data.checkup, st = data.state, k = c?.kpis || {};
  return html`<div>
    <div class="head"><div><h1>${t("nav.network")}</h1><div class="muted">${c ? t("net.sub", { when: fmtDate(c.ts), how: t("net.trigger." + c.trigger) }) : t("net.never")}</div></div>
      <span class="spacer"></span>${admin ? html`<button class="btn primary" disabled=${st.running} onClick=${run}>${st.running ? t("net.running") : t("net.run")}</button>` : null}</div>
    ${st.running ? html`<div class="card" style="margin-bottom:var(--gap)"><div class="row small"><span>${t("net.step." + (st.step || "start"))}</span><span class="spacer"></span><span class="mono">${st.progress} %</span></div>
      <div class="progress"><span style=${`width:${st.progress}%`}></span></div></div>` : null}
    ${!c && !st.running ? html`<div class="card"><div class="empty">${t("net.never_help")}</div></div>` : null}
    ${c ? html`<div class="card netsum">
        <${Gauge} score=${c.score} />
        <div class="kpis">
          <div><b>${k.download_mbps ?? "—"}</b><span>${t("net.kpi.download")}</span></div>
          <div><b>${k.ping_internet ?? "—"}</b><span>${t("net.kpi.ping")}</span></div>
          <div><b>${k.wifi_devices ?? "—"}</b><span>${t("net.kpi.wifi")}</span></div>
          <div><b class=${k.weak_devices ? "warn-ink" : ""}>${k.weak_devices ?? "—"}</b><span>${t("net.kpi.weak")}</span></div>
          ${admin ? html`<div><b class=${k.unknown_devices ? "warn-ink" : ""}>${k.unknown_devices ?? "—"}</b><span>${t("net.kpi.unknown")}</span></div>` : null}
        </div>
        <div class="hist">${data.history.length > 1 ? html`<div class="small faint">${t("net.history")}</div><${Spark} values=${data.history.map(h => h.score)} max=${100} height=${44} />` : null}</div>
      </div>
      <div class="grid2" style="margin-top:var(--gap)">
        <div class="stack"><${Findings} c=${c} /></div>
        <div class="stack"><${OutagesCard} admin=${admin} /><${Updates} fw=${k.firmware} /><${WifiCard} />
          ${admin ? html`<${TrafficCard} />` : null}
          ${admin ? html`<${ScheduleCard} data=${data} onSaved=${load} />` : null}</div>
      </div>` : html`<div class="grid2" style="margin-top:var(--gap)"><div class="stack"><${OutagesCard} admin=${admin} /><${WifiCard} /></div>${admin ? html`<div class="stack"><${TrafficCard} /><${ScheduleCard} data=${data} onSaved=${load} /></div>` : null}</div>`}
  </div>`;
}
