"""Minimal RouterOS API client (binary API protocol, ports 8728 / 8729).

Implemented directly on top of the standard library so no extra package is
required. Every attribute/query value is sent as its own length-prefixed word,
so user input can never inject additional words or commands.
"""
import binascii
import hashlib
import socket
import ssl


class RouterOSError(Exception):
    """Base class for RouterOS API errors."""


class RouterConnectionError(RouterOSError):
    """Network/TLS level problem (unreachable, timeout, dropped connection)."""


class RouterAuthError(RouterOSError):
    """The router rejected the credentials."""


class RouterCommandError(RouterOSError):
    """The router answered a command with !trap."""


def encode_length(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    if n < 0x10000000:
        return (n | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + n.to_bytes(4, "big")


def _parse_attrs(words):
    attrs = {}
    for word in words:
        if word.startswith("="):
            key, _, value = word[1:].partition("=")
            attrs[key] = value
    return attrs


class RouterOSApi:
    def __init__(self, host, port=8728, timeout=8.0, use_ssl=False, ssl_verify=True, ca_file=None):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)
        self.use_ssl = bool(use_ssl)
        self.ssl_verify = bool(ssl_verify)
        self.ca_file = ca_file or None
        self.sock = None
        self.last_done = {}

    # ------------------------------------------------------------ connection
    def _ssl_context(self):
        if self.ssl_verify:
            ctx = ssl.create_default_context(cafile=self.ca_file)
            if self.ca_file:
                # Pinned CA: router certificates are normally issued for an IP/name
                # that does not match, so only the chain is verified.
                ctx.check_hostname = False
            return ctx
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.set_ciphers("DEFAULT:ADH:@SECLEVEL=0")  # RouterOS 6 anonymous DH
        except ssl.SSLError:
            pass
        return ctx

    def connect(self):
        try:
            raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
            raw.settimeout(self.timeout)
            if self.use_ssl:
                ctx = self._ssl_context()
                raw = ctx.wrap_socket(raw, server_hostname=self.host if ctx.check_hostname else None)
            self.sock = raw
        except ssl.SSLError as exc:
            self.close()
            raise RouterConnectionError(f"TLS error: {exc}") from exc
        except OSError as exc:
            self.close()
            raise RouterConnectionError(f"Cannot connect to {self.host}:{self.port}: {exc}") from exc

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    # -------------------------------------------------------------- low level
    def _recv_exact(self, n):
        chunks = []
        remaining = n
        while remaining:
            try:
                chunk = self.sock.recv(remaining)
            except (socket.timeout, TimeoutError) as exc:
                raise RouterConnectionError("Router response timed out") from exc
            except OSError as exc:
                raise RouterConnectionError(f"Socket error: {exc}") from exc
            if not chunk:
                raise RouterConnectionError("Connection closed by router")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _read_length(self):
        first = self._recv_exact(1)[0]
        if first & 0x80 == 0:
            return first
        if first & 0xC0 == 0x80:
            return ((first & 0x3F) << 8) | self._recv_exact(1)[0]
        if first & 0xE0 == 0xC0:
            rest = self._recv_exact(2)
            return ((first & 0x1F) << 16) | int.from_bytes(rest, "big")
        if first & 0xF0 == 0xE0:
            rest = self._recv_exact(3)
            return ((first & 0x0F) << 24) | int.from_bytes(rest, "big")
        if first == 0xF0:
            return int.from_bytes(self._recv_exact(4), "big")
        raise RouterConnectionError("Invalid length prefix from router")

    def _write_sentence(self, words):
        if self.sock is None:
            raise RouterConnectionError("Not connected")
        buf = bytearray()
        for word in words:
            data = word.encode("utf-8")
            buf += encode_length(len(data)) + data
        buf += b"\x00"
        try:
            self.sock.sendall(bytes(buf))
        except OSError as exc:
            raise RouterConnectionError(f"Socket error: {exc}") from exc

    def _read_sentence(self):
        words = []
        while True:
            length = self._read_length()
            if length == 0:
                return words
            words.append(self._recv_exact(length).decode("utf-8", errors="replace"))

    # ------------------------------------------------------------- public API
    def talk(self, command, attrs=None, queries=None):
        """Run a command and return the list of !re replies as dicts."""
        words = [command]
        for key, value in (attrs or {}).items():
            words.append(f"={key}={value}")
        for key, value in (queries or {}).items():
            words.append(f"?{key}={value}")
        self._write_sentence(words)
        rows, trap = [], None
        while True:
            sentence = self._read_sentence()
            if not sentence:
                continue
            kind, attributes = sentence[0], _parse_attrs(sentence[1:])
            if kind == "!re":
                rows.append(attributes)
            elif kind == "!done":
                self.last_done = attributes
                break
            elif kind == "!trap":
                trap = attributes.get("message", "command failed")
            elif kind == "!fatal":
                self.close()
                raise RouterConnectionError(f"Router closed the session: {' '.join(sentence[1:])}")
        if trap is not None:
            raise RouterCommandError(trap)
        return rows

    def login(self, username, password):
        try:
            self.talk("/login", {"name": username, "password": password})
        except RouterCommandError as exc:
            raise RouterAuthError(str(exc)) from exc
        challenge = self.last_done.get("ret")
        if challenge:  # pre-6.43 challenge/response login
            digest = hashlib.md5(b"\x00" + password.encode() + binascii.unhexlify(challenge)).hexdigest()
            try:
                self.talk("/login", {"name": username, "response": "00" + digest})
            except RouterCommandError as exc:
                raise RouterAuthError(str(exc)) from exc
