"""Tests of r6900_exporter.py and homemap_sync.py. Fake data only. Run: python -m unittest (in collector/)."""

import http.client
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

import homemap_sync as hs
import r6900_exporter as rx

SNAP = """homemap-r6900 1
version 2026.5 K26ARM USB AIO-64K
mib 0 0x0000001d2e0d6e99 0x00000001aec6a70f
mib 3 0x000000019a536454 0x0000001c6cebaf53
mib x 0xzz 0x00
wl eth1 6u Home
wl eth2 36/80 Home
sta eth1 02:00:00:00:00:0A -66 22378 138322 159150 1000 26000
sta eth2 not-a-mac -50 1 2 3 4 5
lease 86400 02:00:00:00:00:0a 192.0.2.5 phone"a\\b
lease 61719 02:00:00:00:00:0b 192.0.2.6 *
arp 192.0.2.5 0x2 02:00:00:00:00:0a
self 02:00:00:00:00:F0
self 02:00:00:00:00:F1
fdb 3 1 02:00:00:00:00:0c
fdb 9 1 02:00:00:00:00:0d
fdb 1 1 bad""".splitlines()


class R6900(unittest.TestCase):
    def test_parse(self):
        s = rx.parse(SNAP)
        self.assertEqual(s["chip"]["port0"], (0x1D2E0D6E99, 0x1AEC6A70F))
        self.assertEqual(s["chip"]["port3"], (0x19A536454, 0x1C6CEBAF53))
        self.assertEqual(len(s["chip"]), 2)  # the malformed mib line is skipped
        self.assertEqual(s["radios"], {"eth1": "2g", "eth2": "5g"})
        self.assertEqual(s["stations"], [{"ifname": "eth1", "mac": "02:00:00:00:00:0a", "signal": -66, "tx": 138322, "rx": 159150}])
        self.assertEqual([lease["hostname"] for lease in s["leases"]], ['phone"a\\b', "*"])
        # Port 9 passes the parser (the router script only prints 0-4); a bad MAC does not.
        self.assertEqual([e["mac"] for e in s["fdb"]], ["02:00:00:00:00:0c", "02:00:00:00:00:0d"])
        self.assertEqual(s["self"], {"02:00:00:00:00:f0", "02:00:00:00:00:f1"})

    def test_render_fresh(self):
        text = rx.render(rx.parse(SNAP), 5, 40)
        self.assertIn("homemap_r6900_up 1", text)
        self.assertIn('homemap_chip_receive_bytes_total{device="port0"} 125326683801', text)
        self.assertIn('homemap_station_transmit_bytes_total{ifname="eth1",band="2g",mac="02:00:00:00:00:0a"} 138322', text)
        self.assertIn('hostname="phone\\"a\\\\b"', text)
        self.assertIn('homemap_fdb_info{port="port3",vlan="1",mac="02:00:00:00:00:0c",wireless="0"} 1', text)
        self.assertIn('homemap_bridge_mac_info{mac="02:00:00:00:00:f0"} 1', text)

    def test_stale_or_missing_serves_no_values(self):
        for snap, age in ((rx.parse(SNAP), 41), (None, 0)):
            text = rx.render(snap, age, 40)
            self.assertIn("homemap_r6900_up 0", text)
            self.assertNotIn("bytes_total", text)
            self.assertNotIn("fdb_info", text)


CFG = {
    "slots": {"rbr20": 2, "r6900": 2},
    "grace_sec": 60,
    "names": {"02:00:00:00:00:0b": "Laptop"},
    "readable": {"rbr20": 'up{ap="rbr20"}', "r6900": "homemap_r6900_up"},
}


def fake(up_rbr20=1, up_r6900=1, stations=(("rbr20", "02:00:00:00:00:0a"), ("rbr20", "02:00:00:00:00:0b"))):
    def query(q):
        if q == 'up{ap="rbr20"}':
            return [({}, up_rbr20)]
        if q == "homemap_r6900_up":
            return [({}, up_r6900)]
        if q in ("homemap_station_signal_dbm", "homemap_station_transmit_bytes_total"):
            return [({"ap": ap, "mac": mac, "band": "5g"}, -50) for ap, mac in stations]
        if q == "homemap_station_inactive_milliseconds":
            return [({"ap": ap, "mac": mac}, 100) for ap, mac in stations]
        if q.startswith("sum by (ap, mac) (rate(homemap_station_transmit"):
            return [({"ap": ap, "mac": mac}, 1000.0) for ap, mac in stations]
        if q.startswith("sum by (ap, mac) (rate(homemap_station_receive"):
            return [({"ap": ap, "mac": mac}, 10.0) for ap, mac in stations]
        if q == "homemap_dhcp_lease_info":
            return [({"mac": "02:00:00:00:00:0a", "hostname": "phone"}, 1), ({"mac": "02:00:00:00:00:0b", "hostname": "x"}, 1)]
        raise AssertionError(q)

    return query


class Sync(unittest.TestCase):
    def test_names_flows_and_band(self):
        state, devs, rates = hs.step({}, fake(), CFG, 0)
        self.assertEqual({d["label"] for d in devs}, {"phone", "Laptop"})  # manual name wins over DHCP
        text = hs.render(devs, rates, 0, CFG)
        self.assertIn('home_map_flow_bps{link="rbr20-dev-02000000000a",dir="A"} 1000', text)
        self.assertIn('home_map_flow_bps{link="rbr20-dev-02000000000a",dir="Z"} 10', text)
        self.assertIn('band="5 GHz"', text)
        self.assertIn("home_map_heartbeat_timestamp_seconds 0.000", text)

    def test_overflow_sums_into_others(self):
        many = tuple(("rbr20", f"02:00:00:00:00:0{i}") for i in range(1, 5))
        _, devs, rates = hs.step({}, fake(stations=many), CFG, 0)
        text = hs.render(devs, rates, 0, CFG)
        # 2 places, 4 devices: one shown, three summed in the last place.
        self.assertIn('home_map_flow_bps{link="rbr20-more-rbr20",dir="A"} 3000', text)

    def test_unreadable_ap_keeps_devices_without_traffic(self):
        state, _, _ = hs.step({}, fake(), CFG, 0)
        state, devs, rates = hs.step(state, fake(up_rbr20=0), CFG, 9999)
        self.assertEqual({d["status"] for d in devs}, {"unknown"})
        self.assertNotIn("home_map_flow_bps{", hs.render(devs, rates, 9999, CFG))

    def test_prometheus_error_propagates(self):
        def broken(q):
            raise OSError("down")

        with self.assertRaises(OSError):
            hs.step({}, broken, CFG, 0)


class _FakeWorker:
    def __init__(self, alive=True):
        self.alive = alive

    def is_alive(self):
        return self.alive


def _start_server(handler_cls):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _get(server, path):
    host, port = server.server_address
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.read().decode("utf-8")
    finally:
        conn.close()


class Healthz(unittest.TestCase):
    def test_r6900_healthz_healthy_stale_dead_and_no_ssh(self):
        now = [100.0]
        state = rx.State(clock=lambda: now[0])
        worker = _FakeWorker(alive=True)
        server = _start_server(rx.make_handler(state, max_age=40.0, health_max_age=30.0, worker=worker, clock=lambda: now[0]))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        with mock.patch.object(rx.subprocess, "Popen", side_effect=AssertionError("ssh must not be called")) as popen:
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 200)
            self.assertEqual(body, "ok\n")

            # Stale heartbeat -> 503
            now[0] = 131.0
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 503)
            self.assertIn("stale", body)

            # Touching heartbeat restores 200
            state.touch(now[0])
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 200)

            # Dead worker -> 503 even with fresh heartbeat
            worker.alive = False
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 503)
            self.assertIn("dead", body)

            # /metrics and 404 still work without triggering SSH
            status, body = _get(server, "/metrics")
            self.assertEqual(status, 200)
            self.assertIn("homemap_r6900_up 0", body)

            status, _ = _get(server, "/unknown")
            self.assertEqual(status, 404)
            popen.assert_not_called()

    def test_homemap_sync_healthz_healthy_stale_dead_and_no_external_calls(self):
        now = [200.0]
        lock = threading.Lock()
        current = {"text": "home_map_heartbeat_timestamp_seconds 1.000\n", "heartbeat": now[0]}
        worker = _FakeWorker(alive=True)
        server = _start_server(hs.make_handler(lock, current, health_max_age=30.0, worker=worker, clock=lambda: now[0]))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        with (
            mock.patch.object(hs, "prom_query", side_effect=AssertionError("prom_query must not be called")) as pq,
            mock.patch.object(hs, "read_rb", side_effect=AssertionError("read_rb must not be called")) as rb,
            mock.patch.object(hs.routeros, "Api", side_effect=AssertionError("routeros must not be called")) as ros,
            mock.patch.object(hs.unifi, "Controller", side_effect=AssertionError("unifi must not be called")) as uni,
        ):
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 200)
            self.assertEqual(body, "ok\n")

            # Stale heartbeat -> 503
            now[0] = 231.0
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 503)
            self.assertIn("stale", body)

            # Updating heartbeat restores 200
            with lock:
                current["heartbeat"] = now[0]
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 200)

            # Dead worker -> 503 even with fresh heartbeat
            worker.alive = False
            status, body = _get(server, "/healthz")
            self.assertEqual(status, 503)
            self.assertIn("dead", body)

            # /metrics and 404 still work without triggering external calls
            status, body = _get(server, "/metrics")
            self.assertEqual(status, 200)
            self.assertIn("home_map_heartbeat_timestamp_seconds 1.000", body)

            status, _ = _get(server, "/unknown")
            self.assertEqual(status, 404)
            pq.assert_not_called()
            rb.assert_not_called()
            ros.assert_not_called()
            uni.assert_not_called()


if __name__ == "__main__":
    unittest.main()
