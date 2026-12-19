// Écrans de connexion, création de compte et activation de la double authentification.
import { html, useState, t, api, errMsg, loadAuth, Field, Alert, LangSwitch, Logo, copy, getLang, store } from "./core.js";

function Card({ title, children }) {
  return html`<div class="auth">
    <div class="langs"><${LangSwitch} /></div>
    <div class="card">
      <div class="brand"><${Logo} /><span>home-guardian</span></div>
      <h1>${title}</h1>
      ${children}
    </div></div>`;
}

function useForm(initial) {
  const [v, setV] = useState(initial);
  const bind = k => ({ value: v[k], onInput: e => setV({ ...v, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value }) });
  return [v, setV, bind];
}

export function AuthScreen({ setupNeeded }) {
  const initial = setupNeeded ? "setup" : (location.hash.includes("signup") ? "signup" : "login");
  const [mode, setMode] = useState(initial);
  const [f, setF, bind] = useForm({ username: "", password: "", code: "", remember: false, otp: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e, fn) {
    e.preventDefault(); setErr(""); setBusy(true);
    try { await fn(); } catch (x) { setErr(errMsg(x)); } finally { setBusy(false); }
  }
  const login = e => submit(e, async () => {
    const r = await api("auth/login", { method: "POST", body: { username: f.username, password: f.password, remember: f.remember, code: mode === "mfa" ? f.otp : undefined } });
    if (r.mfa_required) { setMode("mfa"); return; }
    await loadAuth();
  });
  const create = (e, path) => submit(e, async () => {
    await api(path, { method: "POST", body: { code: f.code, username: f.username, password: f.password, lang: getLang() } });
    await loadAuth();
  });

  if (mode === "mfa") return html`<${Card} title=${t("auth.mfa_title")}>
    <p class="muted">${t("auth.mfa_help")}</p>
    <${Alert}>${err}<//>
    <form onSubmit=${login}>
      <input class="code" inputmode="text" autocomplete="one-time-code" autofocus aria-label=${t("auth.mfa_title")} maxlength="20" ...${bind("otp")} />
      <div class="row" style="margin-top:14px"><button type="button" class="btn ghost" onClick=${() => { setMode("login"); setF({ ...f, otp: "" }); }}>${t("auth.back")}</button>
      <span class="spacer"></span><button class="btn primary" disabled=${busy || f.otp.length < 6}>${t("auth.verify")}</button></div>
    </form><//>`;

  if (mode === "setup" || mode === "signup" || mode === "startup") {
    const title = mode === "signup" ? t("auth.signup_title") : t("auth.setup_title");
    return html`<${Card} title=${title}>
      ${mode !== "signup" ? html`<p class="muted">${mode === "setup" ? t("auth.setup_help") : t("auth.recovery_admin")}</p>` : null}
      <${Alert}>${err}<//>
      <form onSubmit=${e => create(e, mode === "signup" ? "auth/signup" : "auth/setup")}>
        <${Field} label=${mode === "signup" ? t("auth.invite_code") : t("auth.setup_code")}>
          <input type="text" autocomplete="off" autocapitalize="characters" required ...${bind("code")} /><//>
        <${Field} label=${t("auth.username")}><input type="text" autocomplete="username" required ...${bind("username")} /><//>
        <${Field} label=${t("auth.password")} hint=${t("auth.pw_rule")}><input type="password" autocomplete="new-password" required minlength="10" ...${bind("password")} /><//>
        <button class="btn primary block" disabled=${busy}>${t("auth.create")}</button>
      </form>
      ${mode !== "setup" ? html`<p style="margin:14px 0 0"><a href="#" onClick=${e => { e.preventDefault(); setMode("login"); setErr(""); }}>${t("auth.have_account")}</a></p>` : null}
    <//>`;
  }

  return html`<${Card} title=${t("auth.login")}>
    <${Alert}>${err}<//>
    <form onSubmit=${login}>
      <${Field} label=${t("auth.username")}><input type="text" autocomplete="username" autofocus required ...${bind("username")} /><//>
      <${Field} label=${t("auth.password")}><input type="password" autocomplete="current-password" required ...${bind("password")} /><//>
      <label class="check"><input type="checkbox" checked=${f.remember} onChange=${e => setF({ ...f, remember: e.target.checked })} /> ${t("auth.remember")}</label>
      <button class="btn primary block" disabled=${busy}>${t("auth.submit")}</button>
    </form>
    <div class="row small" style="margin-top:16px">
      <a href="#signup" onClick=${e => { e.preventDefault(); setMode("signup"); setErr(""); }}>${t("auth.have_invite")}</a>
      <span class="spacer"></span>
      <a href="#" onClick=${e => { e.preventDefault(); setMode("startup"); setErr(""); }}>${t("auth.use_startup_code")}</a>
    </div><//>`;
}

// ------------------------------------------------------------------ double authentification
export function MfaSetup({ forced, onDone }) {
  const [step, setStep] = useState("intro");
  const [data, setData] = useState(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function start() {
    setErr("");
    try { setData(await api("me/totp/setup", { method: "POST" })); setStep("scan"); } catch (x) { setErr(errMsg(x)); }
  }
  async function enable(e) {
    e.preventDefault(); setErr(""); setBusy(true);
    try { const r = await api("me/totp/enable", { method: "POST", body: { code } }); setCodes(r.recovery_codes); setStep("codes"); }
    catch (x) { setErr(errMsg(x)); } finally { setBusy(false); }
  }
  const body = html`
    <${Alert}>${err}<//>
    ${step === "intro" ? html`
      ${forced ? html`<p class="muted">${t("mfa.setup_why")}</p>` : null}
      <button class="btn primary block" onClick=${start}>${t("mfa.start")}</button>` : null}
    ${step === "scan" && data ? html`
      <p class="small">${t("mfa.step1")}</p>
      <div class="qr" dangerouslySetInnerHTML=${{ __html: data.qr_svg }}></div>
      <p class="small muted">${t("mfa.manual")} <code>${data.secret.replace(/(.{4})/g, "$1 ").trim()}</code></p>
      <form onSubmit=${enable}>
        <p class="small">${t("mfa.step2")}</p>
        <input class="code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" autofocus aria-label=${t("mfa.step2")} value=${code} onInput=${e => setCode(e.target.value)} />
        <button class="btn primary block" style="margin-top:12px" disabled=${busy || code.replace(/\D/g, "").length !== 6}>${t("mfa.activate")}</button>
      </form>` : null}
    ${step === "codes" ? html`
      <h2>${t("mfa.codes_title")}</h2>
      <p class="small muted">${t("mfa.codes_help")}</p>
      <div class="codes mono">${codes.map(c => html`<span>${c}</span>`)}</div>
      <div class="row" style="margin-top:14px"><button class="btn" onClick=${() => copy(codes.join("\n"))}>${t("mfa.copy")}</button>
      <span class="spacer"></span><button class="btn primary" onClick=${async () => { await loadAuth(); onDone && onDone(); }}>${t("mfa.codes_done")}</button></div>` : null}`;
  if (!forced) return body;
  return html`<${Card} title=${t("mfa.setup_title")}>${body}
    <p class="small" style="margin-top:16px"><a href="#" onClick=${async e => { e.preventDefault(); await api("auth/logout", { method: "POST" }); store.set({ auth: null }); loadAuth(); }}>${t("nav.logout")}</a></p><//>`;
}
