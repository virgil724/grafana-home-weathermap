"""The whole map from the MAC tables: reads them from Prometheus (and the RB5009 over its API),
works out the wiring (topology.py), keeps the devices (devices.py), lays it out and computes the
traffic of every link. Everything but `read` is pure.

Config keys used here (sync.json):
  "infra": {key: {"label", "icon", "kind", "macs", "ports": {port: label}, "uplink", "root", "wan",
                  "pve", "counters": "chip" | "mktxp" | "unpoller"}}
  "flex": {"key": "flex", "name": "<UniFi device name>"}
  "routeros": {"key": "rb5009", "host": "...", "credentials": "<file with username:/password: lines>"}
  "unifi": {"url": "https://...:8443", "user": "...", "password_file": "...", "site": "default"}
  infra[key]["lldp"]: the name it sends over LLDP, when that is neither its key nor its label
  "attach_slots": {"wifi": 4, "port": 3, "node": 4, "vm": 6}
"""

import topology as tp
from devices import assign_slots, update, view

# Traffic of a link, by where its counter is. a: the counter of what goes from parent to child.
FAMILIES = {
    "chip": ("homemap_chip_transmit_bytes_total", "homemap_chip_receive_bytes_total", ("ap", "device"), "30s"),
    "mktxp": ("mktxp_interface_tx_byte_total", "mktxp_interface_rx_byte_total", ("name",), "30s"),
    "unpoller": ("unpoller_device_port_transmit_bytes_total", "unpoller_device_port_receive_bytes_total", ("port_num",), "3m"),
    "station": ("homemap_station_transmit_bytes_total", "homemap_station_receive_bytes_total", ("ap", "mac"), "1m"),
    "pve": ("pve_network_receive_bytes_total", "pve_network_transmit_bytes_total", ("pve", "id"), "90s"),
}
PREFER = {"chip": 0, "mktxp": 1, "station": 1, "pve": 1, "unpoller": 2}


def read(query, cfg, rb=None, flex_lldp=None):
    """Views for topology.py, Wi-Fi details, names and guests, from Prometheus (and `rb`: the
    RB5009's (view, names) or None when it could not be read; `flex_lldp`: the Flex's LLDP table
    and uplink from the UniFi controller, {"lldp": {...}, "uplink": port or None}, or None)."""
    readable = {}
    for ap, q in cfg["readable"].items():
        rows = query(q)
        readable[ap] = bool(rows) and min(v for _, v in rows) >= 1
    views = {k: ({"self": set(), "ports": {}, "wireless": set(), "uplink": None} if ok else None)
             for k, ok in readable.items()}  # fmt: skip
    for lab, _ in query("homemap_fdb_info"):
        v = views.get(lab.get("ap"))
        mac = lab.get("mac", "").lower()
        if v is None or not tp.is_unicast(mac):
            continue
        v["ports"].setdefault(lab.get("port", ""), set()).add(mac)
        if lab.get("wireless") == "1":
            v["wireless"].add(lab.get("port", ""))
    for lab, _ in query("homemap_bridge_mac_info"):
        v = views.get(lab.get("ap"))
        if v is not None:
            v["self"].add(lab.get("mac", "").lower())
    for lab, _ in query("homemap_lldp_neighbor_info"):
        v = views.get(lab.get("ap"))
        if v is not None:
            v.setdefault("lldp", {}).setdefault(lab.get("port", ""), []).append(
                {"chassis": lab.get("chassis", "").lower(), "name": lab.get("name", ""), "port": lab.get("remote_port", "")})
    wifi = {}
    for metric, field in (("homemap_station_signal_dbm", "signal"), ("homemap_station_inactive_milliseconds", "idle")):
        for lab, val in query(metric):
            key = (lab.get("ap", ""), lab.get("mac", "").lower())
            wifi.setdefault(key, {"band": lab.get("band", "")})[field] = val
    # A station a radio lists but the switch table does not is on the AP's "wl" port, a wireless
    # one: the router's radios are never in its switch table, and an AP's bridge table can miss a
    # station (seen on an OpenWrt AP's 5 GHz radio).
    for (ap, mac), _ in wifi.items():
        v = views.get(ap)
        if v is not None and not any(mac in ms for ms in v["ports"].values()):
            v["ports"].setdefault("wl", set()).add(mac)
            v["wireless"].add("wl")
    # Flex Mini: UnPoller lists the devices on each port but none on its uplink.
    fx = cfg.get("flex")
    if fx:
        name = fx["name"]
        dev = query(f'unpoller_device_info{{name="{name}"}}')
        if dev and query('up{job="unpoller"} == 1'):
            v = {"self": {dev[0][0].get("mac", "").lower()}, "ports": {}, "wireless": set(), "uplink": None}
            for lab, _ in query(f'unpoller_client_uptime_seconds{{sw_name="{name}"}}'):
                v["ports"].setdefault(lab.get("sw_port", ""), set()).add(lab.get("mac", "").lower())
            up = {lab.get("port_num") for lab, val in query(f'unpoller_device_port_port_speed_bps{{name="{name}"}}') if val > 0}
            free = sorted(up - set(v["ports"]))
            v["uplink"] = free[0] if len(free) == 1 else None
            if flex_lldp:  # the controller knows its uplink; better than guessing from the free port
                v["lldp"] = flex_lldp["lldp"]
                v["uplink"] = flex_lldp.get("uplink") or v["uplink"]
            views[fx["key"]] = v
        else:
            views[fx["key"]] = None
    names = {}
    for lab, _ in query("homemap_dhcp_lease_info"):
        h = lab.get("hostname", "")
        if h and h != "*":
            names[lab.get("mac", "").lower()] = h
    ros = cfg.get("routeros")
    if ros:
        views[ros["key"]] = rb[0] if rb else None
        if rb:
            names.update(rb[1])
    running = {(lab.get("pve"), lab.get("id")) for lab, val in query("pve_up") if val >= 1}
    guests = {}
    for lab, _ in query('pve_guest_info{template="0"}'):
        key = (lab.get("pve"), lab.get("id"))
        if key in running:
            guests.setdefault(key[0], []).append({"id": key[1], "name": lab.get("name", key[1])})
    return views, wifi, names, guests


def with_known_selves(state, views, infra):
    """Remember each switch's own MACs, so it is still recognised while it cannot be read."""
    selves = dict(state.get("selves") or {})
    for k, v in views.items():
        if v and v["self"]:
            selves[k] = sorted(v["self"])
    infra = {k: ({**c, "macs": sorted(set(c.get("macs", [])) | set(selves.get(k, [])))}) for k, c in infra.items()}
    return selves, infra


def attach_switch(a):
    return a.split("/")[0]


def step(state, views, wifi, names, guests, cfg, now):
    """One round. Returns (state, items, layout, links): what to draw and how to get each link's traffic."""
    infra_cfg = cfg["infra"]
    selves, infra = with_known_selves(state, views, infra_cfg)
    readable = {k for k, v in views.items() if v}
    tree = tp.Tree(views, infra)
    tstate, nodes = tp.stable_tree(state.get("topology") or {}, tree.nodes, readable)

    # Devices: every unicast MAC that is not part of the infrastructure.
    known = set(tree.owner)
    # The ISP side (what the root learned on its WAN port) is not ours to draw, wherever else it shows.
    root = tree.root
    known |= (views.get(root) or {}).get("ports", {}).get(infra[root].get("wan"), set())
    seen = {}
    for k, v in views.items():
        for p, ms in (v or {}).get("ports", {}).items():
            for m in ms:
                if m not in known and tp.is_unicast(m) and p != infra.get(k, {}).get("wan"):
                    seen[m] = True
    reading = {}
    for k in readable:
        reading[k] = []
        for p in views[k]["ports"]:
            reading[f"{k}/{p}"] = []
    for k, n in nodes.items():
        sw = attach_switch(n["parent"] or "")
        if not k.startswith("hub:") and (sw in readable or n["parent"] is None):
            reading[k] = []
    old = state.get("devices") or {}
    for d in old.values():  # a place that is gone, on a switch that can be read, is readable (and empty)
        if attach_switch(d["ap"]) in readable:
            reading.setdefault(d["ap"], [])
    for m in seen:
        where = tree.locate(m)
        if where is None:
            continue
        a = tp.attach_id(where)
        w = wifi.get((where[1], m), {}) if where[0] == "wifi" else {}
        band = w.get("band", "")
        reading.setdefault(a, []).append({
            "mac": m, "name": cfg.get("names", {}).get(m) or names.get(m) or "",
            "band": {"2g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz"}.get(band, band),
            "signal": None if w.get("signal") is None else int(w["signal"]), "idle": w.get("idle", 0),
        })  # fmt: skip
    devs_state = update(old, reading, now, cfg.get("grace_sec", 600))
    sizes = cfg.get("attach_slots", {"wifi": 4, "port": 3, "node": 4, "vm": 6})
    slots = {}
    for d in devs_state.values():
        a = d["ap"]
        slots[a] = sizes["port"] if "/" in a else sizes["wifi"] if a in readable or infra.get(a, {}).get("kind") == "switch" else sizes["node"]
    devs_state = assign_slots(devs_state, slots)
    devs = view(devs_state, reading)

    items = graph_items(nodes, infra, devs, guests, sizes, readable)
    layout = tp.layout(items, "ont")
    links = {k: link_counter(k, it, infra) for k, it in items.items() if it["parent"] is not None}
    new_state = {"topology": tstate, "devices": devs_state, "selves": selves}
    return new_state, items, layout, links


def port_label(infra, k, p):
    if p is None:
        return ""
    return infra.get(k, {}).get("ports", {}).get(p, p)


def graph_items(nodes, infra, devs, guests, sizes, readable):
    root = next(k for k, c in infra.items() if c.get("root"))
    ont = next((k for k, c in infra.items() if c.get("kind") == "ont"), "ont")
    oc = infra.get(ont, {})
    items = {"ont": {"parent": None, "kind": "ont", "label": oc.get("label", "ONT"), "icon": oc.get("icon", ""),
                     "order": (0,), "status": "online", "port_parent": "", "port_self": ""}}  # fmt: skip

    def status_of(k):
        c = infra.get(k, {})
        if c.get("kind") == "switch":
            return "online" if k in readable else "unknown"
        return "online"

    for k, n in nodes.items():
        c = infra.get(k, {})
        parent = n["parent"] or "ont"
        sw = parent.split(":")[1] if parent.startswith("hub:") else parent
        items[k] = {
            "parent": parent, "kind": c.get("kind", "hub"),
            "label": c.get("label", k) if not k.startswith("hub:") else "未知交換器",
            "icon": c.get("icon", "cisco/workgroup-switch"),
            "order": (0, tp.natural(n["port"] or "")), "status": status_of(k),
            "port_parent": port_label(infra, sw, n["port"]) if n["parent"] else port_label(infra, k, n["uplink"]),
            "port_self": port_label(infra, k, n["uplink"]) if n["parent"] else "",
            "sw": sw if n["parent"] else None, "port": n["port"], "uplink": n["uplink"],
        }  # fmt: skip

    groups = {}
    for d in devs:
        groups.setdefault(d["ap"], []).append(d)
    for a, ds in sorted(groups.items()):
        if "/" in a:
            sw, port = a.split("/", 1)
            if sw not in items:
                continue
            parent, pport = sw, port
            if len(ds) > 1:
                hub = f"hub:{sw}:{port}"
                if hub not in items:
                    items[hub] = {"parent": sw, "kind": "hub", "label": "未知交換器", "icon": "cisco/workgroup-switch",
                                  "order": (1, tp.natural(port)), "status": "online",
                                  "port_parent": port_label(infra, sw, port), "port_self": "",
                                  "sw": sw, "port": port, "uplink": None}  # fmt: skip
                parent, pport = hub, None
        else:
            if a not in items or infra.get(a, {}).get("kind") == "host":
                continue
            sw, parent, pport = a, a, None
        cap = sizes["port"] if "/" in a else sizes["wifi"]
        shown = [d for d in ds if d["slot"] is not None]
        more = [d for d in ds if d["slot"] is None]
        for d in shown:
            items[f"dev:{d['mac'].replace(':', '')}"] = {
                "parent": parent, "kind": "device", "label": d["label"], "icon": "", "mac": d["mac"],
                "order": (2, d["slot"]), "status": d["status"],
                "port_parent": port_label(infra, sw, pport) if pport and parent == sw else "", "port_self": "",
                "wifi": "/" not in a and infra.get(a, {}).get("kind") == "switch", "ap": a,
                "sw": sw if parent == sw else None, "port": pport, "band": d.get("band", ""), "signal": d.get("signal"),
            }  # fmt: skip
        if more:
            st = "online" if any(d["status"] == "online" for d in more) else more[0]["status"]
            items[f"more:{a}"] = {
                "parent": parent, "kind": "device", "label": f"另外 {len(more)} 台", "icon": "", "macs": [d["mac"] for d in more],
                "order": (2, cap), "status": st, "port_parent": "", "port_self": "",
                "wifi": "/" not in a and infra.get(a, {}).get("kind") == "switch", "ap": a, "sw": None, "port": None,
            }  # fmt: skip

    for k, c in infra.items():
        if c.get("pve") and k in items:
            gs = sorted(guests.get(c["pve"], []), key=lambda g: tp.natural(g["id"]))
            cap = sizes["vm"]
            shown, more = (gs, []) if len(gs) <= cap else (gs[: cap - 1], gs[cap - 1:])
            for i, g in enumerate(shown):
                items[f"vm:{c['pve']}:{g['id']}"] = {
                    "parent": k, "kind": "vm", "label": g["name"], "icon": "computers_monitors/virtual-pc",
                    "order": (3, i), "status": "online", "port_parent": "", "port_self": "",
                    "pve": c["pve"], "id": g["id"],
                }  # fmt: skip
            if more:
                items[f"more:vm:{c['pve']}"] = {
                    "parent": k, "kind": "vm", "label": f"另外 {len(more)} 台", "icon": "computers_monitors/virtual-pc",
                    "order": (3, cap), "status": "online", "port_parent": "", "port_self": "",
                    "pve": c["pve"], "ids": [g["id"] for g in more],
                }  # fmt: skip
    # Children of something that is not drawn are left out too.
    drawn = {}
    for k in sorted(items, key=lambda k: depth(items, k)):
        p = items[k]["parent"]
        if p is None or p in drawn:
            drawn[k] = items[k]
    return drawn


def depth(items, k):
    n = 0
    while items.get(k, {}).get("parent") is not None and n < 50:
        k = items[k]["parent"]
        n += 1
    return n


def link_counter(k, it, infra):
    """[(family, labels, invert)]: the counters whose sum is the link's traffic; [] for none."""
    if it["kind"] == "vm":
        ids = it.get("ids") or [it["id"]]
        return [("pve", {"pve": it["pve"], "id": i}, False) for i in ids]
    if it.get("wifi"):
        macs = it.get("macs") or [it["mac"]]
        return [("station", {"ap": it["ap"], "mac": m}, False) for m in macs]
    options = []
    sw, port = it.get("sw"), it.get("port")
    if sw and port is not None and infra.get(sw, {}).get("counters"):
        options.append((infra[sw]["counters"], sw, port, False))
    up = it.get("uplink")
    if up is not None and infra.get(k, {}).get("counters"):
        options.append((infra[k]["counters"], k, up, True))
    if not options:
        return []
    fam, s, p, inv = min(options, key=lambda o: PREFER[o[0]])
    key = {"chip": {"ap": s, "device": p}, "mktxp": {"name": p}, "unpoller": {"port_num": p}}[fam]
    return [(fam, key, inv)]


def rate_queries(cfg):
    """{(family, side): promql}: one query per counter family and direction."""
    out = {}
    fx = (cfg.get("flex") or {}).get("name")
    for fam, (a, z, by, win) in FAMILIES.items():
        sel = f'{{name="{fx}"}}' if fam == "unpoller" and fx else ""
        for side, metric in (("a", a), ("z", z)):
            out[(fam, side)] = f"sum by ({', '.join(by)}) (rate({metric}{sel}[{win}])) * 8"
    return out


def flows(links, rates):
    """{(link, "A"|"Z"): bps}. rates: {(family, side): {labels tuple: bps}}. Links without data are left out."""
    out = {}
    for k, specs in links.items():
        for d in ("A", "Z"):
            total, got = 0.0, False
            for fam, key, inv in specs:
                side = ("z" if d == "A" else "a") if inv else ("a" if d == "A" else "z")
                by = FAMILIES[fam][2]
                v = rates.get((fam, side), {}).get(tuple(key[b] for b in by))
                if v is not None:
                    total += v
                    got = True
            if got:
                out[(k, d)] = total
    return out
