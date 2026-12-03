-- homemap: switch chip byte counters, the bridge MAC table and per-station Wi-Fi bytes for the home network map.
-- Read-only. Installed as /usr/lib/lua/prometheus-collectors/homemap.lua on the OpenWrt APs.
--
-- Why not the stock collectors: the ethtool collector truncates the 64-bit chip counters to
-- 32 bits (RxGoodByte 142412716584 came out as 678807219), and wifi_stations prints no bytes
-- on this firmware (the iwinfo Lua binding has none). Chip counters come from the reviewed
-- counters script (/usr/libexec/homemap/counters) (ethtool -S, as decimal strings); station bytes from ubus iwinfo.
local ubus = require "ubus"

local function chip()
  local rx = metric("homemap_chip_receive_bytes_total", "counter")
  local tx = metric("homemap_chip_transmit_bytes_total", "counter")
  local f = io.popen("/usr/libexec/homemap/counters call counters </dev/null 2>/dev/null")
  if not f then
    return
  end
  local out = f:read("*a") or ""
  f:close()
  for dev, r, t in out:gmatch('"([%w%._%-]+)":{"rx":"(%d+)","tx":"(%d+)"}') do
    rx({ device = dev }, r)
    tx({ device = dev }, t)
  end
end

-- Where the bridge learned each MAC (br-lan, from the counters script's `get`), and the AP's own MAC.
local function fdb()
  local m_fdb = metric("homemap_fdb_info", "gauge")
  local m_self = metric("homemap_bridge_mac_info", "gauge")
  local f = io.popen("/usr/libexec/homemap/counters call get </dev/null 2>/dev/null")
  if not f then
    return
  end
  local out = f:read("*a") or ""
  f:close()
  -- Every interface's MAC is the AP's own (the Wi-Fi ones send as themselves).
  local selves = {}
  local self = out:match('^{"mac":"([%x:]+)"')
  if self then
    selves[string.lower(self)] = true
  end
  local a = io.popen("cat /sys/class/net/*/address 2>/dev/null")
  if a then
    for m in (a:read("*a") or ""):gmatch("([%x:]+)") do
      if #m == 17 and m ~= "00:00:00:00:00:00" then
        selves[string.lower(m)] = true
      end
    end
    a:close()
  end
  for m in pairs(selves) do
    m_self({ mac = m }, 1)
  end
  local wireless = {}
  for name, w in out:gmatch('"([%w%._%-]+)":{"carrier":%a+,"wireless":(%a+)}') do
    wireless[name] = (w == "true") and "1" or "0"
  end
  for mac, port in out:gmatch('{"mac":"([%x:]+)","port":"([%w%._%-]+)"}') do
    m_fdb({ port = port, mac = string.lower(mac), wireless = wireless[port] or "0" }, 1)
  end
end

local function num(v)
  if type(v) == "number" then
    return string.format("%.0f", v)
  end
  return nil
end

local function stations()
  local u = ubus.connect()
  if not u then
    return
  end
  local m_rx = metric("homemap_station_receive_bytes_total", "counter")
  local m_tx = metric("homemap_station_transmit_bytes_total", "counter")
  local m_sig = metric("homemap_station_signal_dbm", "gauge")
  local m_ina = metric("homemap_station_inactive_milliseconds", "gauge")
  local status = u:call("network.wireless", "status", {}) or {}
  for _, radio in pairs(status) do
    local band = (radio.config and radio.config.band) or ""
    for _, intf in ipairs(radio.interfaces or {}) do
      local ifname = intf.ifname
      if ifname then
        local res = u:call("iwinfo", "assoclist", { device = ifname })
        for _, s in ipairs((res and res.results) or {}) do
          local l = { ifname = ifname, band = band, mac = string.lower(s.mac or "") }
          -- rx: what the AP received from the station (its upload); tx: what the AP sent to it.
          m_rx(l, num(s.rx and s.rx.bytes))
          m_tx(l, num(s.tx and s.tx.bytes))
          m_sig(l, num(s.signal))
          m_ina(l, num(s.inactive))
        end
      end
    end
  end
  u:close()
end

-- Direct neighbours that speak LLDP (when lldpd is installed): who is on each port. The exporter
-- does not escape label values and these come off the wire, so only plain characters are kept.
local function clean(s)
  return ((s or ""):gsub("[^%w%._:/@ %-]", "")):sub(1, 64)
end

local function lldp()
  local f = io.popen("lldpcli -f keyvalue show neighbors 2>/dev/null")
  if not f then
    return
  end
  local out = f:read("*a") or ""
  f:close()
  local m = metric("homemap_lldp_neighbor_info", "gauge")
  local cur
  local function emit()
    if cur and (cur.chassis ~= "" or cur.name ~= "") then
      m({ port = cur.port, chassis = cur.chassis, name = cur.name, remote_port = cur.rport }, 1)
    end
  end
  for line in out:gmatch("[^\n]+") do
    -- lldp.<port>.<key>=<value>; a port name may hold dots, the keys we use are fixed.
    local port = line:match("^lldp%.(.+)%.via=")
    if port then
      emit()
      cur = { port = clean(port), chassis = "", name = "", rport = "" }
    elseif cur then
      local key, val = line:match("^lldp%..+%.(chassis%.[%w]+)=(.*)$")
      if not key then
        key, val = line:match("^lldp%..+%.(port%.[%w]+)=(.*)$")
      end
      if key == "chassis.mac" then
        cur.chassis = string.lower(clean(val))
      elseif key == "chassis.name" then
        cur.name = clean(val)
      elseif key == "port.ifname" or key == "port.local" then
        cur.rport = clean(val)  -- a port ID that is a MAC names no port: left out
      end
    end
  end
  emit()
end

local function scrape()
  chip()
  fdb()
  stations()
  lldp()
end

return { scrape = scrape }
