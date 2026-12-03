"""The UniFi Network application's view of a switch: its LLDP neighbours and its uplink port.
UnPoller exports neither. Classic API (/api/login, /api/s/<site>/stat/device), read only, standard
library only. The controller's own certificate is self-signed, so it is not checked; use it inside
the cluster only.
"""

import http.cookiejar
import json
import ssl
import urllib.error
import urllib.request


class Controller:
    def __init__(self, url, user, password, site="default", timeout=10):
        self.url, self.user, self.password, self.site, self.timeout = url.rstrip("/"), user, password, site, timeout
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.logged_in = False

    def _login(self):
        body = json.dumps({"username": self.user, "password": self.password}).encode()
        req = urllib.request.Request(self.url + "/api/login", body, {"Content-Type": "application/json"})
        self.opener.open(req, timeout=self.timeout).close()
        self.logged_in = True

    def devices(self):
        """stat/device; logs in when there is no session yet or it expired."""
        for attempt in (0, 1):
            if not self.logged_in:
                self._login()
            try:
                with self.opener.open(f"{self.url}/api/s/{self.site}/stat/device", timeout=self.timeout) as r:
                    return json.load(r).get("data", [])
            except urllib.error.HTTPError as e:
                if e.code != 401 or attempt:
                    raise
                self.logged_in = False
        return []


def switch_lldp(devices, name):
    """{"lldp": {port: [{"chassis", "name", "port"}]}, "uplink": port or None} of the device called
    `name`, or None when the controller does not list it."""
    d = next((x for x in devices if x.get("name") == name), None)
    if d is None:
        return None
    lldp = {}
    for e in d.get("lldp_table") or []:
        port, chassis = str(e.get("local_port_idx", "")), (e.get("chassis_id") or "").lower()
        if port and chassis:
            lldp.setdefault(port, []).append({"chassis": chassis, "name": e.get("chassis_name") or "", "port": e.get("port_id") or ""})
    up = (d.get("last_uplink") or {}).get("port_idx")
    if up in (None, ""):
        up = (d.get("uplink") or {}).get("port_idx")
    return {"lldp": lldp, "uplink": None if up in (None, "") else str(up)}
