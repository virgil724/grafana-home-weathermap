"""Tests of graph.py and the graph output of homemap_sync.py. Fake data only."""

import copy
import unittest

import graph
import homemap_sync as hs
import test_topology as tt
import topology as tp

INFRA = {
    "r6900": {"kind": "switch", "root": True, "wan": "port0", "label": "R6900", "counters": "chip",
              "ports": {"port0": "W", "port1": "L1", "port2": "L2", "port3": "L3", "port4": "L4"}},
    "rbr20": {"kind": "switch", "label": "RBR20", "counters": "chip"},
    "flex": {"kind": "switch", "label": "Flex Mini", "counters": "unpoller"},
    "rbs20": {"kind": "switch", "label": "RBS20", "counters": "chip"},
    "rb5009": {"kind": "switch", "label": "RB5009", "uplink": "ether1-Wan", "counters": "mktxp"},
    "pve2": {"kind": "host", "macs": [tt.PVE2], "label": "pve2", "pve": "pve2"},
    "pve": {"kind": "host", "macs": [tt.PVE], "label": "pve", "pve": "pve"},
    "pc": {"kind": "device", "macs": [tt.PC], "label": "PC"},
    "we410443": {"kind": "hub", "macs": [tt.WE], "label": "WE410443"},
    "ont": {"kind": "ont", "label": "ONT"},
}
CFG = {"infra": INFRA, "grace_sec": 600, "names": {}, "flex": {"key": "flex", "name": "Flex"},
       "attach_slots": {"wifi": 4, "port": 3, "node": 4, "vm": 2}}  # fmt: skip
WIFI = {("rbs20", tt.W_RBS): {"band": "5g", "signal": -60, "idle": 10}, ("r6900", tt.W_R69): {"band": "2g", "signal": -70}}
GUESTS = {"pve2": [{"id": "qemu/211", "name": "k3s"}, {"id": "lxc/104", "name": "Store"}, {"id": "qemu/103", "name": "immich"}]}


def run(state=None, views=None, now=1000.0, names=None):
    return graph.step(state or {}, views or tt.views(), WIFI, names or {tt.D1: "printer"}, GUESTS, CFG, now)


class GraphTest(unittest.TestCase):
    def test_items(self):
        _, items, layout, links = run()
        self.assertEqual(items["r6900"]["parent"], "ont")
        self.assertEqual(items["rbr20"]["parent"], "r6900")
        self.assertEqual((items["rbr20"]["port_parent"], items["rbr20"]["port_self"]), ("L3", "wan"))
        d1 = items[f"dev:{tt.D1.replace(':', '')}"]
        self.assertEqual((d1["parent"], d1["label"], d1["port_parent"]), ("r6900", "printer", "L1"))
        self.assertEqual(items[f"dev:{tt.W_RBS.replace(':', '')}"]["parent"], "rbs20")
        self.assertEqual(items[f"dev:{tt.W_RBS.replace(':', '')}"]["band"], "5 GHz")
        self.assertEqual(items[f"dev:{tt.W_WE.replace(':', '')}"]["parent"], "we410443")
        # Guests behind a Proxmox host come from pve-exporter, not the MAC table.
        self.assertNotIn(f"dev:{tt.VM1.replace(':', '')}", items)
        self.assertEqual(items["vm:pve2:lxc/104"]["parent"], "pve2")
        self.assertEqual(items["more:vm:pve2"]["label"], "另外 2 台")
        self.assertEqual(set(layout), set(items))

    def test_link_counters(self):
        _, items, _, links = run()
        self.assertEqual(links["r6900"], [("chip", {"ap": "r6900", "device": "port0"}, True)])
        self.assertEqual(links["rbr20"], [("chip", {"ap": "r6900", "device": "port3"}, False)])
        # Flex -> RB5009: the RB5009's own counter beats UnPoller's.
        self.assertEqual(links["rb5009"], [("mktxp", {"name": "ether1-Wan"}, True)])
        self.assertEqual(links["pve2"], [("unpoller", {"port_num": "5"}, False)])
        self.assertEqual(links[f"dev:{tt.W_RBS.replace(':', '')}"], [("station", {"ap": "rbs20", "mac": tt.W_RBS}, False)])
        self.assertEqual(links["more:vm:pve2"], [("pve", {"pve": "pve2", "id": "qemu/103"}, False),
                                                 ("pve", {"pve": "pve2", "id": "qemu/211"}, False)])
        self.assertEqual(links[f"dev:{tt.W_WE.replace(':', '')}"], [])  # behind an AP we cannot read

    def test_flows_directions(self):
        links = {"r6900": [("chip", {"ap": "r6900", "device": "port0"}, True)],
                 "rbr20": [("chip", {"ap": "r6900", "device": "port3"}, False)]}
        rates = {("chip", "a"): {("r6900", "port0"): 100.0, ("r6900", "port3"): 30.0},
                 ("chip", "z"): {("r6900", "port0"): 900.0, ("r6900", "port3"): 70.0}}
        self.assertEqual(graph.flows(links, rates), {
            ("r6900", "A"): 900.0, ("r6900", "Z"): 100.0,  # ONT -> router: what the router received on W
            ("rbr20", "A"): 30.0, ("rbr20", "Z"): 70.0})

    def test_isp_side_is_not_drawn(self):
        v = tt.views()
        v["rbr20"]["ports"]["wan"].add(tt.BRAS)  # PPPoE frames for the RB5009 pass through
        _, items, _, _ = run(views=v)
        self.assertNotIn(f"dev:{tt.BRAS.replace(':', '')}", items)

    def test_two_devices_on_a_port_get_a_hub(self):
        v = tt.views()
        v["r6900"]["ports"]["port1"].add(tp_mac := "02:00:00:00:00:77")
        _, items, _, links = run(views=v)
        self.assertEqual(items["hub:r6900:port1"]["parent"], "r6900")
        self.assertEqual(items[f"dev:{tp_mac.replace(':', '')}"]["parent"], "hub:r6900:port1")
        self.assertEqual(links["hub:r6900:port1"], [("chip", {"ap": "r6900", "device": "port1"}, False)])

    def test_moved_device_and_grace(self):
        st, items, _, _ = run()
        v = tt.views()
        v["r6900"]["ports"]["port1"].discard(tt.D1)
        v["r6900"]["ports"]["port4"] = {tt.D1}
        st, items, _, _ = run(st, v, 1015.0)
        self.assertEqual(items[f"dev:{tt.D1.replace(':', '')}"]["port_parent"], "L4")
        v["r6900"]["ports"]["port4"] = set()
        st, items, _, _ = run(st, v, 1030.0)
        self.assertEqual(items[f"dev:{tt.D1.replace(':', '')}"]["status"], "offline")
        st, items, _, _ = run(st, v, 1030.0 + 600)
        self.assertNotIn(f"dev:{tt.D1.replace(':', '')}", items)

    def test_unreadable_switch_keeps_its_branch(self):
        st, items, _, _ = run()
        v = tt.views()
        v["rb5009"] = None
        st, items2, _, _ = run(st, v, 1015.0)
        self.assertEqual(items2["pc"]["parent"], "rb5009")
        self.assertEqual(items2["rb5009"]["status"], "unknown")
        self.assertEqual(items2[f"dev:{tt.W_WE.replace(':', '')}"]["status"], "unknown")

    def test_render(self):
        _, items, layout, links = run()
        flows = {("rbr20", "A"): 1234.4}
        text = hs.render_graph(items, layout, links, flows)
        self.assertIn('home_map_flow_bps{link="g:rbr20",dir="A"} 1234', text)
        line = next(x for x in text.splitlines() if 'key="rbr20"' in x)
        self.assertIn('parent="r6900@', line)
        self.assertIn('link="g:rbr20"', line)
        x, y = layout["rbr20"][:2]
        self.assertIn(f'id="rbr20@{x},{y}"', line)
        self.assertIn('attached="R6900"', line)
        self.assertIn('via=""', line)  # in the chain: straight


class ReadTest(unittest.TestCase):
    def test_read(self):
        rows = {
            'up{ap="r6900"}': [({}, 1)], 'up{ap="rbs20"}': [({}, 0)],
            "homemap_fdb_info": [
                ({"ap": "r6900", "port": "port1", "mac": tt.D1, "wireless": "0"}, 1),
                ({"ap": "r6900", "port": "port3", "mac": "01:00:5e:00:00:01", "wireless": "0"}, 1),
                ({"ap": "rbs20", "port": "lan1", "mac": tt.R69, "wireless": "0"}, 1)],
            "homemap_bridge_mac_info": [({"ap": "r6900", "mac": tt.R69}, 1)],
            "homemap_lldp_neighbor_info": [
                ({"ap": "r6900", "port": "port3", "chassis": tt.RBR.upper(), "name": "RBR20", "remote_port": "wan"}, 1),
                ({"ap": "rbs20", "port": "lan1", "chassis": tt.FLX, "name": "", "remote_port": ""}, 1)],  # unreadable
            "homemap_station_signal_dbm": [({"ap": "r6900", "mac": tt.W_R69, "band": "2g"}, -70),
                                           ({"ap": "r6900", "mac": tt.mac(40), "band": "5g"}, -60),
                                           ({"ap": "rbs20b", "mac": tt.mac(41), "band": "5g"}, -50)],
            "homemap_station_inactive_milliseconds": [],
            'unpoller_device_info{name="Flex"}': [({"mac": tt.FLX}, 1)],
            'up{job="unpoller"} == 1': [({}, 1)],
            'unpoller_client_uptime_seconds{sw_name="Flex"}': [({"sw_port": "3", "mac": tt.RBS}, 5)],
            'unpoller_device_port_port_speed_bps{name="Flex"}': [({"port_num": "2"}, 1e9), ({"port_num": "3"}, 1e9)],
            "homemap_dhcp_lease_info": [({"mac": tt.D1, "hostname": "printer"}, 1)],
            "pve_up": [({"pve": "pve2", "id": "qemu/211"}, 1), ({"pve": "pve2", "id": "qemu/9"}, 0)],
            'pve_guest_info{template="0"}': [({"pve": "pve2", "id": "qemu/211", "name": "k3s"}, 1),
                                             ({"pve": "pve2", "id": "qemu/9", "name": "off"}, 1)],
        }
        rows['up{ap="rbs20b"}'] = [({}, 1)]
        cfg = {**CFG, "readable": {"r6900": 'up{ap="r6900"}', "rbs20": 'up{ap="rbs20"}', "rbs20b": 'up{ap="rbs20b"}'}}
        views, wifi, names, guests = graph.read(lambda q: rows[q], cfg)
        self.assertIsNone(views["rbs20"])
        # Every station of the router's radios is on its "wl" port, not only the first.
        self.assertEqual(views["r6900"]["ports"], {"port1": {tt.D1}, "wl": {tt.W_R69, tt.mac(40)}})  # multicast dropped
        self.assertEqual(views["r6900"]["wireless"], {"wl"})
        # An AP (not the root) whose bridge table misses a station: still Wi-Fi.
        self.assertEqual((views["rbs20b"]["ports"], views["rbs20b"]["wireless"]), ({"wl": {tt.mac(41)}}, {"wl"}))
        self.assertEqual(views["r6900"]["self"], {tt.R69})
        self.assertEqual(views["flex"], {"self": {tt.FLX}, "ports": {"3": {tt.RBS}}, "wireless": set(), "uplink": "2"})
        self.assertEqual(names, {tt.D1: "printer"})
        self.assertEqual(guests, {"pve2": [{"id": "qemu/211", "name": "k3s"}]})
        self.assertEqual(wifi[("r6900", tt.W_R69)]["signal"], -70)
        self.assertEqual(views["r6900"]["lldp"], {"port3": [{"chassis": tt.RBR, "name": "RBR20", "port": "wan"}]})
        # The controller's uplink and LLDP table win over the guess from the free port.
        fl = {"lldp": {"2": [{"chassis": tt.RBR, "name": "", "port": ""}]}, "uplink": "3"}
        views = graph.read(lambda q: rows[q], cfg, None, fl)[0]
        self.assertEqual((views["flex"]["uplink"], views["flex"]["lldp"]), ("3", fl["lldp"]))


if __name__ == "__main__":
    unittest.main()
