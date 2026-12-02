-- homemap: switch chip byte counters and per-station Wi-Fi bytes for the home network map.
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

local function scrape()
  chip()
  stations()
end

return { scrape = scrape }
