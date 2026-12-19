"""Objet Tuya simulé (protocole local 3.3) pour les tests : prise à deux voies avec minuteries."""
import json, socket, struct, threading, time
import tinytuya
from tinytuya.core import pack_message, unpack_message, TuyaMessage, AESCipher

PREFIX, SUFFIX = 0x000055AA, 0x0000AA55
VERSION_HEADER = b"3.3" + b"\0" * 12


class FakeTuya:
    def __init__(self, dev_id, key, dps=None, port=0):
        self.id, self.key = dev_id, key.encode()
        self.dps = dps or {"1": False, "2": False, "9": 0, "10": 0}
        self.cipher = AESCipher(self.key)
        self.sock = socket.socket(); self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port)); self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.clients = []; self.commands = []; self.running = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _send(self, conn, seq, cmd, obj, header=True):
        enc = self.cipher.encrypt(json.dumps(obj).encode(), False)
        payload = struct.pack(">I", 0) + ((VERSION_HEADER if header else b"") + enc)
        conn.sendall(pack_message(TuyaMessage(seq, cmd, 0, payload, 0, True, PREFIX, None)))

    def push(self, dps):
        """Changement d'état « bouton mural » : poussé à tous les clients connectés."""
        self.dps.update(dps)
        for c in list(self.clients):
            try:
                self._send(c, 0, 8, {"devId": self.id, "dps": dps, "t": int(time.time())})
            except OSError:
                self.clients.remove(c)

    def _accept(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.clients.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        buf = b""
        while self.running:
            try:
                data = conn.recv(4096)
            except OSError:
                break
            if not data:
                break
            buf += data
            while len(buf) >= 24:
                length = struct.unpack(">I", buf[12:16])[0]
                total = 16 + length
                if len(buf) < total:
                    break
                raw, buf = buf[:total], buf[total:]
                msg = unpack_message(raw, no_retcode=True)
                body = msg.payload
                if body.startswith(b"3.3"):
                    body = body[15:]
                try:
                    req = json.loads(self.cipher.decrypt(body, False)) if body else {}
                except Exception:
                    req = {}
                if msg.cmd == 10:                        # DP_QUERY
                    self._send(conn, msg.seqno, 10, {"devId": self.id, "dps": self.dps}, header=False)
                elif msg.cmd == 7:                       # CONTROL
                    dps = {str(k): v for k, v in (req.get("dps") or {}).items()}
                    self.commands.append(dps)
                    self.dps.update(dps)
                    for c in list(self.clients):         # l'objet confirme son nouvel état à tous
                        try:
                            self._send(c, 0, 8, {"devId": self.id, "dps": dps, "t": int(time.time())})
                        except OSError:
                            pass
                elif msg.cmd == 9:                       # HEART_BEAT
                    conn.sendall(pack_message(TuyaMessage(msg.seqno, 9, 0, struct.pack(">I", 0), 0, True, PREFIX, None)))
        if conn in self.clients:
            self.clients.remove(conn)
        conn.close()

    def close(self):
        self.running = False
        try:
            self.sock.close()
        except OSError:
            pass
        for c in self.clients:
            try: c.close()
            except OSError: pass
