// Alexa : page d'accord (ouverte par l'application Alexa) et réglages de la skill privée.
import { AlexaPresenceCard } from "./comfort.js";
import { html, useState, useEffect, t, api, errMsg, Icon, Field, Alert, fmtDate, ago, toast, copy, Logo } from "./core.js";

async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (e.message !== "cancelled") toast(errMsg(e), "err"); return null; }
}

// ------------------------------------------------------------------ accord de liaison (dans l'application Alexa)
export function AlexaLink({ user }) {
  const q = new URLSearchParams(location.hash.split("?")[1] || "");
  const redirect = q.get("redirect_uri") || "", state = q.get("state") || "";
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function allow() {
    setBusy(true); setErr("");
    try { const r = await api("alexa/oauth/approve", { method: "POST", body: { redirect_uri: redirect, state } }); location.href = r.redirect; }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  }
  function deny() {
    if (!/^https:\/\/(pitangui|layla)\.amazon\.com\/|^https:\/\/alexa\.amazon\.co\.jp\//.test(redirect)) { location.hash = "#/home"; return; }
    location.href = redirect + (redirect.includes("?") ? "&" : "?") + new URLSearchParams({ state, error: "access_denied" });
  }
  return html`<div class="auth"><div class="card">
    <div class="brand"><${Logo} /><span>home-guardian</span></div>
    <h1 style="font-size:20px">${t("alexa.consent_title")}</h1>
    <p class="muted">${t("alexa.consent_who", { user: user.username })}</p>
    <ul class="small consent"><li>✓ ${t("alexa.consent_1")}</li><li>✓ ${t("alexa.consent_2")}</li><li>✓ ${t("alexa.consent_3")}</li>
      <li class="no">✗ ${t("alexa.consent_no")}</li></ul>
    <${Alert}>${err}<//>
    ${!redirect ? html`<${Alert}>${t("alexa.consent_bad")}<//>` : null}
    <div class="row" style="margin-top:16px"><button class="btn ghost" onClick=${deny}>${t("alexa.deny")}</button><span class="spacer"></span>
      <button class="btn primary" disabled=${busy || !redirect} onClick=${allow}>${t("alexa.allow")}</button></div>
    <p class="small faint" style="margin-top:14px">${t("alexa.consent_revoke")}</p>
  </div></div>`;
}

// ------------------------------------------------------------------ réglages › Alexa
function Val({ label, value, secret }) {
  const [show, setShow] = useState(!secret);
  return html`<div class="aval"><span class="small muted">${label}</span>
    <code class="mono">${value ? (show ? value : "••••••••••••") : "—"}</code>
    ${value && secret ? html`<button class="btn small ghost" onClick=${() => setShow(!show)}>${show ? t("alexa.hide") : t("alexa.show")}</button>` : null}
    ${value ? html`<button class="btn small ghost" aria-label=${t("alexa.copy")} onClick=${() => { copy(value); toast(t("alexa.copied")); }}><${Icon} name="copy" /></button>` : null}</div>`;
}

export function AlexaSettings() {
  const [st, setSt] = useState(null);
  const [sec, setSec] = useState(null);
  const [base, setBase] = useState(() => {
    try { const s = localStorage.getItem("hg_public_url"); if (s) return s; } catch { /* rien */ }
    const here = location.origin + location.pathname.replace(/[^/]*$/, "");
    return location.protocol === "https:" ? here.replace(/\/$/, "") : "https://example.com/home-guardian";
  });
  const load = () => api("alexa").then(setSt).catch(e => toast(errMsg(e), "err"));
  useEffect(() => { load(); }, []);
  useEffect(() => { try { localStorage.setItem("hg_public_url", base); } catch { /* rien */ } }, [base]);
  if (!st) return html`<div class="faint">…</div>`;
  const b = base.replace(/\/+$/, "");
  async function generate() {
    if (st.configured && !confirm(t("alexa.regen_confirm"))) return;
    const r = await act(() => api("alexa/credentials", { method: "POST" }), t("alexa.generated"));
    if (r) { setSec(r); load(); }
  }
  async function reveal() { const r = await act(() => api("alexa/secrets")); if (r) setSec(r); }
  async function download() {
    const r = await act(() => api("alexa/lambda"));
    if (!r) return;
    const blob = new Blob([r.content], { type: "text/x-python" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "lambda_function.py"; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  async function saveExpose(exclude, scenes) {
    const r = await act(() => api("alexa/settings", { method: "PUT", body: { exclude, scenes } }));
    if (r) setSt(s => ({ ...s, exclude, scenes, endpoints: r.endpoints }));
  }
  return html`<div class="stack">
    <div class="card"><div class="card-title"><${Icon} name="mic" /><h2>${t("alexa.title")}</h2><span class="spacer"></span>
        <span class="pill ${st.links.length ? "ok" : st.configured ? "info" : ""}">${st.links.length ? t("alexa.st_linked") : st.configured ? t("alexa.st_ready") : t("alexa.st_off")}</span></div>
      <p class="small muted">${t("alexa.intro")}</p>
      ${st.last ? html`<p class="small">${t("alexa.last", { when: ago(st.last.ts), what: st.last.directive })}</p>` : null}
      ${st.links.length ? html`<table class="small"><tbody>${st.links.map(l => html`<tr><td>${l.username}</td><td>${t("alexa.linked_on", { when: fmtDate(l.created) })}</td>
        <td>${l.last_used ? t("alexa.used", { when: ago(l.last_used) }) : ""}</td>
        <td><button class="btn small ghost" onClick=${async () => { if (confirm(t("alexa.unlink_confirm")) && await act(() => api(`alexa/links/${l.user_id}`, { method: "DELETE" }))) load(); }}>${t("alexa.unlink")}</button></td></tr>`)}</tbody></table>` : null}
    </div>

    <div class="card"><h2>${t("alexa.values")}</h2>
      <${Field} label=${t("alexa.public_url")} hint=${t("alexa.public_url_help")}><input value=${base} onInput=${e => setBase(e.target.value)} /><//>
      <div class="row wrap" style="gap:8px;margin:4px 0 12px">
        <button class="btn small ${st.configured ? "" : "primary"}" onClick=${generate}>${st.configured ? t("alexa.regen") : t("alexa.gen")}</button>
        ${st.configured && !sec ? html`<button class="btn small" onClick=${reveal}>${t("alexa.reveal")}</button>` : null}
        <button class="btn small" onClick=${download}><${Icon} name="download" />${t("alexa.download")}</button></div>
      <h3 class="small muted">${t("alexa.for_skill")}</h3>
      <${Val} label=${t("alexa.v_auth")} value=${b + "/api/alexa/oauth/authorize"} />
      <${Val} label=${t("alexa.v_token")} value=${b + "/api/alexa/oauth/token"} />
      <${Val} label=${t("alexa.v_client")} value=${st.client_id} />
      <${Val} label=${t("alexa.v_secret")} value=${sec?.client_secret} secret />
      <${Val} label=${t("alexa.v_scheme")} value="HTTP Basic" />
      <${Val} label=${t("alexa.v_scope")} value="home" />
      <h3 class="small muted" style="margin-top:12px">${t("alexa.for_lambda")}</h3>
      <${Val} label="HG_URL" value=${b} />
      <${Val} label="HG_LAMBDA_SECRET" value=${sec?.lambda_secret} secret />
      ${st.configured && !sec ? html`<p class="small faint">${t("alexa.secrets_hidden")}</p>` : null}
    </div>

    <div class="card"><h2>${t("alexa.steps")}</h2>
      <ol class="small steps">
        <li>${t("alexa.s1")} <a href="https://developer.amazon.com/alexa/console/ask" target="_blank" rel="noopener">developer.amazon.com</a></li>
        <li>${t("alexa.s2")}</li><li>${t("alexa.s3")}</li><li>${t("alexa.s4")}</li><li>${t("alexa.s5")}</li>
        <li>${t("alexa.s6")}</li><li>${t("alexa.s7")}</li><li>${t("alexa.s8")}</li></ol>
      <p class="small faint">${t("alexa.frontal")}</p>
    </div>

    <${AlexaPresenceCard} />

    <div class="card"><div class="card-title"><h2>${t("alexa.expose")}</h2><span class="spacer"></span><span class="small muted">${t("alexa.n_endpoints", { n: st.endpoints })}</span></div>
      <p class="small muted">${t("alexa.expose_help")}</p>
      ${st.devices.map(d => html`<label class="row small" style="gap:8px;padding:4px 0"><input type="checkbox" checked=${!st.exclude.includes(d.id)}
        onChange=${e => saveExpose(e.target.checked ? st.exclude.filter(x => x !== d.id) : [...st.exclude, d.id], st.scenes)} />${d.name}${d.channels > 1 ? html` <span class="faint">(${t("alexa.channels", { n: d.channels })})</span>` : null}</label>`)}
      <label class="row small" style="gap:8px;padding:6px 0;border-top:1px solid var(--line);margin-top:6px"><input type="checkbox" checked=${st.scenes} onChange=${e => saveExpose(st.exclude, e.target.checked)} />${t("alexa.scenes")}</label>
      <p class="small faint">${t("alexa.rediscover")}</p>
    </div>
  </div>`;
}
