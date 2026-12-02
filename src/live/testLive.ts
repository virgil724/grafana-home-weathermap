// Added in the Home Weathermap fork (2026). See NOTICE.
// Shared test helpers for the live-device tests.
import { FieldType, toDataFrame } from '@grafana/data';
import { Anchor, LiveSettings, Weathermap } from '../types';
import { getData, theme } from '../testData';
import { handleVersionedStateUpdates } from '../utils';

export function liveMap(): { wm: Weathermap; ap: string; live: LiveSettings } {
  const wm = handleVersionedStateUpdates(getData(theme), theme);
  const ap = wm.nodes[0].id;
  const live: LiveSettings = {
    enabled: true,
    devicesRefId: 'devices',
    heartbeatRefId: 'heartbeat',
    heartbeatMaxAgeSec: 30,
    slots: { [ap]: [[100, 400], [200, 400], [300, 400]] },
    apAnchor: Anchor.Bottom,
    deviceAnchor: Anchor.Top,
    statusText: { offline: 'off', unknown: 'unread' },
    moreLabel: '+{n}',
    iconBase: 'public/plugins/virgil-homeweathermap-panel/icons/',
  };
  wm.settings.live = live;
  return { wm, ap, live };
}

export function devicesFrame(rows: Array<Partial<Record<string, string>>>) {
  const cols = ['mac', 'label', 'ap', 'slot', 'status', 'icon'];
  return toDataFrame({
    refId: 'devices',
    fields: [
      { name: 'Time', type: FieldType.time, values: rows.map(() => 1000) },
      ...cols.map((c) => ({ name: c, type: FieldType.string, values: rows.map((r) => r[c] ?? '') })),
      { name: 'Value', type: FieldType.number, values: rows.map(() => 1) },
    ],
  });
}
