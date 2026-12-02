"""Works out which Wi-Fi device is drawn where, from the station metrics in Prometheus.

Reads homemap_station_* (one series per AP and station, with an `ap` label set by the
scrape config), whether each AP could be read, and DHCP names; keeps the state of
devices.py; and serves for the Home Weathermap panel:
  home_map_heartbeat_timestamp_seconds   when the list was last worked out
  home_map_device_info{mac,label,ap,slot,status,band,signal,icon} 1
  home_map_flow_bps{link,dir}            traffic of each device link (A: AP -> device)
Standard library only.

Environment: PROM_URL, CONFIG (JSON file), STATE (JSON file), PORT (default 9102),
EVERY (seconds, default 15).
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


def main():
    env = os.environ
    cfg = json.loads(pathlib.Path(env["CONFIG"]).read_text(encoding="utf-8"))
    state_path = pathlib.Path(env["STATE"])
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    every = float(env.get("EVERY", "15"))
    query = lambda q: prom_query(env["PROM_URL"], q)  # noqa: E731
    lock = threading.Lock()
    current = {"text": None}

    def loop():
        nonlocal state
        while True:
            now = time.time()
            try:
                state, devs, rates = step(state, query, cfg, now)
                text = render(devs, rates, now, cfg)
                with lock:
                    current["text"] = text
                tmp = state_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, state_path)
            except Exception as e:  # Prometheus down or a bad answer: keep the old heartbeat, so the map says so
                print(time.strftime("%H:%M:%S"), "sync failed:", e, flush=True)
            time.sleep(every)

    threading.Thread(target=loop, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/metrics":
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

    ThreadingHTTPServer(("0.0.0.0", int(env.get("PORT", "9102"))), Handler).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
