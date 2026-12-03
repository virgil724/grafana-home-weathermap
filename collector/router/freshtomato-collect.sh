#!/bin/sh
# homemap: router data for the Home Weathermap collector (forced command of one SSH key; any client command is ignored).
# Prints one snapshot every 10 s on the same connection, ending with "end". Reads et robord
# (never robowr), robocfg showports, wl getters, /proc, the DHCP leases, and the switch MAC table
# with robocfg showmacs. showmacs is the one exception to reading only: to search the table it
# writes the switch's ARL search control registers (page 0x05: read/write control 0x81, search
# control 0x80). It changes no VLAN, port or table entry.
PATH=/bin:/usr/bin:/sbin:/usr/sbin
export PATH
snapshot() {
  echo "homemap-r6900 1"
  echo "version $(nvram get os_version)"
  echo "uptime $(cut -d' ' -f1 /proc/uptime)"
  echo "load $(cut -d' ' -f1-3 /proc/loadavg)"
  # The router's own MACs (every interface), so the map can tell it apart in the other tables.
  cat /sys/class/net/*/address 2>/dev/null | sort -u | awk '$1!="00:00:00:00:00:00"{print "self", $1}'
  awk '$1=="MemTotal:"||$1=="MemFree:"||$1=="Buffers:"||$1=="Cached:"{print "mem", $1, $2}' /proc/meminfo
  # Switch MIB counters of ports 0-4 (page 0x20 + port): received, sent.
  for p in 0 1 2 3 4; do
    echo "mib $p $(et -i eth0 robord 0x2$p 0x50 8 2>&1 | tail -n 1) $(et -i eth0 robord 0x2$p 0x00 8 2>&1 | tail -n 1)"
  done
  robocfg showports 2>/dev/null | awk '$1=="Port"&&$2~/^[0-4]:$/{print "port", substr($2,1,1), $3}'
  # Learned (DYNAMIC) MACs of the front ports 0-4: VLAN, MAC, type, port. Static and CPU entries are left out.
  robocfg showmacs 2>/dev/null | awk '$3=="DYNAMIC"&&NF==4&&$4~/^[0-4]$/{print "fdb", $4, $1+0, tolower($2)}'
  sed 's/:/ /' /proc/net/dev | awk '$1=="vlan1"||$1=="vlan2"||$1=="eth1"||$1=="eth2"{print "dev", $1, $2, $10}'
  echo "ppp0 $(cat /sys/class/net/ppp0/operstate 2>/dev/null || echo none) $([ -e /sys/class/net/ppp0 ] && echo present)"
  for w in eth1 eth2; do
    echo "wl $w $(wl -i $w chanspec 2>/dev/null | cut -d' ' -f1) $(wl -i $w ssid 2>/dev/null)"
    for m in $(wl -i $w assoclist 2>/dev/null | awk '{print $2}'); do
      echo "sta $w $m $(wl -i $w rssi $m 2>/dev/null) $(wl -i $w sta_info $m 2>/dev/null | awk '/in network/{n=$3} /tx ucast bytes:/{t=$4} /rx ucast bytes:/{r=$4} /rate of last tx pkt:/{tr=$6} /rate of last rx pkt:/{rr=$6} END{print n+0, t+0, r+0, tr+0, rr+0}')"
    done
  done
  awk 'NR>1&&$3!="0x0"{print "arp", $1, $4, $6}' /proc/net/arp
  awk '{print "lease", $1, $2, $3, $4}' /var/lib/misc/dnsmasq.leases 2>/dev/null
  echo "end"
}
while :; do
  snapshot || exit 1
  sleep 10
done
