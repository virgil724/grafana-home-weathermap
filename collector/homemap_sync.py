"""Works out which Wi-Fi device is drawn where, from the station metrics in Prometheus.

Reads homemap_station_* (one series per AP and station, with an `ap` label set by the
scrape config), whether each AP could be read, and DHCP names; keeps the state of
devices.py; and serves for the Home Weathermap panel:
  home_map_heartbeat_timestamp_seconds   when the list was last worked out
  home_map_device_info{mac,label,ap,slot,status,band,signal,icon} 1
  home_map_flow_bps{link,dir}            traffic of each device link (A: AP -> device)
Standard library only.

With "infra" in the config it also draws the whole map from the switches' MAC tables and LLDP
neighbours (graph.py; the RB5009 over its API, the Flex from the UniFi controller with "unifi"):
  home_map_node_info{id,key,parent,label,icon,kind,status,x,y,a_anchor,z_anchor,a_index,
                     port_parent,port_self,link,mac,band,signal,via,attached} 1
  via: the bends of the link from the parent, "x,y;x,y" (none: a straight line)
  attached: the parent's label (for tables)
  home_map_flow_bps{link="g:<key>",dir}  traffic of each of its links (A: parent -> node)

Environment: PROM_URL, CONFIG (JSON file), STATE (JSON file), PORT (default 9102),
EVERY (seconds, default 15), HEALTH_MAX_AGE (seconds before /healthz reports a stalled sync loop).
Config: {"slots": {"rbr20": 3, ...}, "grace_sec": 600, "names": {"aa:bb:..": "Phone"},
         "icons": {"aa:bb:..": "computers_monitors/laptop-device"}, "default_icon": "...",
         "readable": {"rbr20": "up{ap=\"rbr20\"}", "r6900": "min(homemap_r6900_up)"}}
"""

import json
import os
import pathlib
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import graph  # noqa: E402
import routeros  # noqa: E402
import unifi  # noqa: E402
from devices import assign_slots, update, view  # noqa: E402


def prom_query(url, q, timeout=10):
    """Instant query; a list of (labels, value). Raises on any error."""
    full = url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(full, timeout=timeout) as r:
        data = json.load(r)
    if data.get("status") != "success":
        raise RuntimeError(f"query failed: {q}")
    return [(x["metric"], float(x["value"][1])) for x in data["data"]["result"]]


def link_key(d):
    return f"more-{d['ap']}" if d["slot"] is None else "dev-" + d["mac"].replace(":", "")


def reading_from(query, cfg):
    """{ap: [stations] or None} plus DHCP names and per-station rates (bps)."""
    readable = {}
    for ap, q in cfg["readable"].items():
        rows = query(q)
        readable[ap] = bool(rows) and min(v for _, v in rows) >= 1
    by = {}
    for metric, field in (
        ("homemap_station_signal_dbm", "signal"),
        ("homemap_station_inactive_milliseconds", "idle"),
    ):
        for lab, v in query(metric):
            key = (lab.get("ap", ""), lab.get("mac", "").lower())
            by.setdefault(key, {"band": lab.get("band", "")})[field] = v
    for lab, _ in query("homemap_station_transmit_bytes_total"):
        key = (lab.get("ap", ""), lab.get("mac", "").lower())
        by.setdefault(key, {"band": lab.get("band", "")})
    rates = {}
    for metric, side in (("homemap_station_transmit_bytes_total", "A"), ("homemap_station_receive_bytes_total", "Z")):
        for lab, v in query(f"sum by (ap, mac) (rate({metric}[1m])) * 8"):
            rates[(lab.get("ap", ""), lab.get("mac", "").lower(), side)] = v
    names = {}
    for lab, _ in query("homemap_dhcp_lease_info"):
        h = lab.get("hostname", "")
        if h and h != "*":
            names[lab.get("mac", "").lower()] = h
    reading = {ap: ([] if ok else None) for ap, ok in readable.items()}
    for (ap, mac), s in by.items():
        if ap in reading and reading[ap] is not None and mac:
            sig = s.get("signal")
            reading[ap].append({
                "mac": mac,
                "name": cfg.get("names", {}).get(mac) or names.get(mac) or "",
                "band": {"2g": "2.4 GHz", "5g": "5 GHz", "6g": "6 GHz"}.get(s.get("band", ""), s.get("band", "")),
                "signal": None if sig is None else int(sig),
                "idle": s.get("idle", 0),
            })  # fmt: skip
    return reading, rates


def esc(v):
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def labels(**kv):
    return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in kv.items()) + "}"


def render(devs, rates, beat, cfg):
    out = [
        "# TYPE home_map_heartbeat_timestamp_seconds gauge",
        f"home_map_heartbeat_timestamp_seconds {beat:.3f}",
        "# TYPE home_map_device_info gauge",
    ]
    for d in devs:
        icon = cfg.get("icons", {}).get(d["mac"]) or cfg.get("default_icon", "computers_monitors/pda")
        slot = -1 if d["slot"] is None else d["slot"]
        sig = "" if d.get("signal") is None else d["signal"]
        out.append("home_map_device_info" + labels(mac=d["mac"], label=d["label"], ap=d["ap"], slot=slot,
                                                   status=d["status"], band=d.get("band", ""), signal=sig, icon=icon) + " 1")  # fmt: skip
    # Traffic of the device links. Devices that are not online, or have no rate yet, get none (n/a).
    flows = {}
    for d in devs:
        if d["status"] != "online":
            continue
        for side in ("A", "Z"):
            v = rates.get((d["ap"], d["mac"], side))
            if v is None:
                continue
            key = (f"{d['ap']}-{link_key(d)}", side)
            flows[key] = flows.get(key, 0.0) + v
    out.append("# TYPE home_map_flow_bps gauge")
    for (link, side), v in sorted(flows.items()):
        out.append("home_map_flow_bps" + labels(link=link, dir=side) + f" {v:.0f}")
    return "\n".join(out) + "\n"


def step(state, query, cfg, now):
    reading, rates = reading_from(query, cfg)
    state = assign_slots(update(state, reading, now, cfg.get("grace_sec", 600)), cfg["slots"])
    return state, view(state, reading), rates


def credentials(path):
    """username/password from a small YAML file of `key: value` lines (mktxp's credentials file)."""
    out = {}
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        k, sep, v = line.partition(":")
        if sep:
            out[k.strip()] = v.strip().strip("'\"")
    return out["username"], out["password"]


def read_rb(cfg):
    """The RB5009's view and DHCP names, or None when it cannot be read."""
    ros = cfg.get("routeros")
    if not ros:
        return None
    try:
        user, password = credentials(ros["credentials"])
        api = routeros.Api(ros["host"], user, password, timeout=8)
        try:
            return routeros.rb_view(api, cfg["infra"][ros["key"]]["uplink"])
        finally:
            api.close()
    except Exception as e:  # unreachable or refused: the map marks it unknown
        print(time.strftime("%H:%M:%S"), "routeros failed:", e, flush=True)
        return None


class FlexLldp:
    """The Flex's LLDP table and uplink from the UniFi controller, read at most once a minute (the
    controller refreshes it about that often). None when not configured or not readable."""

    def __init__(self, cfg, every=60):
        self.cfg, self.every, self.at, self.last, self.ctl = cfg.get("unifi"), every, 0.0, None, None

    def __call__(self, cfg, now):
        fx = cfg.get("flex")
        if not self.cfg or not fx:
            return None
        if now - self.at < self.every:
            return self.last
        self.at = now
        try:
            if self.ctl is None:
                pw = pathlib.Path(self.cfg["password_file"]).read_text(encoding="utf-8").strip()
                self.ctl = unifi.Controller(self.cfg["url"], self.cfg["user"], pw, self.cfg.get("site", "default"), timeout=8)
            self.last = unifi.switch_lldp(self.ctl.devices(), fx["name"])
        except Exception as e:  # unreachable or refused: fall back to UnPoller's guess
            print(time.strftime("%H:%M:%S"), "unifi failed:", e, flush=True)
            self.last = None
        return self.last


def graph_step(state, query, cfg, now, rb, flex_lldp=None):
    views, wifi, names, guests = graph.read(query, cfg, rb, flex_lldp)
    state, items, layout, links = graph.step(state, views, wifi, names, guests, cfg, now)
    rates = {}
    for key, q in graph.rate_queries(cfg).items():
        by = graph.FAMILIES[key[0]][2]
        rates[key] = {tuple(lab.get(b, "") for b in by): v for lab, v in query(q)}
    return state, items, layout, links, graph.flows(links, rates)


def render_graph(items, layout, links, flows):
    ids = {k: f"{k}@{layout[k][0]},{layout[k][1]}" for k in items}
    out = ["# TYPE home_map_node_info gauge"]
    for k in sorted(items):
        it = items[k]
        x, y, a_anchor, z_anchor, a_index, via = layout[k]
        has = bool(links.get(k)) and it["status"] == "online"
        sig = it.get("signal")
        out.append("home_map_node_info" + labels(
            id=ids[k], key=k, parent=ids.get(it["parent"], ""), label=it["label"], icon=it.get("icon", ""),
            kind=it["kind"], status=it["status"], x=x, y=y, a_anchor="" if a_anchor is None else a_anchor,
            z_anchor="" if z_anchor is None else z_anchor, a_index=a_index, port_parent=it.get("port_parent", ""),
            port_self=it.get("port_self", ""), link=f"g:{k}" if has else "", mac=it.get("mac", ""),
            band=it.get("band", ""), signal="" if sig is None else sig,
            via=";".join(f"{a},{b}" for a, b in via),
            attached=items.get(it["parent"], {}).get("label", "")) + " 1")  # fmt: skip
    out.append("# TYPE home_map_flow_bps gauge")
    for (k, d), v in sorted(flows.items()):
        if items.get(k, {}).get("status") == "online":
            out.append("home_map_flow_bps" + labels(link=f"g:{k}", dir=d) + f" {v:.0f}")
    return "\n".join(out) + "\n"


def is_healthy(lock, current, health_max_age, worker=None, now=None):
    """Local-only liveness check: sync worker thread alive and loop heartbeat fresh."""
    if worker is not None and not worker.is_alive():
        return False, "worker dead\n"
    ts = time.monotonic() if now is None else now
    with lock:
        hb = current.get("heartbeat")
    if hb is None or (ts - hb) > health_max_age:
        return False, "heartbeat stale\n"
    return True, "ok\n"


def make_handler(lock, current, health_max_age, worker=None, clock=time.monotonic):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                ok, msg = is_healthy(lock, current, health_max_age, worker=worker, now=clock())
                body = msg.encode()
                self.send_response(200 if ok else 503)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path != "/metrics":
                self.send_error(404)
                return
            with lock:
                text = current["text"] or ""
            body = text.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():
    env = os.environ
    cfg = json.loads(pathlib.Path(env["CONFIG"]).read_text(encoding="utf-8"))
    state_path = pathlib.Path(env["STATE"])
    saved = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    if "legacy" not in saved:  # the state file before the graph: the device list only
        saved = {"legacy": saved, "graph": {}}
    state, gstate = saved["legacy"], saved["graph"]
    every = float(env.get("EVERY", "15"))
    health_max_age = float(env.get("HEALTH_MAX_AGE", str(max(120.0, 4 * every))))
    query = lambda q: prom_query(env["PROM_URL"], q)  # noqa: E731
    lock = threading.Lock()
    current = {"text": None, "heartbeat": time.monotonic()}
    flex_lldp = FlexLldp(cfg)

    def loop():
        nonlocal state, gstate
        while True:
            now = time.time()
            with lock:
                current["heartbeat"] = time.monotonic()
            try:
                state, devs, rates = step(state, query, cfg, now)
                text = render(devs, rates, now, cfg)
                if cfg.get("infra"):
                    gstate, items, layout, links, flows = graph_step(gstate, query, cfg, now, read_rb(cfg), flex_lldp(cfg, now))
                    text += render_graph(items, layout, links, flows)
                with lock:
                    current["text"] = text
                tmp = state_path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"legacy": state, "graph": gstate}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, state_path)
            except Exception as e:  # Prometheus down or a bad answer: keep the old heartbeat, so the map says so
                print(time.strftime("%H:%M:%S"), "sync failed:", e, flush=True)
            finally:
                with lock:
                    current["heartbeat"] = time.monotonic()
            time.sleep(every)

    worker = threading.Thread(target=loop, daemon=True)
    worker.start()

    handler = make_handler(lock, current, health_max_age, worker=worker)
    ThreadingHTTPServer(("0.0.0.0", int(env.get("PORT", "9102"))), handler).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
