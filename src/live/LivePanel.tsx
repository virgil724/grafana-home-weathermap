// Added in the Home Weathermap fork (2026). See NOTICE.
//
// Wraps the upstream panel: reads the Wi-Fi devices from a query, merges them
// into the saved map for drawing, and makes sure they are never saved.
//
// State that depends on the previous data (the last good device list, the
// devices fading out) is adjusted during render with setState, React's pattern
// for state derived from changing props: React re-renders before anything is
// painted, so no frame is ever drawn with a device missing.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { LiveSettings, SimpleOptions } from '../types';
import { LoadingState, PanelData, PanelProps } from '@grafana/data';
import { locationService } from '@grafana/runtime';
import { useTheme2 } from '@grafana/ui';
import { WeathermapPanel } from '../WeathermapPanel';
import { DeviceStatus, deviceItems, heartbeatAge, mergeDevices, parseDevices, stripDevices } from './mergeDevices';
import { Drawn, GraphRow, graphItems, mergeGraph, parseGraph } from './mergeGraph';
import { FlowRow, flowItems, parseFlow } from './flowGraph';

// Device rows (mode 'devices'), graph rows (mode 'graph') or edges (mode 'flow'): all carry a status.
type Row = { status: DeviceStatus };
type Shown = Drawn;
type Items = Map<string, Shown>;

const NO_ITEMS: Items = new Map();
const NO_DEVICES: Row[] = [];

export interface DeviceState {
  // The data this state was worked out from.
  data: PanelData | null;
  lastGood: Row[] | null;
  shown: Row[];
  noData: boolean;
}

export const NO_DEVICE_STATE: DeviceState = { data: null, lastGood: null, shown: NO_DEVICES, noData: false };

/**
 * The devices to draw after new data arrives. A failed, stale or untimed
 * device query keeps the last good list, marked unknown; while loading, the
 * map stays as it is.
 */
export function nextDevices(prev: DeviceState, data: PanelData, live: LiveSettings, ownRefIds: Set<string>): DeviceState {
  const parsed: Row[] | null =
    live.mode === 'graph'
      ? parseGraph(data.series, live.devicesRefId)
      : live.mode === 'flow'
        ? parseFlow(data.series, live.devicesRefId)
        : parseDevices(data.series, live.devicesRefId);
  if (data.state === LoadingState.Loading && parsed === null && prev.data) {
    return { ...prev, data };
  }
  // Measured against the end of the query's time range: when the data was asked for.
  const queriedAt = data.timeRange?.to?.valueOf();
  const age = !live.heartbeatRefId
    ? 0
    : typeof queriedAt === 'number' && Number.isFinite(queriedAt)
      ? heartbeatAge(data.series, live.heartbeatRefId, queriedAt)
      : null;
  const failed =
    data.state === LoadingState.Error ||
    data.error !== undefined ||
    (data.errors ?? []).some((e) => !e.refId || ownRefIds.has(e.refId));
  if (!failed && parsed !== null && age !== null && age <= live.heartbeatMaxAgeSec) {
    return { data, lastGood: parsed, shown: parsed, noData: false };
  }
  if (prev.lastGood) {
    return { data, lastGood: prev.lastGood, shown: prev.lastGood.map((d) => ({ ...d, status: 'unknown' })), noData: false };
  }
  return { data, lastGood: null, shown: NO_DEVICES, noData: true };
}

export const LivePanel: React.FC<PanelProps<SimpleOptions>> = (props) => {
  const { options, data, onOptionsChange } = props;
  const theme = useTheme2();
  const wm = options.weathermap;
  const live = wm?.settings?.live;
  const isEditMode = locationService.getSearch().has('editPanel');
  const on = Boolean(live?.enabled) && !isEditMode && Boolean(wm);

  // The panel only gets the traffic frames; the device and heartbeat frames are ours.
  const ownRefIds = useMemo(
    () => new Set(on && live ? [live.devicesRefId, live.heartbeatRefId].filter(Boolean) : []),
    [on, live]
  );
  const panelData: PanelData = useMemo(
    () => (ownRefIds.size ? { ...data, series: data.series.filter((f) => !ownRefIds.has(f.refId ?? '')) } : data),
    [data, ownRefIds]
  );

  const [deviceState, setDeviceState] = useState<DeviceState>(NO_DEVICE_STATE);
  let current = deviceState;
  if (on && live && deviceState.data !== data) {
    current = nextDevices(deviceState, data, live, ownRefIds);
    setDeviceState(current);
  }
  const devices = on ? current.shown : NO_DEVICES;

  const signature = JSON.stringify(devices);
  const items = useMemo(
    () =>
      on && live && wm
        ? live.mode === 'graph'
          ? graphItems(live, devices as GraphRow[], theme)
          : live.mode === 'flow'
            ? flowItems(live, devices as FlowRow[], theme)
            : (deviceItems(wm, live, devices as Parameters<typeof deviceItems>[2], theme) as Items)
        : NO_ITEMS,
    // `devices` is a new array on every refresh; only a real change matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [on, live, wm, signature, theme]
  );

  // Devices that went away fade out; a timer takes each away when its fade ends.
  const fadeMs = Math.max(0, live?.fadeMs ?? 400);
  const [fade, setFade] = useState<{ items: Items; leaving: Map<string, Shown> }>({
    items: NO_ITEMS,
    leaving: new Map(),
  });
  let leavingMap = fade.leaving;
  if (fade.items !== items) {
    leavingMap = new Map(fade.leaving);
    if (fadeMs > 0) {
      for (const [id, shown] of fade.items) {
        if (!items.has(id)) {
          leavingMap.set(id, shown);
        }
      }
    }
    for (const id of items.keys()) {
      leavingMap.delete(id);
    }
    setFade({ items, leaving: leavingMap });
  }
  const leavingList = useMemo(() => [...leavingMap.values()], [leavingMap]);

  const timers = useRef(new Map<Shown, ReturnType<typeof setTimeout>>());
  useEffect(() => {
    for (const [id, shown] of fade.leaving) {
      if (!timers.current.has(shown)) {
        timers.current.set(
          shown,
          setTimeout(() => {
            timers.current.delete(shown);
            setFade((f) => {
              if (f.leaving.get(id) !== shown) {
                return f;
              }
              const leaving = new Map(f.leaving);
              leaving.delete(id);
              return { ...f, leaving };
            });
          }, fadeMs)
        );
      }
    }
  }, [fade.leaving, fadeMs]);
  useEffect(() => {
    const all = timers.current;
    return () => all.forEach((t) => clearTimeout(t));
  }, []);

  const merged = useMemo(
    () =>
      on && live && wm
        ? live.mode === 'graph' || live.mode === 'flow'
          ? mergeGraph(wm, items, leavingList)
          : mergeDevices(wm, live, items as Parameters<typeof mergeDevices>[2], leavingList as Parameters<typeof mergeDevices>[3])
        : wm,
    [on, live, wm, items, leavingList]
  );
  const panelOptions = useMemo(
    () => (merged === wm ? options : { ...options, weathermap: merged }),
    [merged, wm, options]
  );

  // Whatever the panel wants to save, the devices are taken out first.
  const save = useMemo(
    () =>
      on && wm
        ? (o: SimpleOptions) =>
            onOptionsChange({ ...o, weathermap: o.weathermap ? stripDevices(o.weathermap, wm) : o.weathermap })
        : onOptionsChange,
    [on, wm, onOptionsChange]
  );

  return (
    <div style={{ position: 'relative', width: '100%', height: '100%' }}>
      <WeathermapPanel {...props} options={panelOptions} data={panelData} onOptionsChange={save} />
      {on && current.noData && (
        <div
          data-testid="live-no-data"
          style={{
            position: 'absolute',
            top: 8,
            left: '50%',
            transform: 'translateX(-50%)',
            padding: '4px 10px',
            borderRadius: 4,
            background: theme.colors.background.secondary,
            color: theme.colors.text.secondary,
            fontSize: theme.typography.bodySmall.fontSize,
            pointerEvents: 'none',
          }}
        >
          {live?.noDataText ?? 'Device list unavailable'}
        </div>
      )}
    </div>
  );
};
