"""Tests of routeros.py against a fake socket. Run: python -m unittest (in collector/)."""

import unittest
from unittest import mock

import routeros as ros


def sentence(*words):
    return b"".join(ros.enc_len(len(w.encode())) + w.encode() for w in words) + b"\x00"


class FakeSock:
    def __init__(self, replies):
        self.replies = list(replies)
        self.buf = b""
        self.sent = []

    def sendall(self, data):
        self.sent.append(data)
        self.buf += self.replies.pop(0)

    def recv(self, n):
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def close(self):
        pass


class RouterOsTest(unittest.TestCase):
    def test_lengths_round_trip(self):
        for n in (0, 1, 0x7F, 0x80, 0x3FFF, 0x4000, 0x1FFFFF, 0x200000, 0xFFFFFFF, 0x10000000):
            data = ros.enc_len(n)
            pos = [0]

            def read(k):
                pos[0] += k
                return data[pos[0] - k:pos[0]]

            self.assertEqual(ros.dec_len(read), n)
            self.assertEqual(pos[0], len(data))

    def test_view(self):
        replies = [
            sentence("!done"),  # login
            sentence("!re", "=mac-address=02:00:00:00:00:0A", "=on-interface=ether6", "=local=false")
            + sentence("!re", "=mac-address=02:00:00:00:00:0B", "=on-interface=Bridge-Lan", "=local=true")
            + sentence("!re", "=mac-address=02:00:00:00:00:0C", "=on-interface=ether2", "=local=false")
            + sentence("!done"),
            sentence("!re", "=name=ether1-Wan", "=mac-address=02:00:00:00:00:01")
            + sentence("!re", "=name=ether2", "=mac-address=02:00:00:00:00:02")
            + sentence("!done"),
            sentence("!re", "=mac-address=02:00:00:00:00:0A", "=host-name=pc")
            + sentence("!re", "=mac-address=02:00:00:00:00:0C")
            + sentence("!done"),
            sentence("!re", "=interface=ether2,Bridge-Lan", "=mac-address=02:00:00:00:00:0C", "=identity=pve.example.org",
                     "=interface-name=eno1")
            + sentence("!done"),
        ]
        sock = FakeSock(replies)
        with mock.patch.object(ros.socket, "create_connection", return_value=sock):
            api = ros.Api("router", "u", "p")
            view, names = ros.rb_view(api, "ether1-Wan")
        self.assertEqual(view["ports"], {"ether6": {"02:00:00:00:00:0a"}, "ether2": {"02:00:00:00:00:0c"}})
        self.assertEqual(view["self"], {"02:00:00:00:00:01", "02:00:00:00:00:02"})
        self.assertEqual(view["uplink"], "ether1-Wan")
        self.assertEqual(names, {"02:00:00:00:00:0a": "pc"})
        self.assertEqual(view["lldp"], {"ether2": [{"chassis": "02:00:00:00:00:0c", "name": "pve.example.org", "port": "eno1"}]})
        # Only print commands after the login.
        self.assertIn(b"/interface/bridge/host/print", sock.sent[1])
        self.assertTrue(all(b"/print" in s for s in sock.sent[1:]))

    def test_trap_raises(self):
        sock = FakeSock([sentence("!trap", "=message=invalid user name or password")])
        with mock.patch.object(ros.socket, "create_connection", return_value=sock):
            with self.assertRaises(RuntimeError):
                ros.Api("router", "u", "bad")


if __name__ == "__main__":
    unittest.main()
