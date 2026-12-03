"""Minimal RouterOS API client (plain API port 8728), read-only use. Standard library only.

Only `print` commands are sent. Protocol: sentences of length-prefixed words, ended by an empty word.
"""

import socket


def enc_len(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    if n < 0x10000000:
        return (n | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + n.to_bytes(4, "big")


def dec_len(read):
    b = read(1)[0]
    if b < 0x80:
        return b
    if b < 0xC0:
        return ((b & 0x3F) << 8) | read(1)[0]
    if b < 0xE0:
        return ((b & 0x1F) << 16) | int.from_bytes(read(2), "big")
    if b < 0xF0:
        return ((b & 0x0F) << 24) | int.from_bytes(read(3), "big")
    return int.from_bytes(read(4), "big")


class Api:
    def __init__(self, host, user, password, port=8728, timeout=10):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        try:
            self.talk(["/login", f"=name={user}", f"=password={password}"])
        except Exception:
            self.close()
            raise

    def close(self):
        self.sock.close()

    def _read(self, n):
        out = b""
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("RouterOS closed the connection")
            out += chunk
        return out

    def _send(self, words):
        data = b"".join(enc_len(len(w.encode())) + w.encode() for w in words) + b"\x00"
        self.sock.sendall(data)

    def _sentence(self):
        words = []
        while True:
            n = dec_len(self._read)
            if n == 0:
                return words
            words.append(self._read(n).decode("utf-8", "replace"))

    def talk(self, words):
        """Send one command; a list of {attribute: value} replies. Raises on !trap or !fatal."""
        self._send(words)
        rows = []
        while True:
            s = self._sentence()
            if not s:
                continue
            kind, attrs = s[0], {}
            for w in s[1:]:
                if w.startswith("="):
                    k, _, v = w[1:].partition("=")
                    attrs[k] = v
            if kind == "!re":
                rows.append(attrs)
            elif kind == "!done":
                return rows
            elif kind in ("!trap", "!fatal"):
                raise RuntimeError(f"RouterOS {kind}: {attrs.get('message', '')}")

    def print(self, path, props):
        return self.talk([f"{path}/print", f"=.proplist={','.join(props)}"])


def rb_view(api, uplink):
    """The RB5009's view for topology.py, plus its DHCP names {mac: hostname}."""
    ports = {}
    for h in api.print("/interface/bridge/host", ["mac-address", "on-interface", "local"]):
        if h.get("local") == "true":
            continue
        m, p = h.get("mac-address", "").lower(), h.get("on-interface", "")
        if m and p:
            ports.setdefault(p, set()).add(m)
    self_macs = set()
    for i in api.print("/interface", ["name", "mac-address"]):  # every interface's MAC is its own
        if i.get("mac-address") and i["mac-address"] != "00:00:00:00:00:00":
            self_macs.add(i["mac-address"].lower())
    names = {}
    for lease in api.print("/ip/dhcp-server/lease", ["mac-address", "host-name"]):
        m, h = lease.get("mac-address", "").lower(), lease.get("host-name", "")
        if m and h:
            names[m] = h
    # Discovery neighbours (LLDP, MNDP, CDP). "interface" is the port, then the bridge it is in.
    lldp = {}
    for n in api.print("/ip/neighbor", ["interface", "mac-address", "identity", "interface-name"]):
        port = n.get("interface", "").split(",")[0]
        if port:
            lldp.setdefault(port, []).append({"chassis": n.get("mac-address", "").lower(), "name": n.get("identity", ""),
                                              "port": n.get("interface-name", "")})  # fmt: skip
    return {"self": self_macs, "ports": ports, "wireless": set(), "uplink": uplink, "lldp": lldp}, names
