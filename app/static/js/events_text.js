// Texte lisible d'un événement (partagé par le fil d'activité et les fiches).
import { t } from "./core.js";

export function fmtDur(sec) {
  sec = Math.round(sec || 0);
  const en = document.documentElement.lang === "en";
  if (sec < 60) return `${sec} s`;
  if (sec < 3600) return `${Math.floor(sec / 60)} min`;
  if (sec < 86400) return `${Math.floor(sec / 3600)} h ${String(Math.floor(sec % 3600 / 60)).padStart(2, "0")}`;
  return `${Math.floor(sec / 86400)} ${en ? "d" : "j"} ${Math.floor(sec % 86400 / 3600)} h`;
}

export function eventText(e) {
  const d = e.data || {};
  const vars = { ...d, name: d.name || d.ip || e.device || t("ev.unknown_device") };
  if (e.type === "device.identity_changed" && d.changes) {
    const parts = [];
    if (d.changes.opened_ports) parts.push(t("ev.change.ports", { ports: d.changes.opened_ports.join(", ") }));
    if (d.changes.os) parts.push(t("ev.change.os", { from: d.changes.os[0], to: d.changes.os[1] }));
    if (d.changes.model) parts.push(t("ev.change.model", { from: d.changes.model[0], to: d.changes.model[1] }));
    vars.changes = parts.join(" · ");
  }
  if (e.type === "device.trust_changed") vars.trust = t("dev.trust." + d.trust);
  let k = "ev." + e.type;
  if (e.type === "home.switch") { k += d.on ? "_on" : "_off"; vars.ch = d.channels > 1 ? t("home.channel", { n: +d.dp }) : ""; }
  if (e.type === "home.cloud") k += d.blocked ? "_cut" : "_open";
  if (e.type === "sensor.on" || e.type === "sensor.off") {
    if (["presence", "occupancy", "motion", "moving"].includes(d.device_class)) k += "_presence";
    vars.sensor = d.sensor_name || "";
  }
  if (e.type === "home.scene" && d.failed) k += "_partial";
  if (e.type === "network.checkup") {
    const lang = document.documentElement.lang === "en" ? "en" : "fr";
    vars.extra = (d.new_critical || []).length ? " — " + d.new_critical.map(x => x[lang]).join(" · ") : "";
    vars.delta = d.prev != null && d.prev !== d.score ? ` (${d.score > d.prev ? "+" : ""}${d.score - d.prev})` : "";
  }
  if (e.type === "auto.decision") vars.status = t("auto.status." + d.status);
  if (e.type === "network.alert") {
    const lang = document.documentElement.lang === "en" ? "en" : "fr";
    vars.extra = (d.new_critical || []).length ? " — " + d.new_critical.map(x => x[lang]).join(" · ") : "";
    vars.delta = d.prev != null && d.prev !== d.score ? ` (${d.score > d.prev ? "+" : ""}${d.score - d.prev})` : "";
  }
  if (e.type === "network.fix") vars.fix = t("fix." + String(d.id).split(":")[0]);
  if (e.type === "network.outage" || e.type === "network.restored") {
    vars.kind = t("out.kind." + d.kind); vars.dur = fmtDur(d.duration);
    if (d.began) vars.since = new Date(d.began * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  if (e.type === "system.health") {
    const vals = { ...(d.values || {}) };
    if (vals.error) { const ek = "err." + vals.error, es = t(ek); if (es !== ek) vals.error = es; }
    if (vals.ts || vals.since) vals.when = new Date((vals.ts || vals.since) * 1000).toLocaleString();
    const hk = `health.${d.check}.${d.code}`; vars.msg = t(hk, vals); if (vars.msg === hk) vars.msg = t("health.any." + d.code, vals);
    vars.what = t("health.name." + d.check);
    if (d.code === "recovered") k += "_ok";
  }
  if (e.type === "backup.failed") vars.error = t("err." + d.error);
  if (e.type === "vacation.on" || e.type === "vacation.off") vars.how = t("vac.trigger." + d.trigger);
  const s = t(k, vars);
  return s === k ? e.type : s;
}
