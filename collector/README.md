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
  MACs from /sys/class/net, and the stations through ubus iwinfo. With `lldpd` installed it also
  exports the LLDP neighbours (`homemap_lldp_neighbor_info{port,chassis,name,remote_port}`).
- `homemap_sync.py`: works out which Wi-Fi device is drawn where (`devices.py`) and serves the
  device list, a heartbeat and the device link traffic for the panel's live settings. With
  `infra` in its config it also draws the whole map (`graph.py`, panel live mode `graph`): the
  wiring from the switches' MAC tables (`topology.py`; the RB5009's over its API, `routeros.py`),
  every device that is not part of the infrastructure, the Proxmox guests, a tree layout, and the
  traffic of every link from the counter at one of its ends. A changed wiring is applied after it
  was seen three rounds in a row; a switch that cannot be read keeps its branch as it was.
  LLDP, where it is spoken, says directly who is on which port and wins over the MAC tables: the
  APs' lldpd (above), the RB5009's `/ip/neighbor`, and the UniFi controller's LLDP table and
  uplink of the Flex Mini (`unifi.py`; UnPoller exports neither).

## LLDP

lldpd only sends and listens; it changes no forwarding. What was set up:

- OpenWrt APs: `apk add lldpd`, then on the physical ports only (the stock `lan` is resolved to
  the bridge's VLAN device and finds no port), with the port name as port ID:

  ```sh
  uci -q delete lldpd.config.interface
  uci add_list lldpd.config.interface='lan*'
  uci add_list lldpd.config.interface='wan*'
  uci set lldpd.config.lldp_portidsubtype=ifname
  uci set lldpd.config.lldp_tx_interval=30
  uci set lldpd.config.lldp_hostname=<name>
  for p in cdp fdp sonmp edp; do uci set lldpd.config.enable_$p=0; done
  uci -q delete lldpd.config.lldp_location
  uci commit lldpd && /etc/init.d/lldpd restart
  ```

- Proxmox hosts: `/etc/lldpd.d/homemap.conf` with `configure system interface pattern <nic>` and
  `configure lldp portidsubtype ifname`, then `apt install lldpd` (only the physical NIC, not the
  guests' tap devices). Their neighbours report which port they are on.
- RouterOS: the port must be in the `/ip neighbor discovery-settings` interface list.
- UniFi Flex Mini: sends LLDP by itself, but with its own MAC as port ID; its LLDP table is read
  from the controller.

A switch that does not stop LLDP (the R6900's Broadcom chip) passes it on, so a port can hear a
device that is not directly on it; a port that hears more than one of ours is not used.

LLDP comes first, the MAC tables second, and the tables overrule LLDP when they plainly disagree:
the neighbour is in the switch's table on another port and not on this one (a moved cable; the
neighbour entry lives on until its TTL, about two minutes), or a switch behind the port lists the
neighbour below itself (something in between passed LLDP on). Around both sits the hysteresis and
the last known tree for switches that cannot be read.

Tests: `cd collector && python -m unittest`.
