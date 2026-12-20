"""A tiny fake RouterOS API server used by the tests.

It has its own independent implementation of the wire protocol so that the
client in router_api.py is verified against something other than itself.
It is NOT a real router: results of these tests do not prove compatibility
with a physical MikroTik device.
"""
import socketserver
import threading


def _enc_len(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    return (n | 0xE0000000).to_bytes(4, "big")


def _read_exact(rfile, n):
    data = rfile.read(n)
    if len(data) != n:
        raise EOFError
    return data


def _read_len(rfile):
    b = _read_exact(rfile, 1)[0]
    if b < 0x80:
        return b
    if b < 0xC0:
        return ((b & 0x3F) << 8) | _read_exact(rfile, 1)[0]
    if b < 0xE0:
        return ((b & 0x1F) << 16) | int.from_bytes(_read_exact(rfile, 2), "big")
    return ((b & 0x0F) << 24) | int.from_bytes(_read_exact(rfile, 3), "big")


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_id = 10
        self.users = {
            "*1": {".id": "*1", "name": "alice", "password": "alicepw", "profile": "1Mbps", "disabled": "false",
                   "uptime": "1h30m", "bytes-in": "1000", "bytes-out": "5000", "comment": "", "mac-address": ""},
            "*2": {".id": "*2", "name": "bob", "password": "bobpw", "profile": "2Mbps", "disabled": "false",
                   "uptime": "0s", "bytes-in": "0", "bytes-out": "0", "comment": "vip", "mac-address": ""},
        }
        self.active = {
            "*A1": {".id": "*A1", "user": "alice", "address": "10.5.50.10", "mac-address": "AA:BB:CC:00:00:01",
                    "server": "hotspot1", "uptime": "1h30m", "bytes-in": "1000", "bytes-out": "5000",
                    "login-by": "http-chap", "session-time-left": "none"},
        }
        self.profiles = [
            {".id": "*P1", "name": "1Mbps", "rate-limit": "1M/1M", "shared-users": "1", "session-timeout": "",
             "idle-timeout": "5m", "keepalive-timeout": "2m"},
            {".id": "*P2", "name": "2Mbps", "rate-limit": "2M/2M", "shared-users": "1", "session-timeout": "",
             "idle-timeout": "5m", "keepalive-timeout": "2m"},
        ]
        self.logs = [
            {".id": "*L1", "time": "dec/06/2026 03:00:00", "topics": "system,info", "message": "router started"},
            {".id": "*L2", "time": "dec/06/2026 03:01:00", "topics": "hotspot,info,debug", "message": "alice (10.5.50.10): logged in"},
            {".id": "*L3", "time": "dec/06/2026 03:02:00", "topics": "system,error", "message": "login failure for user admin from 10.0.0.9"},
        ]
        self.cpu = 12
        self.commands = []


class Handler(socketserver.StreamRequestHandler):
    def read_sentence(self):
        words = []
        while True:
            n = _read_len(self.rfile)
            if n == 0:
                return words
            words.append(_read_exact(self.rfile, n).decode("utf-8"))

    def send(self, *words):
        out = b"".join(_enc_len(len(w.encode())) + w.encode() for w in words) + b"\x00"
        self.wfile.write(out)
        self.wfile.flush()

    def reply_rows(self, rows):
        for row in rows:
            self.send("!re", *[f"={k}={v}" for k, v in row.items()])
        self.send("!done")

    def trap(self, message):
        self.send("!trap", f"=message={message}")
        self.send("!done")

    def handle(self):
        st = self.server.state
        authed = False
        try:
            while True:
                sentence = self.read_sentence()
                if not sentence:
                    continue
                cmd = sentence[0]
                attrs, queries = {}, {}
                for w in sentence[1:]:
                    if w.startswith("="):
                        k, _, v = w[1:].partition("=")
                        attrs[k] = v
                    elif w.startswith("?"):
                        k, _, v = w[1:].partition("=")
                        queries[k] = v
                with st.lock:
                    st.commands.append((cmd, dict(attrs), dict(queries)))
                if cmd == "/login":
                    if attrs.get("name") == "api" and attrs.get("password") == "secret":
                        authed = True
                        self.send("!done")
                    else:
                        self.trap("invalid user name or password (6)")
                    continue
                if not authed:
                    self.send("!fatal", "not logged in")
                    return
                with st.lock:
                    self.dispatch(st, cmd, attrs, queries)
        except (EOFError, ConnectionError):
            return

    def dispatch(self, st, cmd, attrs, queries):
        def filt(rows):
            return [r for r in rows if all(r.get(k) == v for k, v in queries.items())]

        if cmd == "/system/resource/print":
            return self.reply_rows([{"uptime": "2d3h", "version": "6.47.9 (long-term)", "free-memory": "50000000",
                                     "total-memory": "134217728", "cpu-load": str(st.cpu), "cpu-count": "4",
                                     "board-name": "hEX", "architecture-name": "mipsbe",
                                     "total-hdd-space": "16000000", "free-hdd-space": "8000000"}])
        if cmd == "/system/identity/print":
            return self.reply_rows([{"name": "FakeRouter"}])
        if cmd == "/ip/hotspot/user/print":
            return self.reply_rows(filt(list(st.users.values())))
        if cmd == "/ip/hotspot/user/add":
            if any(u["name"] == attrs.get("name") for u in st.users.values()):
                return self.trap("failure: already have such user")
            rid = f"*{st.next_id:X}"
            st.next_id += 1
            st.users[rid] = {".id": rid, "name": attrs["name"], "password": attrs.get("password", ""),
                             "profile": attrs.get("profile", "default"), "disabled": "false", "uptime": "0s",
                             "bytes-in": "0", "bytes-out": "0", "comment": attrs.get("comment", ""),
                             "mac-address": attrs.get("mac-address", "")}
            self.send("!done", f"=ret={rid}")
            return None
        if cmd == "/ip/hotspot/user/set":
            user = st.users.get(attrs.get(".id"))
            if not user:
                return self.trap("no such item")
            for k, v in attrs.items():
                if k == ".id":
                    continue
                user[k] = ("true" if v == "yes" else "false") if k == "disabled" else v
            return self.reply_rows([])
        if cmd == "/ip/hotspot/user/remove":
            if st.users.pop(attrs.get(".id"), None) is None:
                return self.trap("no such item")
            return self.reply_rows([])
        if cmd == "/ip/hotspot/active/print":
            return self.reply_rows(filt(list(st.active.values())))
        if cmd == "/ip/hotspot/active/remove":
            if st.active.pop(attrs.get(".id"), None) is None:
                return self.trap("no such item")
            return self.reply_rows([])
        if cmd == "/ip/hotspot/user/profile/print":
            return self.reply_rows(st.profiles)
        if cmd == "/log/print":
            return self.reply_rows(st.logs)
        return self.trap(f"no such command: {cmd}")


class FakeRouter:
    def __init__(self):
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.state = State()
        self.state = self.server.state
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
