"""Tests of topology.py. Fake MACs only. Run: python -m unittest (in collector/)."""

import copy
import unittest

import topology as tp


def mac(n):
    return f"02:00:00:00:00:{n:02x}"


# Infrastructure
R69, RBR, FLX, RBS, RB5, PVE2, PVE, PC, WE, BRAS = (mac(i) for i in range(1, 11))
# Devices: wired on the router's L1 and L2, two guests behind pve2, Wi-Fi on three APs, one behind WE.
D1, D2, VM1, VM2, W_R69, W_RBR, W_RBS, W_WE, VM3 = (mac(i) for i in range(20, 29))

INFRA = {
    "r6900": {"kind": "switch", "root": True, "wan": "port0"},
    "rbr20": {"kind": "switch"},
    "flex": {"kind": "switch"},
    "rbs20": {"kind": "switch"},
    "rb5009": {"kind": "switch", "uplink": "ether1-Wan"},
    "pve2": {"kind": "host", "macs": [PVE2]},
    "pve": {"kind": "host", "macs": [PVE]},
    "pc": {"kind": "device", "macs": [PC]},
    "we410443": {"kind": "hub", "macs": [WE]},
    "ont": {"kind": "ont"},
}

BEHIND_FLEX = {FLX, RBS, RB5, PVE2, VM1, VM2, W_RBS}


def views():
    """Today's wiring: R6900 L3 - RBR20 (in line) - Flex 2; Flex 1 RB5009, 3 RBS20, 5 pve2."""
    return {
        "r6900": {"self": {R69}, "wireless": {"wl"}, "uplink": None, "ports": {
            "port0": {BRAS}, "port1": {D1}, "port2": {D2},
            "port3": {RBR, W_RBR} | BEHIND_FLEX, "wl": {W_R69}}},
        "rbr20": {"self": {RBR}, "wireless": {"phy1-ap0"}, "uplink": None, "ports": {
            "wan": {R69, D1, D2, W_R69}, "lan": set(BEHIND_FLEX), "phy1-ap0": {W_RBR}}},
        # UnPoller lists no devices on the uplink; the reader sets it.
        "flex": {"self": {FLX}, "wireless": set(), "uplink": "2", "ports": {
            "1": {RB5}, "3": {RBS, W_RBS}, "5": {PVE2, VM1, VM2}}},
        "rbs20": {"self": {RBS}, "wireless": {"phy0-ap0"}, "uplink": None, "ports": {
            "lan1": {R69, RBR, FLX, RB5, PVE2, D1}, "lan2": set(), "phy0-ap0": {W_RBS}}},
        "rb5009": {"self": {RB5}, "wireless": set(), "uplink": None, "ports": {
            "ether2": {PVE, VM3}, "ether4": {WE, W_WE}, "ether6": {PC}}},
    }


def with_lldp(v):
    """What LLDP hears today. Flex sends its own MAC as port ID (no port); pve is known by name only;
    a desktop on the router's L1 speaks LLDP too and the router's switch passes it on to RBR20."""
    n = lambda chassis, name="", port="": {"chassis": chassis, "name": name, "port": port}  # noqa: E731
    v["rbr20"]["lldp"] = {"lan": [n(FLX, "USW_MINI")], "wan": [n(D1)]}
    v["rbs20"]["lldp"] = {"lan1": [n(FLX, "USW_MINI")]}
    v["flex"]["lldp"] = {"2": [n(RBR)], "3": [n(RBS)], "5": [n(PVE2)]}
    v["rb5009"]["lldp"] = {"ether2": [n(mac(50), "pve.example.org", "eno1")]}
    return v


def shape(tree):
    return {k: (n["parent"], n["port"], n["uplink"]) for k, n in tree.nodes.items()}


class TreeTest(unittest.TestCase):
    def test_todays_wiring(self):
        t = tp.Tree(views(), INFRA)
        self.assertEqual(shape(t), {
            "r6900": (None, None, "port0"),
            "rbr20": ("r6900", "port3", "wan"),
            "flex": ("rbr20", "lan", "2"),
            "rb5009": ("flex", "1", "ether1-Wan"),
            "rbs20": ("flex", "3", "lan1"),
            "pve2": ("flex", "5", None),
            "pve": ("rb5009", "ether2", None),
            "we410443": ("rb5009", "ether4", None),
            "pc": ("rb5009", "ether6", None),
        })

    def test_devices(self):
        t = tp.Tree(views(), INFRA)
        self.assertEqual(t.locate(D1), ("port", "r6900", "port1"))
        self.assertEqual(t.locate(W_R69), ("wifi", "r6900"))
        self.assertEqual(t.locate(W_RBR), ("wifi", "rbr20"))
        self.assertEqual(t.locate(W_RBS), ("wifi", "rbs20"))
        self.assertEqual(t.locate(VM1), ("node", "pve2"))
        self.assertEqual(t.locate(VM3), ("node", "pve"))
        self.assertEqual(t.locate(W_WE), ("node", "we410443"))
        self.assertIsNone(t.locate(BRAS))  # the WAN port is not followed
        self.assertIsNone(t.locate(mac(99)))

    def test_device_moved_up_while_a_lower_table_still_lists_it(self):
        v = views()
        # D1 moved from the router's L1 to Flex port 5... and back again: the Flex still lists it on 5.
        v["flex"]["ports"]["5"].add(D1)
        self.assertEqual(tp.Tree(v, INFRA).locate(D1), ("port", "r6900", "port1"))

    def test_switch_forwarding_in_hardware_lists_only_some(self):
        """RBR20 forwards wan<->lan in its switch chip: its software table misses most MACs."""
        v = views()
        v["rbr20"]["ports"]["lan"] = {FLX}
        v["rbr20"]["ports"]["wan"] = {R69}
        t = tp.Tree(v, INFRA)
        self.assertEqual(shape(t), shape(tp.Tree(views(), INFRA)))
        self.assertEqual(t.locate(W_RBS), ("wifi", "rbs20"))
        self.assertEqual(t.locate(VM1), ("node", "pve2"))
        self.assertEqual(t.locate(D1), ("port", "r6900", "port1"))

    def test_in_line_switch_aged_out_of_the_router_table(self):
        """RBR20 mostly talks to things below it: the router forgot its MACs."""
        v = views()
        v["r6900"]["ports"]["port3"] -= {RBR}
        self.assertEqual(shape(tp.Tree(v, INFRA)), shape(tp.Tree(views(), INFRA)))

    def test_lost_below_a_switch_that_does_not_list_it(self):
        v = views()
        v["r6900"]["ports"]["port3"].add(mac(98))  # only the router still has it
        self.assertIsNone(tp.Tree(v, INFRA).locate(mac(98)))

    def test_aps_swapped(self):
        """RBS20 in line instead, RBR20 on Flex port 3."""
        v = views()
        v["r6900"]["self"], v["rbr20"]["self"], v["rbs20"]["self"] = {R69}, {RBS}, {RBR}
        # Swapping the views' identities is the same as swapping the cables.
        v["rbr20"], v["rbs20"] = v["rbs20"], v["rbr20"]
        v["rbr20"]["self"], v["rbs20"]["self"] = {RBR}, {RBS}
        v["rbs20"]["ports"] = {"wan": {R69, D1, D2, W_R69}, "lan": (BEHIND_FLEX - {RBS}) | {RBR, W_RBR}, "phy1-ap0": {W_RBS}}
        v["rbs20"]["wireless"] = {"phy1-ap0"}
        v["rbr20"]["ports"] = {"lan1": {R69, RBS, FLX}, "phy0-ap0": {W_RBR}}
        v["rbr20"]["wireless"] = {"phy0-ap0"}
        v["flex"]["ports"]["3"] = {RBR, W_RBR}
        t = tp.Tree(v, INFRA)
        self.assertEqual(t.nodes["rbs20"]["parent"], "r6900")
        self.assertEqual(t.nodes["flex"]["parent"], "rbs20")
        self.assertEqual((t.nodes["rbr20"]["parent"], t.nodes["rbr20"]["port"]), ("flex", "3"))
        self.assertEqual(t.locate(W_RBR), ("wifi", "rbr20"))

    def test_unknown_switch_between(self):
        """pve2 and the PC both behind Flex port 5: something we cannot read joins them."""
        v = views()
        v["flex"]["ports"]["5"] |= {PC}
        v["rb5009"]["ports"]["ether6"] = set()
        t = tp.Tree(v, INFRA)
        self.assertEqual(t.nodes["hub:flex:5"], {"parent": "flex", "port": "5", "uplink": None})
        self.assertEqual(t.nodes["pc"]["parent"], "hub:flex:5")
        self.assertEqual(t.nodes["pve2"]["parent"], "hub:flex:5")
        self.assertEqual(t.locate(VM1), None)  # two blind nodes on that port: cannot tell

    def test_lldp_agrees_and_names_the_hosts_ports(self):
        v = with_lldp(views())
        t = tp.Tree(v, INFRA)
        want = shape(tp.Tree(views(), INFRA))
        want["pve"] = ("rb5009", "ether2", "eno1")  # the RB5009 heard which port of pve it is
        self.assertEqual(shape(t), want)
        self.assertEqual(t.lldp_at("rb5009", "ether2"), "pve")
        self.assertEqual(t.lldp_at("rbr20", "wan"), None)  # a device that speaks LLDP is not ours

    def test_lldp_rules_out_a_false_hub(self):
        """RBR20's table misses Flex (hardware forwarding): by the tables alone RBR20 and Flex both look
        direct on the router's port 3. LLDP on RBR20's lan hears Flex, so Flex is behind RBR20."""
        v = views()
        v["rbr20"]["ports"]["lan"] = {W_RBS}
        self.assertIn("hub:r6900:port3", tp.Tree(v, INFRA).nodes)
        t = tp.Tree(with_lldp(v), INFRA)
        self.assertNotIn("hub:r6900:port3", t.nodes)
        self.assertEqual(shape(t)["flex"], ("rbr20", "lan", "2"))
        self.assertEqual(shape(t)["rbs20"], ("flex", "3", "lan1"))

    def test_lldp_finds_a_switch_the_tables_do_not_list(self):
        v = with_lldp(views())
        v["flex"]["ports"]["3"] = set()
        v["r6900"]["ports"]["port3"] -= {RBS}
        v["rbr20"]["ports"]["lan"] -= {RBS}
        self.assertEqual(shape(tp.Tree(v, INFRA))["rbs20"], ("flex", "3", "lan1"))

    def test_lldp_flex_uplink_without_the_reader_guessing(self):
        v = with_lldp(views())
        v["flex"]["uplink"] = None
        self.assertEqual(shape(tp.Tree(v, INFRA))["flex"], ("rbr20", "lan", "2"))

    def test_lldp_stale_after_a_move_loses_to_the_table(self):
        """RB5009 moved from Flex port 1 to 4. The Flex's LLDP entry on 1 lives on until it times out;
        its table already has the RB5009 on 4."""
        v = with_lldp(views())
        v["flex"]["ports"]["4"] = v["flex"]["ports"].pop("1")
        v["flex"]["lldp"]["1"] = [{"chassis": RB5, "name": "", "port": ""}]
        self.assertEqual(shape(tp.Tree(v, INFRA))["rb5009"], ("flex", "4", "ether1-Wan"))

    def test_lldp_passed_on_by_a_switch_in_between_loses_to_the_table(self):
        """pve2 moved behind RBS20 (lan2), which does not speak LLDP but passes it on: the Flex hears
        pve2 on port 3. RBS20's table lists pve2 below itself, so RBS20 is in between."""
        v = with_lldp(views())
        del v["rbs20"]["lldp"]
        del v["flex"]["ports"]["5"], v["flex"]["lldp"]["5"]
        v["flex"]["ports"]["3"] |= {PVE2, VM1, VM2}
        v["flex"]["lldp"]["3"] = [{"chassis": PVE2, "name": "", "port": ""}]
        v["rbs20"]["ports"]["lan2"] = {PVE2, VM1, VM2}
        s = shape(tp.Tree(v, INFRA))
        self.assertEqual(s["rbs20"], ("flex", "3", "lan1"))
        self.assertEqual(s["pve2"], ("rbs20", "lan2", None))

    def test_lldp_shared_segment_is_ignored(self):
        """Something between forwards LLDP: RBR20's wan hears two of ours. Neither counts."""
        v = with_lldp(views())
        v["rbr20"]["lldp"]["wan"] = [{"chassis": RB5, "name": "", "port": ""}, {"chassis": PVE2, "name": "", "port": ""}]
        t = tp.Tree(v, INFRA)
        self.assertEqual(t.lldp_at("rbr20", "wan"), None)
        self.assertEqual(shape(t), shape(tp.Tree(with_lldp(views()), INFRA)))

    def test_unreadable_switch(self):
        v = views()
        v["rb5009"] = None
        # sync remembers each switch's own MACs, so they are known while it cannot be read
        infra = {**INFRA, "rb5009": {**INFRA["rb5009"], "macs": [RB5]}}
        t = tp.Tree(v, infra)
        self.assertIn("rb5009", t.nodes)  # seen from above
        self.assertNotIn("pc", t.nodes)


class StableTest(unittest.TestCase):
    def test_change_needs_three_rounds(self):
        a = shape_tree(tp.Tree(views(), INFRA))
        v = views()
        v["r6900"]["ports"]["port3"].discard(RBR)
        v["r6900"]["ports"]["port1"].add(RBR)
        b = shape_tree(tp.Tree(v, INFRA))
        self.assertNotEqual(a, b)
        st, tree = tp.stable_tree({}, a, {"r6900"})
        for _ in range(2):
            st, tree = tp.stable_tree(st, b, {"r6900"})
            self.assertEqual(tree, a)
        st, tree = tp.stable_tree(st, b, {"r6900"})
        self.assertEqual(tree, b)

    def test_flapping_never_applies(self):
        a = shape_tree(tp.Tree(views(), INFRA))
        b = copy.deepcopy(a)
        b["pc"]["port"] = "ether7"
        st, tree = tp.stable_tree({}, a, set())
        for nxt in (b, b, a, b, b, a):
            st, tree = tp.stable_tree(st, nxt, set())
            self.assertEqual(tree, a)

    def test_lost_branch_kept_while_its_switch_is_unreadable(self):
        a = shape_tree(tp.Tree(views(), INFRA))
        v = views()
        v["rb5009"] = None
        lost = shape_tree(tp.Tree(v, {**INFRA, "rb5009": {**INFRA["rb5009"], "macs": [RB5]}}))
        st, _ = tp.stable_tree({}, a, set())
        st, tree = tp.stable_tree(st, lost, {"r6900", "rbr20", "flex", "rbs20"})
        self.assertEqual(tree, a)
        # Readable again and the PC really is gone: it goes after three rounds.
        v = views()
        v["rb5009"]["ports"]["ether6"] = set()
        gone = shape_tree(tp.Tree(v, INFRA))
        for _ in range(3):
            st, tree = tp.stable_tree(st, gone, {"r6900", "rbr20", "flex", "rbs20", "rb5009"})
        self.assertNotIn("pc", tree)


def shape_tree(t):
    return copy.deepcopy(t.nodes)


class LayoutTest(unittest.TestCase):
    def items(self):
        t = tp.Tree(views(), INFRA)
        items = {"ont": {"parent": None, "kind": "ont", "order": 0}}
        for i, (k, n) in enumerate(sorted(t.nodes.items())):
            items[k] = {"parent": n["parent"] or "ont", "kind": INFRA.get(k, {}).get("kind", "hub"), "order": i}
        for i, d in enumerate((D1, D2)):
            items[d] = {"parent": "r6900", "kind": "device", "order": 100 + i}
        return items

    def test_deterministic_and_apart(self):
        a = tp.layout(self.items(), "ont")
        self.assertEqual(a, tp.layout(self.items(), "ont"))
        spots = [(x, y) for x, y, *_ in a.values()]
        self.assertEqual(len(spots), len(set(spots)))

    def test_chain_left_to_right(self):
        a = tp.layout(self.items(), "ont")
        chain = ["ont", "r6900", "rbr20", "flex", "rb5009"]
        xs = [a[k][0] for k in chain]
        self.assertEqual(xs, sorted(xs))
        self.assertEqual({a[k][1] for k in chain}, {tp.TOP})
        self.assertEqual(a["rbr20"][2:4], (tp.R, tp.L))
        self.assertEqual(a["pc"][2:4], (tp.B, tp.T))
        self.assertGreater(a["pc"][1], tp.TOP)

    def test_leaves_wrap(self):
        items = self.items()
        for i in range(7):
            items[f"leaf{i}"] = {"parent": "pc", "kind": "device", "order": i}
        a = tp.layout(items, "ont")
        rows = sorted({a[f"leaf{i}"][1] for i in range(7)})
        self.assertEqual(len(rows), 3)  # 3 + 3 + 1
        self.assertEqual(rows[1] - rows[0], tp.LEAF_ROW)

    def test_links_down_bend_at_right_angles(self):
        items = self.items()
        for i in range(5):
            items[f"leaf{i}"] = {"parent": "pc", "kind": "device", "order": i}
        a = tp.layout(items, "ont")
        for k, (x, y, aa, za, ai, via) in a.items():
            p = items[k]["parent"]
            if aa != tp.B:
                self.assertEqual(via, [])
                continue
            px, py = a[p][:2]
            pts = [(px, py), *via, (x, y)]
            # Each piece is straight across or straight down, and the last goes down into the node.
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                self.assertTrue(x1 == x2 or y1 == y2, (k, pts))
            self.assertEqual(pts[-2][0], x, k)
            self.assertLess(pts[-2][1], y, k)
        # A second-row leaf goes round the first row, not through it.
        lane = a["leaf3"][5][1][0]
        self.assertLess(lane, min(a[f"leaf{i}"][0] for i in range(3)))

    def test_columns_do_not_overlap(self):
        a = tp.layout(self.items(), "ont")
        rows = {}
        for x, y, *_ in a.values():
            rows.setdefault(y, []).append(x)
        for xs in rows.values():
            xs.sort()
            self.assertTrue(all(b - a >= tp.UNIT for a, b in zip(xs, xs[1:])), xs)


if __name__ == "__main__":
    unittest.main()
