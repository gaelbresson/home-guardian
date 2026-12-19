// Assistant : conversation avec Claude (abonnement), budget de la fenêtre de 5 h, rapports, réglages, MCP.
import { TelegramAssistantCard } from "./comfort.js";
import { html, useState, useEffect, useRef, t, api, errMsg, useStore, Icon, Modal, Field, Alert, fmtDate, fmtTime, ago, toast, copy, getLang } from "./core.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}
const pct = v => (v ?? 0).toLocaleString(getLang() === "fr" ? "fr-FR" : "en-GB", { maximumFractionDigits: 1 });

// Texte de Claude : échappé par Preact ; gras **…** et listes simples rendus proprement.
function Rich({ text }) {
  return html`<div class="rich">${text.split(/\n{2,}/).map(par => {
    const lines = par.split("\n");
    const isList = lines.every(l => /^\s*([-*•]|\d+[.)])\s+/.test(l));
    const inline = s => s.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map(x => x.startsWith("**") && x.endsWith("**") ? html`<b>${x.slice(2, -2)}</b>`
      : x.startsWith("`") && x.endsWith("`") ? html`<code>${x.slice(1, -1)}</code>` : x);
    return isList ? html`<ul>${lines.map(l => html`<li>${inline(l.replace(/^\s*([-*•]|\d+[.)])\s+/, ""))}</li>`)}</ul>`
      : html`<p>${lines.map((l, i) => html`${i ? html`<br />` : null}${inline(l)}`)}</p>`;
  })}</div>`;
}

// ------------------------------------------------------------------ jauge de budget
export function BudgetBar({ b, compact }) {
  if (!b) return null;
  const used = Math.min(b.used, b.limit), ratio = b.limit ? used / b.limit : 0;
  const cls = ratio >= 0.9 ? "crit" : ratio >= 0.6 ? "warn" : "ok";
  return html`<div class="budget ${compact ? "compact" : ""}">
    <div class="row small"><span>${t("ai.budget", { used: pct(b.used), limit: pct(b.limit) })}</span><span class="spacer"></span>
      <span class="faint">${b.window_end ? t("ai.window_end", { time: fmtTime(b.window_end) }) : t("ai.window_rolling")}</span></div>
    <div class="bbar"><span class=${cls} style=${`width:${Math.min(100, ratio * 100)}%`}></span></div>
    ${!compact ? html`<div class="small faint">${b.measured ? t("ai.measured") : t("ai.estimated")}${b.account_util != null ? " · " + t("ai.account_util", { v: pct(b.account_util) }) : ""}</div>` : null}
  </div>`;
}

// ------------------------------------------------------------------ conversation
function Chat({ st, onBudget }) {
  const [chats, setChats] = useState(st.chats);
  const [cur, setCur] = useState(st.chats[0]?.id || null);
  const [msgs, setMsgs] = useState([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const end = useRef(null);
  useEffect(() => { if (cur) api(`assistant/chats/${cur}`).then(r => setMsgs(r.messages)).catch(() => setMsgs([])); else setMsgs([]); }, [cur]);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [msgs.length, busy]);
  async function send(e, preset) {
    e && e.preventDefault();
    const q = (preset || text).trim();
    if (!q || busy) return;
    setErr(""); setBusy(true);
    let id = cur;
    try {
      if (!id) { id = (await api("assistant/chats", { method: "POST" })).id; setCur(id); setChats(c => [{ id, title: q.slice(0, 60), updated: Date.now() / 1000 }, ...c]); }
      setMsgs(m => [...m, { role: "user", text: q, ts: Date.now() / 1000, id: "tmp" }]);
      setText("");
      const r = await api(`assistant/chats/${id}/ask`, { method: "POST", body: { text: q } });
      setMsgs(m => [...m, r.message]);
      onBudget(r.budget);
    } catch (x) { setErr(errMsg(x)); }
    setBusy(false);
  }
  async function remove(id) {
    if (!(await act(() => api(`assistant/chats/${id}`, { method: "DELETE" })))) return;
    setChats(c => c.filter(x => x.id !== id));
    if (cur === id) setCur(null);
  }
  const ideas = ["ai.idea1", "ai.idea2", "ai.idea3", "ai.idea4"].map(k => t(k));
  return html`<div class="chatwrap">
    <aside class="chatlist card">
      <button class="btn small primary block" onClick=${() => { setCur(null); setErr(""); }}><${Icon} name="plus" />${t("ai.new_chat")}</button>
      <ul>${chats.map(c => html`<li class=${c.id === cur ? "on" : ""}><button class="lnk" onClick=${() => setCur(c.id)}>${c.title || t("ai.untitled")}</button>
        <button class="btn small ghost" aria-label=${t("common.delete")} onClick=${() => remove(c.id)}>✕</button></li>`)}</ul>
    </aside>
    <section class="card chat">
      <div class="msgs">
        ${!msgs.length && !busy ? html`<div class="hello"><div class="spark"><${Icon} name="sparkle" /></div><p class="muted">${t("ai.hello")}</p>
          <div class="ideas">${ideas.map(q => html`<button class="btn small" disabled=${!st.configured} onClick=${() => send(null, q)}>${q}</button>`)}</div></div>` : null}
        ${msgs.map(m => html`<div class="msg ${m.role}" key=${m.id + m.ts}>
          ${m.role === "assistant" ? html`<${Rich} text=${m.text} />` : html`<p>${m.text}</p>`}
          ${m.role === "assistant" ? html`<div class="meta small faint">${m.tools?.length ? html`<span title=${m.tools.join(", ")}>🔧 ${t("ai.tools", { n: m.tools.length })}</span> · ` : null}
            ${m.share != null ? t("ai.share", { v: pct(m.share) }) : ""}</div>` : null}</div>`)}
        ${busy ? html`<div class="msg assistant thinking"><span class="dots"><i></i><i></i><i></i></span> ${t("ai.thinking")}</div>` : null}
        <div ref=${end}></div>
      </div>
      <${Alert}>${err}<//>
      <form class="ask" onSubmit=${send}>
        <textarea rows="2" placeholder=${st.configured ? t("ai.placeholder") : t("ai.not_configured")} disabled=${!st.configured || busy} value=${text}
          onInput=${e => setText(e.target.value)} onKeyDown=${e => { if (e.key === "Enter" && !e.shiftKey) send(e); }}></textarea>
        <button class="btn primary" disabled=${!st.configured || busy || !text.trim()} aria-label=${t("ai.send")}><${Icon} name="send" /></button>
      </form>
    </section>
  </div>`;
}

// ------------------------------------------------------------------ rapports
function Reports({ admin }) {
  const [list, setList] = useState(null);
  const [busy, setBusy] = useState(false);
  const [sendTg, setSendTg] = useState(false);
  const load = () => api("assistant/reports").then(r => setList(r.reports)).catch(() => setList([]));
  useEffect(load, []);
  async function gen() {
    setBusy(true);
    const r = await act(() => api("assistant/reports", { method: "POST", body: { send: sendTg } }));
    setBusy(false);
    if (r) { toast(r.sent ? t("ai.report_sent", { n: r.sent }) : t("ai.report_done")); load(); }
  }
  return html`<div class="stack">
    ${admin ? html`<div class="card row wrap"><span class="small muted">${t("ai.report_help")}</span><span class="spacer"></span>
      <label class="small row" style="gap:6px"><input type="checkbox" checked=${sendTg} onChange=${e => setSendTg(e.target.checked)} />${t("ai.report_send")}</label>
      <button class="btn small primary" disabled=${busy} onClick=${gen}>${busy ? t("ai.thinking") : t("ai.report_now")}</button></div>` : null}
    ${!list ? html`<div class="faint">…</div>` : !list.length ? html`<div class="card"><div class="empty">${t("ai.no_reports")}</div></div>`
      : list.map(r => html`<div class="card report" key=${r.id}><div class="row small"><b>${fmtDate(r.ts)}</b><span class="spacer"></span>
          <span class="pill ${r.by_ai ? "info" : ""}">${r.by_ai ? t("ai.by_ai") : t("ai.by_template")}</span></div><${Rich} text=${r.text} /></div>`)}
  </div>`;
}

// ------------------------------------------------------------------ page
export function Assistant({ user, tab }) {
  const [st, setSt] = useState(null);
  const cur = tab === "reports" ? "reports" : "chat";
  useEffect(() => { api("assistant").then(setSt).catch(e => toast(errMsg(e), "err")); }, []);
  if (!st) return html`<div><div class="head"><h1>${t("nav.assistant")}</h1></div><div class="faint">…</div></div>`;
  return html`<div>
    <div class="head"><div><h1>${t("nav.assistant")}</h1><div class="muted">${t("ai.sub")}</div></div><span class="spacer"></span>
      <div style="min-width:260px"><${BudgetBar} b=${st.budget} /></div></div>
    ${!st.configured ? html`<div class="alert info">${user.role === "admin" ? html`${t("ai.setup_admin")} <a href="#/settings/assistant">${t("ai.setup_link")}</a>` : t("ai.setup_member")}</div>` : null}
    <nav class="tabs"><a href="#/assistant/chat" class=${cur === "chat" ? "on" : ""}>${t("ai.chat")}</a><a href="#/assistant/reports" class=${cur === "reports" ? "on" : ""}>${t("ai.reports")}</a></nav>
    ${cur === "chat" ? html`<${Chat} st=${st} onBudget=${b => setSt(s => ({ ...s, budget: b }))} />` : html`<${Reports} admin=${user.role === "admin"} />`}
  </div>`;
}

export function ReportTile() {
  const [r, setR] = useState(undefined);
  const last = useStore(s => s.events.find(e => e.type === "assistant.report")?.id);
  useEffect(() => { api("assistant/reports").then(x => setR(x.reports[0] || null)).catch(() => setR(null)); }, [last]);
  return html`<a class="card cardlink tile-body" href="#/assistant/reports"><div class="card-title"><${Icon} name="sparkle" /><h2>${t("tile.w.report")}</h2>
      ${r ? html`<span class="spacer"></span><span class="small faint">${ago(r.ts)}</span>` : null}</div>
    ${r === undefined ? html`<div class="faint">…</div>` : !r ? html`<p class="small muted">${t("ai.no_reports")}</p>` : html`<div class="small clamp"><${Rich} text=${r.text} /></div>`}</a>`;
}

// ------------------------------------------------------------------ réglages › assistant (administrateur)
const DAYS = [0, 1, 2, 3, 4, 5, 6];
export function AssistantSettings() {
  const [st, setSt] = useState(null);
  const [tok, setTok] = useState("");
  const [f, setF] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const load = () => api("assistant").then(r => { setSt(r); setF({ ...r.settings, report: { ...r.settings.report } }); });
  useEffect(() => { load(); }, []);
  if (!st || !f) return html`<div class="faint">…</div>`;
  async function saveToken(e) {
    e.preventDefault(); setErr(""); setBusy(true);
    try { const r = await api("assistant/config", { method: "PUT", body: { token: tok.trim() } }); setTok(""); toast(t("ai.token_ok")); setSt(s => ({ ...s, ...r })); }
    catch (x) { if (x.message !== "cancelled") setErr(errMsg(x)); }
    setBusy(false);
  }
  async function save() {
    const r = await act(() => api("assistant/config", { method: "PUT", body: { model: f.model, limit: +f.limit, max_turns: +f.max_turns, capacity_usd: +f.capacity_usd, report: f.report } }), t("common.saved"));
    if (r) setSt(s => ({ ...s, ...r }));
  }
  const base = location.origin + location.pathname.replace(/[^/]*$/, "");
  const mcpUrl = base + "api/mcp";
  const cmd = `claude mcp add --transport http home-guardian ${mcpUrl} --header "Authorization: Bearer hg_…"`;
  return html`<div class="stack">
    <${TelegramAssistantCard} />
    <div class="card"><div class="card-title"><${Icon} name="sparkle" /><h2>${t("ai.sub_title")}</h2><span class="spacer"></span>
        <span class="pill ${st.configured ? "ok" : ""}">${st.configured ? t("ai.ready") : st.cli ? t("ai.no_token") : t("ai.no_cli")}</span></div>
      <p class="small muted">${t("ai.token_help")}</p>
      <ol class="small steps"><li>${t("ai.step1")} <code class="mono">docker exec -it -e HOME=/data/claude home-guardian claude setup-token</code> <button class="btn small ghost" onClick=${() => copy("docker exec -it -e HOME=/data/claude home-guardian claude setup-token")}><${Icon} name="copy" /></button></li>
        <li>${t("ai.step2")}</li><li>${t("ai.step3")}</li></ol>
      <${Alert}>${err}<//>
      <form class="row wrap" onSubmit=${saveToken}><input type="password" autocomplete="off" style="max-width:380px" placeholder=${st.has_token ? t("ai.token_keep") : "sk-ant-oat01-…"} value=${tok} onInput=${e => setTok(e.target.value)} />
        <button class="btn primary" disabled=${busy || !tok.trim()}>${busy ? t("ai.testing") : t("ai.token_save")}</button>
        ${st.has_token ? html`<button type="button" class="btn ghost" onClick=${async () => { if (confirm(t("ai.token_remove_confirm")) && await act(() => api("assistant/config", { method: "PUT", body: { token: "" } }))) load(); }}>${t("ai.token_remove")}</button>` : null}</form>
    </div>
    <div class="card"><h2>${t("ai.usage_title")}</h2>
      <${BudgetBar} b=${st.budget} />
      <div class="grid2" style="margin-top:12px">
        <${Field} label=${t("ai.limit", { v: f.limit })} hint=${t("ai.limit_help")}><input type="range" min="5" max="50" step="1" value=${f.limit} onInput=${e => setF({ ...f, limit: +e.target.value })} /><//>
        <${Field} label=${t("ai.model")} hint=${t("ai.model_help")}><div class="seg">${["haiku", "sonnet", "opus"].map(m => html`<button class=${f.model === m ? "on" : ""} aria-pressed=${f.model === m} onClick=${() => setF({ ...f, model: m })}>${m[0].toUpperCase() + m.slice(1)}</button>`)}</div><//>
        <${Field} label=${t("ai.max_turns")}><input type="number" min="1" max="20" value=${f.max_turns} onInput=${e => setF({ ...f, max_turns: +e.target.value })} /><//>
        <${Field} label=${t("ai.capacity")} hint=${st.budget.ratio_learned ? t("ai.capacity_learned", { r: pct(st.budget.pct_per_usd) }) : t("ai.capacity_help")}><input type="number" min="0.5" max="500" step="0.5" value=${f.capacity_usd} onInput=${e => setF({ ...f, capacity_usd: +e.target.value })} /><//>
      </div>
      <h3 class="small muted" style="margin:6px 0">${t("ai.report_title")}</h3>
      <div class="row wrap" style="gap:12px">
        <label class="small row" style="gap:6px"><input type="checkbox" checked=${f.report.enabled} onChange=${e => setF({ ...f, report: { ...f.report, enabled: e.target.checked } })} />${t("ai.report_weekly")}</label>
        <select style="width:auto" value=${f.report.weekday} onChange=${e => setF({ ...f, report: { ...f.report, weekday: +e.target.value } })}>${DAYS.map(d => html`<option value=${d}>${t("ai.day." + d)}</option>`)}</select>
        <select style="width:auto" value=${f.report.hour} onChange=${e => setF({ ...f, report: { ...f.report, hour: +e.target.value } })}>${Array.from({ length: 24 }, (_, h) => html`<option value=${h}>${String(h).padStart(2, "0")}:00</option>`)}</select>
        <select style="width:auto" value=${f.report.recipients} onChange=${e => setF({ ...f, report: { ...f.report, recipients: e.target.value } })}>${["admins", "all"].map(x => html`<option value=${x}>${t("ai.rcpt." + x)}</option>`)}</select>
      </div>
      <button class="btn primary" style="margin-top:14px" onClick=${save}>${t("common.save")}</button>
    </div>
    <div class="card"><h2>${t("ai.mcp_title")}</h2>
      <p class="small muted">${t("ai.mcp_help")}</p>
      <dl class="kv small"><dt>URL</dt><dd><code class="mono">${mcpUrl}</code> <button class="btn small ghost" onClick=${() => copy(mcpUrl)}><${Icon} name="copy" /></button></dd>
        <dt>${t("ai.mcp_auth")}</dt><dd>${t("ai.mcp_auth_v")} <a href="#/settings/security">${t("set.security")}</a></dd></dl>
      <p class="small" style="margin:10px 0 4px">${t("ai.mcp_cc")}</p>
      <pre class="cmd">${cmd}</pre>
      <p class="small faint">${t("ai.mcp_safety")}</p>
    </div>
  </div>`;
}
