// Added in the Home Weathermap fork (2026). See NOTICE.
import { FieldType, toDataFrame } from '@grafana/data';
import { Anchor } from '../types';
import { theme } from '../testData';
import { liveMap } from './testLive';
import { graphItems, mergeGraph, parseGraph } from './mergeGraph';
import { stripDevices } from './mergeDevices';

const COLS = ['id', 'parent', 'label', 'icon', 'status', 'x', 'y', 'a_anchor', 'z_anchor', 'a_index', 'port_parent', 'port_self', 'link', 'via'];

function graphFrame(rows: Array<Partial<Record<string, string>>>) {
  return toDataFrame({
    refId: 'devices',
    fields: [
      { name: 'Time', type: FieldType.time, values: rows.map(() => 1000) },
      ...COLS.map((c) => ({ name: c, type: FieldType.string, values: rows.map((r) => r[c] ?? '') })),
      { name: 'Value', type: FieldType.number, values: rows.map(() => 1) },
    ],
  });
}

const ROOT = { id: 'ont@110,130', parent: '', label: 'ONT', status: 'online', x: '110', y: '130', a_index: '0' };
const ROUTER = {
  id: 'r6900@260,130', parent: 'ont@110,130', label: 'R6900', status: 'online', x: '260', y: '130',
  a_anchor: String(Anchor.Right), z_anchor: String(Anchor.Left), a_index: '0', port_self: 'W', link: 'g:r6900',
};
const DEV = (n: number, status = 'online', extra: Record<string, string> = {}) => ({
  id: `dev:${n}@${260 + n * 150},360`, parent: 'r6900@260,130', label: `d${n}`, status, x: String(260 + n * 150), y: '360',
  a_anchor: String(Anchor.Bottom), z_anchor: String(Anchor.Top), a_index: String(n), port_parent: `L${n}`, link: `g:dev:${n}`,
  ...extra,
});

describe('parseGraph', () => {
  test('no frame is not the same as an empty graph', () => {
    expect(parseGraph([], 'devices')).toBeNull();
    expect(parseGraph([graphFrame([])], 'devices')).toEqual([]);
  });

  test('parents come first; orphans, bad rows and repeats are dropped', () => {
    const rows = parseGraph(
      [
        graphFrame([
          DEV(1),
          ROUTER,
          ROOT,
          { ...DEV(2), parent: 'gone@0,0' },
          { ...DEV(3), status: 'weird' },
          { ...DEV(4), x: 'x' },
          { ...DEV(5), a_anchor: '' },
          { ...DEV(1), label: 'again' },
        ]),
      ],
      'devices'
    )!;
    expect(rows.map((r) => r.id)).toEqual(['ont@110,130', 'r6900@260,130', 'dev:1@410,360']);
    expect(rows[2]).toMatchObject({ aAnchor: Anchor.Bottom, zAnchor: Anchor.Top, aIndex: 1, portParent: 'L1', link: 'g:dev:1' });
    expect(rows[0].aAnchor).toBeUndefined();
  });
});

describe('graphItems', () => {
  const { live } = liveMap();
  const rows = parseGraph([graphFrame([ROOT, ROUTER, DEV(1), DEV(2, 'offline')])], 'devices')!;
  const items = graphItems(live, rows, theme);

  test('links to parents, with ports, places and queries', () => {
    expect(items.get('ont@110,130')!.link).toBeUndefined();
    const l = items.get('dev:1@410,360')!.link!;
    expect(l.nodes.map((n) => n.id)).toEqual(['r6900@260,130', 'dev:1@410,360']);
    // Downward: the parent's port is written at the child's end.
    expect(l.sides.A).toMatchObject({ anchor: Anchor.Bottom, anchorIndex: 0, portLabel: '', query: 'g:dev:1|A' });
    expect(l.sides.Z).toMatchObject({ anchor: Anchor.Top, portLabel: 'L1', portLabelUpright: true, query: 'g:dev:1|Z' });
    expect(items.get('r6900@260,130')!.link!.sides.Z.portLabel).toBe('W');
  });

  test('anchors count their links', () => {
    const r = items.get('r6900@260,130')!.node;
    // Links down share one point: the bus starts there.
    expect(r.anchors[Anchor.Bottom].numLinks).toBe(1);
    expect(r.anchors[Anchor.Left].numLinks).toBe(1);
    expect(items.get('ont@110,130')!.node.anchors[Anchor.Right].numLinks).toBe(1);
  });

  test('a bus link bends where the collector says, with its labels on the last piece', () => {
    const bent = parseGraph(
      [graphFrame([ROOT, ROUTER, { ...DEV(1), via: '260,210;410,210' }, { ...DEV(2), via: '1,x' }])],
      'devices'
    )!;
    expect(bent[2].via).toEqual([{ x: 260, y: 210 }, { x: 410, y: 210 }]);
    expect(bent[3].via).toEqual([]); // malformed: straight
    const l = graphItems(live, bent, theme).get('dev:1@410,360')!.link!;
    expect(l.waypoints).toEqual([{ x: 260, y: 210 }, { x: 410, y: 210 }]);
    // Path 260,165 -> 260,210 -> 410,210 -> 410,325: 45 + 150 + 115 = 310; drop 115.
    expect(l.sides.A.labelOffset).toBeCloseTo((200 * (310 - 115 * 0.78)) / 310);
    expect(l.sides.Z.labelOffset).toBeCloseTo((200 * 115 * 0.42) / 310);
  });

  test('a node that is not online shows why and gets no traffic', () => {
    const it = items.get('dev:2@560,360')!;
    expect(it.node.label).toBe('d2（off）');
    expect(it.link!.sides.A.query).toBeUndefined();
  });

  test('merged and stripped: nothing of the graph is ever saved', () => {
    const { wm } = liveMap();
    const empty = { ...wm, nodes: [], links: [] };
    const merged = mergeGraph(empty, items, []);
    expect(merged.nodes).toHaveLength(4);
    expect(merged.links).toHaveLength(3);
    expect(stripDevices(merged, empty)).toMatchObject({ nodes: [], links: [] });
    // The canvas fits the farthest node (x 560, y 360) plus the margin.
    expect(merged.settings.panel.panelSize).toEqual({ width: 690, height: 490 });
  });

  test('leaving items fade with no traffic', () => {
    const { wm } = liveMap();
    const empty = { ...wm, nodes: [], links: [] };
    const gone = items.get('dev:1@410,360')!;
    const rest = new Map([...items].filter(([k]) => k !== 'dev:1@410,360'));
    const merged = mergeGraph(empty, rest, [gone]);
    const n = merged.nodes.find((x) => x.id === 'dev:1@410,360')!;
    const l = merged.links.find((x) => x.id === 'dev:1@410,360~link')!;
    expect(n.liveFx).toBe('leaving');
    expect(l.sides.A.query).toBeUndefined();
  });
});
