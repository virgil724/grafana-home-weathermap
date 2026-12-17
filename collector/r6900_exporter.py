"""Prometheus exporter for a FreshTomato router (Broadcom), read over one long SSH connection.

The router side is a forced-command script (see collector/README.md) that prints a snapshot
every 10 s, ending with a line "end". This keeps a single connection open, because FreshTomato
limits new SSH connections per source. Standard library only.

Environment: SSH_TARGET (user@host), SSH_KEY, SSH_KNOWN_HOSTS, SSH_HOST_KEY_ALIAS,
PORT (default 9101), MAX_AGE (seconds a snapshot stays valid, default 40), RETRY (default 30),
HEALTH_MAX_AGE (seconds before /healthz reports a stalled reader loop).
"""

import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def parse(lines):
    """One snapshot as a dict. Unknown or malformed lines are skipped."""
    snap = {"chip": {}, "stations": [], "leases": [], "radios": {}, "fdb": [], "self": set()}
    for line in lines:
        f = line.split()
        if not f:
            continue
        try:
            if f[0] == "mib" and len(f) == 4:
                snap["chip"][f"port{int(f[1])}"] = (int(f[2], 16), int(f[3], 16))
            elif f[0] == "wl" and len(f) >= 3:
                ch = re.match(r"(\d+)", f[2])
                snap["radios"][f[1]] = "5g" if ch and int(ch.group(1)) > 14 else "2g"
            elif f[0] == "sta" and len(f) >= 9:
                mac = f[2].lower()
                if MAC.match(mac):
                    snap["stations"].append(
                        {"ifname": f[1], "mac": mac, "signal": int(f[3]), "tx": int(f[5]), "rx": int(f[6])}
                    )
            elif f[0] == "fdb" and len(f) == 4:
                mac = f[3].lower()
                if MAC.match(mac):
                    snap["fdb"].append({"port": f"port{int(f[1])}", "vlan": int(f[2]), "mac": mac})
            elif f[0] == "self" and len(f) == 2:
                if MAC.match(f[1].lower()):
                    snap["self"].add(f[1].lower())
            elif f[0] == "lease" and len(f) >= 4:
                mac = f[2].lower()
                if MAC.match(mac):
                    snap["leases"].append({"mac": mac, "ip": f[3], "hostname": f[4] if len(f) > 4 else "*"})
        except ValueError:
            continue
    return snap


def esc(v):
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def labels(**kv):
    return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in kv.items()) + "}"


def render(snap, age, max_age):
    out = [
        "# TYPE homemap_r6900_up gauge",
        f"homemap_r6900_up {1 if snap is not None and age <= max_age else 0}",
        "# TYPE homemap_r6900_snapshot_age_seconds gauge",
        f"homemap_r6900_snapshot_age_seconds {age:.1f}" if snap is not None else "homemap_r6900_snapshot_age_seconds NaN",
    ]
    # A stale snapshot is not served: missing data must show as missing.
    if snap is None or age > max_age:
        return "\n".join(out) + "\n"
    out += ["# TYPE homemap_chip_receive_bytes_total counter", "# TYPE homemap_chip_transmit_bytes_total counter"]
    for dev, (rx, tx) in sorted(snap["chip"].items()):
        out.append(f"homemap_chip_receive_bytes_total{labels(device=dev)} {rx}")
        out.append(f"homemap_chip_transmit_bytes_total{labels(device=dev)} {tx}")
    out += [
        "# TYPE homemap_station_receive_bytes_total counter",
        "# TYPE homemap_station_transmit_bytes_total counter",
        "# TYPE homemap_station_signal_dbm gauge",
    ]
    for s in snap["stations"]:
        lab = labels(ifname=s["ifname"], band=snap["radios"].get(s["ifname"], ""), mac=s["mac"])
        # rx: what the router received from the station; tx: what it sent to it.
        out.append(f"homemap_station_receive_bytes_total{lab} {s['rx']}")
        out.append(f"homemap_station_transmit_bytes_total{lab} {s['tx']}")
        out.append(f"homemap_station_signal_dbm{lab} {s['signal']}")
    # Where the switch learned each MAC (front ports only), and the router's own MAC.
    out.append("# TYPE homemap_fdb_info gauge")
    for e in snap["fdb"]:
        out.append(f"homemap_fdb_info{labels(port=e['port'], vlan=e['vlan'], mac=e['mac'], wireless=0)} 1")
    out.append("# TYPE homemap_bridge_mac_info gauge")
    for m in sorted(snap["self"]):
        out.append(f"homemap_bridge_mac_info{labels(mac=m)} 1")
    out.append("# TYPE homemap_dhcp_lease_info gauge")
    for lease in snap["leases"]:
        out.append(f"homemap_dhcp_lease_info{labels(mac=lease['mac'], ip=lease['ip'], hostname=lease['hostname'])} 1")
    return "\n".join(out) + "\n"


class State:
    def __init__(self, clock=time.monotonic):
        self.lock = threading.Lock()
        self.snap = None
        self.at = 0.0
        self.heartbeat = clock()

    def touch(self, now=None):
        ts = time.monotonic() if now is None else now
        with self.lock:
            self.heartbeat = ts


def is_healthy(state, health_max_age, worker=None, now=None):
    """Local-only liveness check: worker thread alive and loop heartbeat fresh."""
    if worker is not None and not worker.is_alive():
        return False, "worker dead\n"
    ts = time.monotonic() if now is None else now
    with state.lock:
        hb = state.heartbeat
    if (ts - hb) > health_max_age:
        return False, "heartbeat stale\n"
    return True, "ok\n"


def reader(state, cmd, retry, clock=time.monotonic):
    while True:
        started = time.time()
        state.touch(clock())
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            lines = []
            for line in proc.stdout:
                line = line.rstrip("\n")
                if line == "end":
                    snap = parse(lines)
                    now_mono = clock()
                    with state.lock:
                        state.snap, state.at, state.heartbeat = snap, time.time(), now_mono
                    lines = []
                else:
                    lines.append(line)
            proc.wait()
            err = proc.stderr.read().strip()
            print(time.strftime("%H:%M:%S"), "ssh ended", proc.returncode, err[-300:], flush=True)
        except OSError as e:
            print(time.strftime("%H:%M:%S"), "ssh failed", e, flush=True)
        state.touch(clock())
        # Never more than one new connection per `retry` seconds.
        time.sleep(max(0.0, retry - (time.time() - started)) + 1)


def make_handler(state, max_age, health_max_age, worker=None, clock=time.monotonic):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                ok, msg = is_healthy(state, health_max_age, worker=worker, now=clock())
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
            with state.lock:
                snap, at = state.snap, state.at
            body = render(snap, time.time() - at, max_age).encode()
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
    cmd = [
        "ssh", "-T", "-i", env["SSH_KEY"],
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", f"UserKnownHostsFile={env['SSH_KNOWN_HOSTS']}", "-o", f"HostKeyAlias={env['SSH_HOST_KEY_ALIAS']}",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=10",
        env["SSH_TARGET"],
    ]  # fmt: skip
    max_age, retry = float(env.get("MAX_AGE", "40")), float(env.get("RETRY", "30"))
    health_max_age = float(env.get("HEALTH_MAX_AGE", str(max(120.0, 3 * max_age, 2 * retry + 60.0))))
    state = State()
    worker = threading.Thread(target=reader, args=(state, cmd, retry), daemon=True)
    worker.start()

    handler = make_handler(state, max_age, health_max_age, worker=worker)
    ThreadingHTTPServer(("0.0.0.0", int(env.get("PORT", "9101"))), handler).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
