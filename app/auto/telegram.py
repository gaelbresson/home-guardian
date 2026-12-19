"""Bot Telegram : notifications, boutons de confirmation / annulation, quelques commandes.

Le bot interroge Telegram (getUpdates, appel sortant) : rien n'est exposé sur Internet. Seules les
conversations privées liées à un compte home-guardian (code à usage unique généré dans l'appli)
sont écoutées. Les boutons « Faire / Ignorer / Annuler » ne sont envoyés qu'aux administrateurs
et vérifiés à nouveau à chaque appui.
"""

import asyncio
import html
import json
import logging
import re
import time

import httpx

from .. import db, events, security
from . import engine, i18n, presence

log = logging.getLogger("hg.telegram")
API = "https://api.telegram.org"
CODE_TTL = 15 * 60
LEVELS = ("all", "important", "off")


def esc(s):
    return html.escape(str(s or ""), quote=False)


def md_to_tg(text):
    """Réponse de l'assistant (Markdown léger) → HTML accepté par Telegram."""
    out = []
    for line in esc(text).splitlines():
        m = re.match(r"^\s*#{1,6}\s+(.*)$", line)
        if m:
            line = f"<b>{m.group(1)}</b>"
        line = re.sub(r"^(\s*)[-*]\s+", r"\1• ", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        line = re.sub(r"`([^`]+)`", r"<code>\1</code>", line)
        out.append(line)
    return "\n".join(out)


def assistant_enabled():
    return bool((db.get_setting("telegram_assistant") or {}).get("enabled", True))


class Telegram:
    def __init__(self):
        self.engine = None
        self.state = {"status": "off", "bot": None, "error": None}
        self.codes: dict[str, tuple[int, float]] = {}     # code -> (user_id, expiration)
        self.sent: dict[int, list[tuple[int, int, str]]] = {}   # décision -> [(chat, message, langue)]
        self.offset = 0
        self.task = None
        self.http = None
        self.asking: set[int] = set()          # conversations dont l'assistant prépare une réponse

    # ------------------------------------------------------------------ configuration
    def token(self):
        return security.get_secret("telegram_token")

    async def configure(self, token):
        """Vérifie le jeton auprès de Telegram (getMe) avant de l'enregistrer."""
        token = (token or "").strip()
        if not token:
            security.set_secret("telegram_token", None)
            await self.stop()
            self.state = {"status": "off", "bot": None, "error": None}
            return self.state
        me = await self._call("getMe", token=token)
        security.set_secret("telegram_token", token)
        db.set_setting("telegram_bot", me.get("username"))
        await self.stop()
        await self.start()
        return self.state

    async def start(self):
        if not self.token():
            self.state = {"status": "off", "bot": None, "error": None}
            return
        self.state = {"status": "starting", "bot": db.get_setting("telegram_bot"), "error": None}
        self.task = asyncio.create_task(self._poll(), name="telegram")

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        if self.http:
            await self.http.aclose()
            self.http = None

    async def _call(self, method, token=None, timeout=15, **params):
        token = token or self.token()
        if not token:
            raise RuntimeError("telegram_not_configured")
        if self.http is None:
            self.http = httpx.AsyncClient(timeout=httpx.Timeout(timeout + 10))
        try:
            r = await self.http.post(f"{API}/bot{token}/{method}", json=params, timeout=timeout + 10)
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise RuntimeError(f"telegram_unreachable: {type(e).__name__}")
        if not data.get("ok"):
            raise RuntimeError(f"telegram_error: {data.get('description', r.status_code)}")
        return data["result"]

    # ------------------------------------------------------------------ réception
    async def _poll(self):
        backoff = 2
        while True:
            try:
                ups = await self._call("getUpdates", timeout=30, offset=self.offset, allowed_updates=["message", "callback_query"])
                self.state.update(status="running", error=None)
                backoff = 2
                for u in ups:
                    self.offset = max(self.offset, u["update_id"] + 1)
                    try:
                        await self.handle(u)
                    except Exception:
                        log.exception("Message Telegram")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                msg = str(e)
                self.state.update(status="error", error=msg[:200])
                if "401" in msg or "Unauthorized" in msg:
                    log.warning("Jeton Telegram refusé : bot arrêté")
                    return
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 300)

    def chat_user(self, chat_id):
        r = db.one("SELECT u.*, t.level FROM telegram_chats t JOIN users u ON u.id=t.user_id WHERE t.chat_id=?", (chat_id,))
        return r

    async def handle(self, u):
        if "callback_query" in u:
            return await self._callback(u["callback_query"])
        m = u.get("message") or {}
        chat = m.get("chat") or {}
        if chat.get("type") != "private":
            return
        text = (m.get("text") or "").strip()
        cid = chat["id"]
        user = self.chat_user(cid)
        if text.startswith("/start"):
            code = text[6:].strip().upper()
            if code:
                return await self._link(cid, code, m.get("from") or {})
        if not user:
            return await self.send(cid, i18n.t("tg.not_linked", "fr") + "\n\n" + i18n.t("tg.not_linked", "en"))
        lang = user["lang"]
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        if cmd in ("/etat", "/status", "/start"):
            await self.send(cid, self.status_text(lang))
        elif cmd == "/presence":
            await self.send(cid, self.presence_text(lang))
        elif cmd in ("/attente", "/pending"):
            pend = engine.decisions(20, ("pending",))
            if not pend:
                await self.send(cid, i18n.t("tg.no_pending", lang))
            for d in pend:
                await self._send_decision(cid, d, lang, user["role"] == "admin")
        elif cmd in ("/nouveau", "/new"):
            self._forget_chat(user["id"])
            await self.send(cid, i18n.t("tg.ai_new", lang))
        elif text and not text.startswith("/") and assistant_enabled():
            asyncio.create_task(self._ask(cid, dict(user), text[:2000]))   # sans bloquer la réception
        else:
            await self.send(cid, i18n.t("tg.help", lang) + ("\n" + i18n.t("tg.help_ai", lang) if assistant_enabled() else ""))

    # ------------------------------------------------------------------ assistant
    def _forget_chat(self, uid):
        m = db.get_setting("telegram_ai_chats") or {}
        m.pop(str(uid), None)
        db.set_setting("telegram_ai_chats", m)

    def _chat_for(self, uid):
        """Conversation « Telegram » de la personne : reprise si récente (6 h), sinon nouvelle."""
        from .. import security as sec
        m = db.get_setting("telegram_ai_chats") or {}
        cur = db.one("SELECT * FROM ai_chats WHERE id=? AND user_id=?", (m.get(str(uid)), uid)) if m.get(str(uid)) else None
        if cur and db.now() - (cur["updated"] or 0) < 6 * 3600:
            return cur
        cid = "c" + sec.new_code(10).lower()
        db.run("INSERT INTO ai_chats(id, user_id, title, created, updated) VALUES(?,?,?,?,?)",
               (cid, uid, "Telegram " + time.strftime("%d/%m %H:%M"), db.now(), db.now()))
        m[str(uid)] = cid
        db.set_setting("telegram_ai_chats", m)
        return db.one("SELECT * FROM ai_chats WHERE id=?", (cid,))

    async def _typing(self, cid):
        while True:
            try:
                await self._call("sendChatAction", chat_id=cid, action="typing")
            except Exception:
                pass
            await asyncio.sleep(4.5)

    async def _ask(self, cid, user, text):
        from ..assistant import claude
        lang = user.get("lang") or "fr"
        if not claude.configured():
            return await self.send(cid, i18n.t("err.ai_not_configured", lang))
        if cid in self.asking:
            return await self.send(cid, i18n.t("tg.ai_busy", lang))
        self.asking.add(cid)
        typing = asyncio.create_task(self._typing(cid))
        try:
            chat = self._chat_for(user["id"])
            db.run("INSERT INTO ai_messages(chat_id, role, text, ts) VALUES(?,?,?,?)", (chat["id"], "user", text, db.now()))
            try:
                hint = ("(Message reçu sur Telegram : réponds en quelques lignes, sans tableau.)\n" if lang != "en"
                        else "(Message received on Telegram: answer in a few lines, no tables.)\n")
                r = await claude.run(hint + text, user, kind="telegram", resume=chat["session_id"])
            except claude.Refused as e:
                return await self.send(cid, "⏳ " + esc(i18n.t("err." + e.detail["code"], lang, **e.detail)))
            if r["status"] != "ok" and not r["text"]:
                return await self.send(cid, "⚠️ " + esc(i18n.t("err.ai_failed", lang, message=str(r.get("error"))[:150])))
            reply = r["text"] or "…"
            db.run("INSERT INTO ai_messages(chat_id, role, text, tools, share, ts) VALUES(?,?,?,?,?,?)",
                   (chat["id"], "assistant", reply, json.dumps(r["tools"]), r["share"], db.now()))
            db.run("UPDATE ai_chats SET session_id=COALESCE(?, session_id), updated=? WHERE id=?", (r["session_id"], db.now(), chat["id"]))
            events.audit(user["username"], "telegram", "assistant.ask", chat["id"], {"tools": r["tools"], "share": r["share"]})
            await self.send(cid, md_to_tg(reply))
        except Exception:
            log.exception("Assistant Telegram")
            await self.send(cid, "⚠️ " + esc(i18n.t("err.ai_failed", lang, message="erreur interne")))
        finally:
            typing.cancel()
            self.asking.discard(cid)

    async def _link(self, cid, code, frm):
        uid, exp = self.codes.get(code, (None, 0))
        if not uid or exp < time.time():
            return await self.send(cid, i18n.t("tg.bad_code", "fr") + "\n" + i18n.t("tg.bad_code", "en"))
        self.codes.pop(code, None)
        name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or frm.get("username") or ""
        db.run("DELETE FROM telegram_chats WHERE chat_id=? AND user_id<>?", (cid, uid))
        db.run("INSERT INTO telegram_chats(user_id, chat_id, tg_name, linked) VALUES(?,?,?,?) "
               "ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id, tg_name=excluded.tg_name, linked=excluded.linked",
               (uid, cid, name[:60], db.now()))
        u = db.one("SELECT username, lang FROM users WHERE id=?", (uid,))
        events.audit(u["username"], "telegram", "telegram.link", name)
        await self.send(cid, i18n.t("tg.linked", u["lang"], user=esc(u["username"])) + "\n\n" + i18n.t("tg.help", u["lang"]))

    async def _callback(self, q):
        cid = (q.get("message") or {}).get("chat", {}).get("id")
        user = self.chat_user(cid)
        try:
            kind, did, answer = q.get("data", "").split(":")
            did = int(did)
            assert kind == "d" and answer in ("ok", "no", "undo")
        except (ValueError, AssertionError):
            return await self._call("answerCallbackQuery", callback_query_id=q["id"])
        lang = user["lang"] if user else "fr"
        if not user or user["role"] != "admin":
            return await self._call("answerCallbackQuery", callback_query_id=q["id"], text=i18n.t("tg.not_allowed", lang), show_alert=True)
        try:
            d = await self.engine.decide(did, answer, f"{user['username']} (Telegram)")
            txt = i18n.t("auto.status." + d["status"], lang)
            events.audit(user["username"], "telegram", "auto.decide", str(did), {"answer": answer})
        except (ValueError, LookupError) as e:
            txt = i18n.t("err." + str(e), lang)
        await self._call("answerCallbackQuery", callback_query_id=q["id"], text=txt[:190])

    # ------------------------------------------------------------------ envoi
    async def send(self, chat_id, text, buttons=None):
        if not self.token():
            return None
        params = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": [buttons]}
        try:
            return await self._call("sendMessage", **params)
        except RuntimeError as e:
            log.info("Envoi Telegram impossible : %s", e)
            return None

    def recipients(self, who="admins", important=False):
        rows = db.q("SELECT u.id, u.username, u.role, u.lang, t.chat_id, t.level FROM telegram_chats t JOIN users u ON u.id=t.user_id")
        out = []
        for r in rows:
            if r["level"] == "off" or (r["level"] == "important" and not important):
                continue
            if who == "admins" and r["role"] != "admin":
                continue
            out.append(r)
        return out

    def _decision_text(self, d, lang):
        what, acts = engine.describe(d, lang)
        head = {"pending": "❓", "done": "✅", "partial": "⚠️", "failed": "❌", "notified": "🔔"}.get(d["status"], "🔔")
        lines = [f"{head} <b>{esc(d['rule_name'])}</b>", esc(what)]
        if acts:
            key = {"notified": "tg.proposal", "pending": "tg.to_confirm", "done": "tg.done", "partial": "tg.done",
                   "failed": "tg.failed", "refused": "tg.proposal", "expired": "tg.proposal", "undone": "tg.done"}.get(d["status"], "tg.proposal")
            effect = [a for a in d["actions"] if a["kind"] != "notify"]
            if effect:
                lines.append(i18n.t(key, lang) + " " + esc(", ".join(engine.action_text(a, d["context"], lang) for a in effect)))
            for a in d["actions"]:
                if a["kind"] == "notify" and a.get("text"):
                    lines.append(esc(a["text"]))
        if d["status"] in ("refused", "expired", "undone", "done", "partial", "failed") and d.get("decided_by") not in (None, "auto"):
            lines.append("<i>" + esc(i18n.t("auto.status." + d["status"], lang)) + (f" — {esc(d['decided_by'])}" if d.get("decided_by") else "") + "</i>")
        elif d["status"] in ("refused", "expired", "undone"):
            lines.append("<i>" + esc(i18n.t("auto.status." + d["status"], lang)) + "</i>")
        return "\n".join(lines)

    def _buttons(self, d, lang, admin):
        if not admin:
            return None
        if d["status"] == "pending":
            return [{"text": "✅ " + i18n.t("tg.btn_ok", lang), "callback_data": f"d:{d['id']}:ok"},
                    {"text": "✖ " + i18n.t("tg.btn_no", lang), "callback_data": f"d:{d['id']}:no"}]
        if d["status"] in ("done", "partial") and d.get("undo") and (d.get("expires") or 0) > time.time():
            return [{"text": "↩ " + i18n.t("tg.btn_undo", lang), "callback_data": f"d:{d['id']}:undo"}]
        return None

    async def _send_decision(self, cid, d, lang, admin):
        m = await self.send(cid, self._decision_text(d, lang), self._buttons(d, lang, admin))
        if m:
            self.sent.setdefault(d["id"], []).append((cid, m["message_id"], lang, admin))

    async def decision(self, d, rule):
        """Appelé par le moteur à chaque décision (sauf en mode « journal seulement »)."""
        if not self.token():
            return
        important = d["status"] in ("pending", "done", "partial", "failed") or \
            (d["context"].get("type") in ("device.new", "network.alert", "traffic.spike", "traffic.night_upload",
                                          "network.restored", "network.slow", "system.health", "backup.failed",
                                          "energy.idle", "energy.away_on", "vacation.on", "vacation.off"))
        for r in self.recipients(rule["recipients"], important):
            await self._send_decision(r["chat_id"], d, r["lang"], r["role"] == "admin")

    async def decision_update(self, d):
        """Met à jour les messages déjà envoyés (boutons retirés, état ajouté)."""
        for cid, mid, lang, admin in self.sent.get(d["id"], []):
            try:
                params = {"chat_id": cid, "message_id": mid, "text": self._decision_text(d, lang), "parse_mode": "HTML"}
                b = self._buttons(d, lang, admin)
                params["reply_markup"] = {"inline_keyboard": [b] if b else []}
                await self._call("editMessageText", **params)
            except RuntimeError:
                pass

    # ------------------------------------------------------------------ commandes
    def status_text(self, lang):
        from ..devices import registry
        from ..network import checkup
        c = checkup.get()
        devs = registry.all_devices()
        on = sum(1 for d in devs if d["active"])
        unk = sum(1 for d in devs if d["active"] and d["trust"] == "unknown")
        pend = len(engine.decisions(50, ("pending",)))
        lines = ["🏠 <b>home-guardian</b>",
                 i18n.t("tg.st_score", lang, score=c["score"]) if c else i18n.t("tg.st_no_checkup", lang),
                 i18n.t("tg.st_devices", lang, on=on, unknown=unk),
                 self.presence_text(lang, short=True)]
        if pend:
            lines.append(i18n.t("tg.st_pending", lang, n=pend))
        return "\n".join(x for x in lines if x)

    def presence_text(self, lang, short=False):
        ps = [p for p in presence.all_persons() if p["macs"]]
        if not ps:
            return "" if short else i18n.t("tg.no_persons", lang)
        home = [p["name"] for p in ps if p["home"]]
        if short:
            return i18n.t("tg.st_home", lang, names=", ".join(home)) if home else i18n.t("tg.st_nobody", lang)
        return "\n".join(f"{'🟢' if p['home'] else '⚪'} {esc(p['name'])}" for p in ps)

    def new_code(self, user_id):
        now = time.time()
        self.codes = {c: v for c, v in self.codes.items() if v[1] > now and v[0] != user_id}
        code = security.new_code(8).upper()
        self.codes[code] = (user_id, now + CODE_TTL)
        return code
