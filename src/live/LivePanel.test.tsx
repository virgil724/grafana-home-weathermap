// Added in the Home Weathermap fork (2026). See NOTICE.
import React from 'react';
import { dateTime, FieldType, LoadingState, PanelProps, toDataFrame } from '@grafana/data';
import { act, render, screen } from '@testing-library/react';
import { SimpleOptions } from '../types';
import { devicesFrame, liveMap } from './testLive';

let inner: PanelProps<SimpleOptions> | undefined;
jest.mock('../WeathermapPanel', () => ({
  WeathermapPanel: (p: PanelProps<SimpleOptions>) => {
    inner = p;
    return null;
  },
}));
// Imported after the mock on purpose.
import { LivePanel } from './LivePanel';

const NOW = 1_800_000_000_000;

function heartbeat(secondsAgo: number) {
  return toDataFrame({
    refId: 'heartbeat',
    fields: [
      { name: 'Time', type: FieldType.time, values: [NOW] },
      { name: 'Value', type: FieldType.number, values: [NOW / 1000 - secondsAgo] },
    ],
  });
}

const traffic = toDataFrame({
  refId: 'A',
  fields: [
    { name: 'Time', type: FieldType.time, values: [NOW] },
    { name: 'Value', type: FieldType.number, values: [5], config: { displayNameFromDS: 'x|A' } },
  ],
});

function props(series: any[], state = LoadingState.Done, onOptionsChange = jest.fn()) {
  const { wm, ap } = liveMap();
  const p = {
    id: 1,
    data: { state, series, timeRange: { from: dateTime(NOW - 900_000), to: dateTime(NOW), raw: {} } as any },
    options: { weathermap: wm },
    onOptionsChange,
    width: 800,
    height: 600,
  } as unknown as PanelProps<SimpleOptions>;
  return { p, ap, wm };
}

const live = () => inner!.options.weathermap.nodes.filter((n) => n.liveDevice);

beforeEach(() => {
  inner = undefined;
  jest.useFakeTimers({ now: NOW });
});
afterEach(() => jest.useRealTimers());

test('devices are drawn and their frames are not passed on', () => {
  const { p, ap } = props([]);
  p.data.series = [traffic, heartbeat(5), devicesFrame([{ mac: 'aa:01', label: 'Phone', ap, slot: '0', status: 'online' }])];
  render(<LivePanel {...p} />);
  expect(live().map((n) => n.label)).toEqual(['Phone']);
  expect(inner!.data.series.map((f) => f.refId)).toEqual(['A']);
});

test('nothing the panel saves contains a device', () => {
  const save = jest.fn();
  const { p, ap, wm } = props([], LoadingState.Done, save);
  p.data.series = [heartbeat(5), devicesFrame([{ mac: 'aa:01', label: 'Phone', ap, slot: '0', status: 'online' }])];
  render(<LivePanel {...p} />);
  inner!.onOptionsChange(inner!.options);
  const saved = save.mock.calls[0][0].weathermap;
  expect(saved.nodes.some((n: any) => n.liveDevice)).toBe(false);
  expect(saved.links.some((l: any) => l.liveDevice)).toBe(false);
  expect(saved.nodes.map((n: any) => n.anchors)).toEqual(wm.nodes.map((n) => n.anchors));
});

test('a stale heartbeat keeps the last devices, marked unknown', () => {
  const { p, ap } = props([]);
  const rows = devicesFrame([{ mac: 'aa:01', label: 'Phone', ap, slot: '0', status: 'online' }]);
  p.data.series = [heartbeat(5), rows];
  const r = render(<LivePanel {...p} />);
  r.rerender(<LivePanel {...p} data={{ ...p.data, series: [heartbeat(300), rows] }} />);
  expect(live().map((n) => n.label)).toEqual(['Phone（unread）']);
  // The device query failing altogether: still kept.
  r.rerender(<LivePanel {...p} data={{ ...p.data, state: LoadingState.Error, series: [] }} />);
  expect(live().map((n) => n.label)).toEqual(['Phone（unread）']);
  expect(screen.queryByTestId('live-no-data')).toBeNull();
});

test('a fresh empty list removes the devices, with a fade', () => {
  const { p, ap } = props([]);
  p.data.series = [heartbeat(5), devicesFrame([{ mac: 'aa:01', label: 'Phone', ap, slot: '0', status: 'online' }])];
  const r = render(<LivePanel {...p} />);
  r.rerender(<LivePanel {...p} data={{ ...p.data, series: [heartbeat(1), devicesFrame([])] }} />);
  expect(live().map((n) => [n.label, n.liveFx])).toEqual([['Phone', 'leaving']]);
  act(() => {
    jest.advanceTimersByTime(500);
  });
  expect(live()).toHaveLength(0);
});

test('while loading, the map stays as it is', () => {
  const { p, ap } = props([]);
  p.data.series = [heartbeat(5), devicesFrame([{ mac: 'aa:01', label: 'Phone', ap, slot: '0', status: 'online' }])];
  const r = render(<LivePanel {...p} />);
  r.rerender(<LivePanel {...p} data={{ ...p.data, state: LoadingState.Loading, series: [] }} />);
  expect(live().map((n) => n.label)).toEqual(['Phone']);
});

test('no device data yet: only the saved map, and a note', () => {
  const { p, wm } = props([]);
  p.data.series = [traffic];
  render(<LivePanel {...p} />);
  expect(inner!.options.weathermap.nodes).toHaveLength(wm.nodes.length);
  expect(screen.getByTestId('live-no-data')).toBeTruthy();
});

test('a heartbeat without a query time is not trusted', () => {
  const { p, ap } = props([]);
  p.data = { ...p.data, timeRange: undefined as any };
  p.data.series = [heartbeat(5), devicesFrame([{ mac: 'aa:01', label: 'Phone', ap, slot: '0', status: 'online' }])];
  render(<LivePanel {...p} />);
  expect(live()).toHaveLength(0);
  expect(screen.getByTestId('live-no-data')).toBeTruthy();
});

test('without live settings the panel gets the props unchanged', () => {
  const { p } = props([traffic]);
  delete p.options.weathermap.settings.live;
  render(<LivePanel {...p} />);
  expect(inner!.options).toBe(p.options);
  expect(inner!.data).toBe(p.data);
});

test('graph mode: the whole map comes from the query, and a failure keeps it, marked unknown', () => {
  const { p, wm } = props([]);
  const graphWm = { ...wm, nodes: [], links: [], settings: { ...wm.settings, live: { ...wm.settings.live!, mode: 'graph' as const } } };
  p.options = { weathermap: graphWm };
  const cols = ['id', 'parent', 'label', 'status', 'x', 'y', 'a_anchor', 'z_anchor', 'a_index', 'link'];
  const rows = [
    ['ont@0,0', '', 'ONT', 'online', '0', '0', '', '', '0', ''],
    ['r@150,0', 'ont@0,0', 'Router', 'online', '150', '0', '4', '3', '0', 'g:r'],
  ];
  const frame = toDataFrame({
    refId: 'devices',
    fields: [
      { name: 'Time', type: FieldType.time, values: rows.map(() => NOW) },
      ...cols.map((c, i) => ({ name: c, type: FieldType.string, values: rows.map((r) => r[i]) })),
      { name: 'Value', type: FieldType.number, values: rows.map(() => 1) },
    ],
  });
  p.data.series = [traffic, heartbeat(5), frame];
  const r = render(<LivePanel {...p} />);
  expect(live().map((n) => n.label)).toEqual(['ONT', 'Router']);
  expect(inner!.options.weathermap.links.map((l) => l.sides.A.query)).toEqual(['g:r|A']);
  r.rerender(<LivePanel {...p} data={{ ...p.data, state: LoadingState.Error, series: [] }} />);
  expect(live().map((n) => n.label)).toEqual(['ONT（unread）', 'Router（unread）']);
  expect(inner!.options.weathermap.links.map((l) => l.sides.A.query)).toEqual([undefined]);
});
