// Added in the Home Weathermap fork (2026). See NOTICE.
import { FieldType, toDataFrame } from '@grafana/data';
import { Anchor } from '../types';
import { theme } from '../testData';
import { devicesFrame, liveMap } from './testLive';
import {
  LiveDevice,
  deviceItems,
  deviceNodeId,
  heartbeatAge,
  mergeDevices,
  parseDevices,
  stripDevices,
} from './mergeDevices';

const dev = (mac: string, ap: string, slot: number, status: LiveDevice['status'] = 'online'): LiveDevice => ({
  mac,
  label: `d${mac}`,
  ap,
  slot,
  status,
});

describe('parseDevices', () => {
  test('no frame is not the same as no devices', () => {
    expect(parseDevices([], 'devices')).toBeNull();
    expect(parseDevices([devicesFrame([])], 'devices')).toEqual([]);
  });

  test('reads rows and skips bad ones', () => {
    const f = devicesFrame([
      { mac: 'AA:01', label: 'Phone', ap: 'r1', slot: '0', status: 'online', icon: 'pda' },
      { mac: 'aa:01', label: 'Again', ap: 'r1', slot: '1', status: 'online' },
      { mac: '', label: 'No mac', ap: 'r1', slot: '1', status: 'online' },
      { mac: 'aa:02', label: 'Bad status', ap: 'r1', slot: '1', status: 'weird' },
      { mac: 'aa:03', label: 'Bad slot', ap: 'r1', slot: 'x', status: 'online' },
      { mac: 'aa:04', label: '', ap: 'r1', slot: '-1', status: 'offline' },
    ]);
    expect(parseDevices([f], 'devices')).toEqual([
      { mac: 'aa:01', label: 'Phone', ap: 'r1', slot: 0, status: 'online', icon: 'pda' },
      { mac: 'aa:04', label: 'aa:04', ap: 'r1', slot: -1, status: 'offline', icon: undefined },
    ]);
  });
});

test('heartbeatAge reads the latest number, or null', () => {
  const hb = toDataFrame({
    refId: 'heartbeat',
    fields: [
      { name: 'Time', type: FieldType.time, values: [1] },
      { name: 'Value', type: FieldType.number, values: [100] },
    ],
  });
  expect(heartbeatAge([hb], 'heartbeat', 130_000)).toBe(30);
  expect(heartbeatAge([], 'heartbeat', 130_000)).toBeNull();
});

describe('deviceItems and mergeDevices', () => {
  test('devices get their place, a fixed anchor place and their own traffic names', () => {
    const { wm, ap, live } = liveMap();
    const items = deviceItems(wm, live, [dev('aa:01', ap, 1)], theme);
    const { node, link } = [...items.values()][0];
    expect(node.position).toEqual([200, 400]);
    expect(node.liveDevice).toBe(true);
    expect(link.sides.A.anchor).toBe(Anchor.Bottom);
    expect(link.sides.A.query).toBe(`${ap}-dev-aa01|A`);
    expect(link.sides.Z.query).toBe(`${ap}-dev-aa01|Z`);
    const merged = mergeDevices(wm, live, items, []);
    const apNode = merged.nodes.find((n) => n.id === ap)!;
    const before = wm.nodes.find((n) => n.id === ap)!.anchors[Anchor.Bottom].numLinks;
    // Every place is reserved, not only the used one.
    expect(apNode.anchors[Anchor.Bottom].numLinks).toBe(before + 3);
    expect(link.sides.A.anchorIndex).toBe(before + 1);
  });

  test('offline and unknown devices are marked and get no traffic', () => {
    const { wm, ap, live } = liveMap();
    const items = deviceItems(wm, live, [dev('aa:01', ap, 0, 'offline'), dev('aa:02', ap, 1, 'unknown')], theme);
    const shown = [...items.values()];
    expect(shown.map((s) => s.node.label)).toEqual(['daa:01（off）', 'daa:02（unread）']);
    expect(shown.every((s) => s.link.sides.A.query === undefined && s.link.sides.Z.query === undefined)).toBe(true);
  });

  test('devices that do not fit share the last place', () => {
    const { wm, ap, live } = liveMap();
    const items = deviceItems(
      wm,
      live,
      [dev('aa:01', ap, 0), dev('aa:02', ap, 1), dev('aa:03', ap, 2), dev('aa:04', ap, -1)],
      theme
    );
    const shown = [...items.values()].map((s) => [s.node.label, s.node.position]);
    expect(shown).toEqual([
      ['daa:01', [100, 400]],
      ['daa:02', [200, 400]],
      ['+2', [300, 400]],
    ]);
    expect([...items.values()][2].link.sides.A.query).toBe(`${ap}-more-${ap}|A`);
  });

  test('devices of an AP that is not on the map are left out', () => {
    const { wm, live } = liveMap();
    expect(deviceItems(wm, live, [dev('aa:01', 'nowhere', 0)], theme).size).toBe(0);
  });

  test('a move gets a new node id, so it fades out and in', () => {
    expect(deviceNodeId(dev('aa:01', 'r1', 0))).not.toEqual(deviceNodeId(dev('aa:01', 'r2', 0)));
    expect(deviceNodeId(dev('aa:01', 'r1', 0))).not.toEqual(deviceNodeId(dev('aa:01', 'r1', 1)));
  });

  test('leaving items fade without traffic, unless they are back', () => {
    const { wm, ap, live } = liveMap();
    const before = deviceItems(wm, live, [dev('aa:01', ap, 0)], theme);
    const gone = mergeDevices(wm, live, new Map(), [...before.values()]);
    const node = gone.nodes.find((n) => n.liveDevice)!;
    const link = gone.links.find((l) => l.liveDevice)!;
    expect(node.liveFx).toBe('leaving');
    expect(link.sides.A.query).toBeUndefined();
    const back = mergeDevices(wm, live, before, [...before.values()]);
    expect(back.nodes.filter((n) => n.liveDevice)).toHaveLength(1);
    expect(back.nodes.find((n) => n.liveDevice)!.liveFx).toBeUndefined();
  });

  test('the saved map is never changed', () => {
    const { wm, ap, live } = liveMap();
    const copy = JSON.stringify(wm);
    mergeDevices(wm, live, deviceItems(wm, live, [dev('aa:01', ap, 0)], theme), []);
    expect(JSON.stringify(wm)).toBe(copy);
  });
});

test('stripDevices drops the devices and the reserved places, and keeps other edits', () => {
  const { wm, ap, live } = liveMap();
  const merged = mergeDevices(wm, live, deviceItems(wm, live, [dev('aa:01', ap, 0)], theme), []);
  merged.nodes[1] = { ...merged.nodes[1], label: 'renamed' };
  const saved = stripDevices(merged, wm);
  expect(saved.nodes.some((n) => n.liveDevice)).toBe(false);
  expect(saved.links.some((l) => l.liveDevice)).toBe(false);
  expect(saved.nodes.find((n) => n.id === ap)!.anchors).toEqual(wm.nodes.find((n) => n.id === ap)!.anchors);
  expect(saved.nodes[1].label).toBe('renamed');
  expect(saved.nodes).toHaveLength(wm.nodes.length);
  expect(saved.links).toHaveLength(wm.links.length);
});
