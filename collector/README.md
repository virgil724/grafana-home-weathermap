# Home Weathermap collectors

Standard-library Python, image `ghcr.io/virgil724/homemap-collector` (`Dockerfile.collector`).

- `r6900_exporter.py`: Prometheus exporter for a FreshTomato (Broadcom) router over one long SSH
  connection. On the router, `router/freshtomato-collect.sh` is the forced command of one key:
  `command="sh /jffs/homemap/collect.sh",restrict ssh-ed25519 ...` (FreshTomato's dropbear has no
  `from=`). It reads switch MIB counters (`et robord`), Wi-Fi stations (`wl`), DHCP leases, the
  router's own MACs, and the switch MAC table (`robocfg showmacs`). That last one is the only write:
  to search the table it sets the switch's ARL search control registers (it changes no VLAN, port
  or table entry).
- `router/openwrt-homemap.lua`: collector for `prometheus-node-exporter-lua` on OpenWrt APs
  (`/usr/lib/lua/prometheus-collectors/homemap.lua`). The stock ethtool collector truncates the
  64-bit switch counters to 32 bits, and `wifi_stations` prints no bytes on 25.12; this one reads
  the counters through `router/openwrt-counters.sh` (installed as `/usr/libexec/homemap/counters`,
  mode 0755; needs the `ethtool` package; it was first written as an rpcd plugin, hence its
  `list`/`call` interface), the bridge MAC table through the same script's `get`, the AP's own
  MACs from /sys/class/net, and the stations through ubus iwinfo.
- `homemap_sync.py`: works out which Wi-Fi device is drawn where (`devices.py`) and serves the
  device list, a heartbeat and the device link traffic for the panel's live settings. With
  `infra` in its config it also draws the whole map (`graph.py`, panel live mode `graph`): the
  wiring from the switches' MAC tables (`topology.py`; the RB5009's over its API, `routeros.py`),
  every device that is not part of the infrastructure, the Proxmox guests, a tree layout, and the
  traffic of every link from the counter at one of its ends. A changed wiring is applied after it
  was seen three rounds in a row; a switch that cannot be read keeps its branch as it was.

Tests: `cd collector && python -m unittest`.
