#!/bin/sh
# rpcd plugin (/usr/libexec/rpcd/omini-fdb): two methods without arguments.
# `get` returns the MAC table of br-lan, `counters` the switch chip's byte
# counters of the DSA ports (needs ethtool). Changes nothing.
BR=br-lan
NET=/sys/class/net

case "$1" in
list)
	echo '{"get":{},"counters":{}}'
	;;
call)
	if [ "$2" = counters ]; then
		# Strings: the values are 64-bit. A port without both values is left out.
		for d in "$NET"/*; do
			grep -qx DEVTYPE=dsa "$d/uevent" 2>/dev/null || continue
			echo "PORT ${d##*/}"
			ethtool -S "${d##*/}" 2>/dev/null
		done | awk '
			function add() {
				if (rx ~ /^[0-9]+$/ && tx ~ /^[0-9]+$/)
					out = out (out == "" ? "" : ",") "\"" name "\":{\"rx\":\"" rx "\",\"tx\":\"" tx "\"}"
				rx = tx = ""
			}
			$1 == "PORT" { add(); name = $2 }
			$1 == "RxGoodByte:" { rx = $2 }
			$1 == "TxByte:" { tx = $2 }
			END { add(); printf "{\"ports\":{%s}}\n", out }
		'
		exit
	fi
	[ "$2" = get ] || exit 1
	mac=$(cat "$NET/$BR/address") || exit 1
	macs=$(brctl showmacs "$BR") || exit 1
	{
		for p in "$NET/$BR"/brif/*; do
			n=${p##*/}
			carrier=$(cat "$NET/$n/carrier" 2>/dev/null)
			wireless=0
			[ -e "$NET/$n/phy80211" ] && wireless=1
			echo "PORT $(($(cat "$p/port_no"))) $n ${carrier:-0} $wireless"
		done
		echo "$macs"
	} | awk -v mac="$mac" '
		function bool(v) { return v == 1 ? "true" : "false" }
		$1 == "PORT" {
			name[$2] = $3
			ports = ports (ports == "" ? "" : ",") "\"" $3 "\":{\"carrier\":" bool($4) ",\"wireless\":" bool($5) "}"
			next
		}
		# port no, MAC, is local?, ageing timer
		$1 ~ /^[0-9]+$/ && $3 == "no" && ($1 in name) {
			fdb = fdb (fdb == "" ? "" : ",") "{\"mac\":\"" $2 "\",\"port\":\"" name[$1] "\"}"
		}
		END { printf "{\"mac\":\"%s\",\"ports\":{%s},\"fdb\":[%s]}\n", mac, ports, fdb }
	'
	;;
*)
	exit 1
	;;
esac
