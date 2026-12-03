"""Tests of unifi.py. Fake MACs only. Run: python -m unittest (in collector/)."""

import io
import json
import unittest
import urllib.error

import unifi

FLEX = {
    "name": "USW Flex Mini",
    "lldp_table": [
        {"chassis_id": "02:00:00:00:00:0A", "port_id": "", "local_port_idx": 2, "is_wired": True},
        {"chassis_id": "02:00:00:00:00:0B", "port_id": "lan", "chassis_name": "RBS20", "local_port_idx": "3"},
        {"chassis_id": "", "local_port_idx": "4"},
    ],
    "last_uplink": {"port_idx": "2", "uplink_mac": "02:00:00:00:00:0a", "type": "wire"},
}


class FakeOpener:
    def __init__(self, replies):
        self.replies, self.urls = list(replies), []

    def open(self, req, timeout=None):
        self.urls.append(req if isinstance(req, str) else req.full_url)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return io.BytesIO(json.dumps(r).encode())


class UnifiTest(unittest.TestCase):
    def test_switch_lldp(self):
        got = unifi.switch_lldp([{"name": "other"}, FLEX], "USW Flex Mini")
        self.assertEqual(got, {"uplink": "2", "lldp": {
            "2": [{"chassis": "02:00:00:00:00:0a", "name": "", "port": ""}],
            "3": [{"chassis": "02:00:00:00:00:0b", "name": "RBS20", "port": "lan"}]}})
        self.assertIsNone(unifi.switch_lldp([FLEX], "missing"))
        self.assertEqual(unifi.switch_lldp([{"name": "x", "uplink": {"port_idx": 5}}], "x"), {"lldp": {}, "uplink": "5"})

    def test_logs_in_again_when_the_session_expired(self):
        c = unifi.Controller("https://ctl:8443/", "u", "p")
        expired = urllib.error.HTTPError("https://ctl:8443/api/s/default/stat/device", 401, "", {}, None)
        c.opener = FakeOpener([{}, expired, {}, {"data": [FLEX]}])
        self.assertEqual(c.devices(), [FLEX])
        self.assertEqual([u.rsplit("/", 2)[-2:] for u in c.opener.urls],
                         [["api", "login"], ["stat", "device"], ["api", "login"], ["stat", "device"]])


if __name__ == "__main__":
    unittest.main()
