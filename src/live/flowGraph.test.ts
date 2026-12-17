// Added in the Home Weathermap fork (2026). See NOTICE.
import { FieldType, toDataFrame } from '@grafana/data';
import { Anchor, FlowSettings } from '../types';
import { theme } from '../testData';
import { liveMap } from './testLive';
import { flowItems, flowLabel, layoutFlow, mergePairs, parseFlow } from './flowGraph';
import { mergeGraph } from './mergeGraph';
import { resolveNodeChain } from '../utils';

function edgeFrame(edges: Array<[string, string, number]>) {
  return toDataFrame({
    refId: 'edges',
    fields: [
      { name: 'Time', type: FieldType.time, values: edges.map(() => 1000) },
      { name: 'client', type: FieldType.string, values: edges.map((e) => e[0]) },
      { name: 'server', type: FieldType.string, values: edges.map((e) => e[1]) },
      { name: 'Value #edges', type: FieldType.number, values: edges.map((e) => e[2]) },
    ],
  });
}

const FLOW: FlowSettings = { columns: [['cloudflared/.*|traefik/servicelb', 1], ['traefik/traefik', 2]] };

// The homelab's map on 2026-12-17, trimmed.
const EDGES: Array<[string, string, number]> = [
  ['internet', 'cloudflared/cloudflared-home', 10000],
  ['cloudflared/cloudflared-home', 'internet', 12000],
  ['cloudflared/cloudflared-home', 'traefik/traefik', 600],
  ['lan-88', 'traefik/servicelb', 4400],
  ['traefik/servicelb', 'traefik/traefik', 1500],
  ['traefik/traefik', 'ghost/ghost', 700],
  ['ghost/ghost', 'ghost/mysql', 7000],
  ['ghost/ghost', 'internet', 750],
  ['immich/immich-server', 'immich/redis', 42000],
  ['immich/redis', 'immich/immich-server', 25000],
  ['lan-1x', 'mediamtx/mediamtx', 11000000],
];

const cols = (edges: Array<[string, string, number]>, flow = FLOW) => {
  const l = layoutFlow(parseFlow([edgeFrame(edges)], 'edges')!, flow);
  return Object.fromEntries([...l.column].map(([id, c]) => [id, c]));
};

describe('parseFlow', () => {
  it('reads client, server and the number; null without a frame', () => {
    expect(parseFlow([], 'edges')).toBeNull();
    const rows = parseFlow([edgeFrame([['a/x', 'a/y', 5], ['a/x', 'a/x', 1]])], 'edges')!;
    expect(rows).toEqual([{ client: 'a/x', server: 'a/y', value: 5, status: 'online' }]);
  });
});

describe('mergePairs', () => {
  it('keeps one link per pair, the way most bytes go', () => {
    const rows = mergePairs(parseFlow([edgeFrame(EDGES)], 'edges')!);
    const redis = rows.filter((r) => r.client.includes('redis') || r.server.includes('redis'));
    expect(redis).toEqual([{ client: 'immich/immich-server', server: 'immich/redis', value: 67000, status: 'online' }]);
  });
});

describe('layoutFlow', () => {
  it('puts callers left, entry points and the proxy in their columns, data stores right of their callers', () => {
    const c = cols(EDGES);
    expect(c['internet@in']).toBe(0);
    expect(c['lan-1x@in']).toBe(0);
    expect(c['cloudflared/cloudflared-home']).toBe(1);
    expect(c['traefik/servicelb']).toBe(1);
    expect(c['traefik/traefik']).toBe(2);
    expect(c['ghost/ghost']).toBe(3);
    expect(c['mediamtx/mediamtx']).toBe(3);
    expect(c['immich/immich-server']).toBe(3);
    expect(c['ghost/mysql']).toBe(4);
    expect(c['immich/redis']).toBe(4);
    expect(c['internet@out']).toBe(5);
  });

  it('places a new service with no layout of its own', () => {
    const c = cols([...EDGES, ['traefik/traefik', 'new/app', 100], ['new/app', 'new/db', 100]]);
    expect(c['new/app']).toBe(3);
    expect(c['new/db']).toBe(4);
  });

  it('survives a cycle', () => {
    const c = cols([['a/a', 'b/b', 3], ['b/b', 'c/c', 2], ['c/c', 'a/a', 1]], {});
    expect(new Set(Object.values(c)).size).toBe(3);
    expect(Math.max(...Object.values(c))).toBe(2);
  });

  it('packs columns: no gap where nothing is pinned', () => {
    const c = cols([['lan-1x', 'm/m', 1]]);
    expect(c).toEqual({ 'lan-1x@in': 0, 'm/m': 1 });
  });
});

describe('flowLabel', () => {
  it('drops a namespace the workload repeats', () => {
    expect(flowLabel('immich/immich-server', {})).toBe('immich-server');
    expect(flowLabel('ghost/mysql', {})).toBe('ghost/mysql');
    expect(flowLabel('lan-1x', { outside: { 'lan-1x': { label: 'LAN 1.x' } } })).toBe('LAN 1.x');
  });
});

describe('flowItems', () => {
  it('draws boxes and links with both directions of traffic', () => {
    const { wm, live: base } = liveMap();
    const live = { ...base, mode: 'flow' as const, iconBase: 'icons/' };
    live.flow = { ...FLOW, icons: [['.*/redis', 'databases/redis']], outsideBorder: '#B877D9' };
    const items = flowItems(live, parseFlow([edgeFrame(EDGES)], 'edges')!, theme);
    const redis = items.get('immich/redis')!.node!;
    expect(redis.nodeIcon?.src).toBe('icons/databases/redis.svg');
    expect(redis.anchors[Anchor.Left].numLinks).toBe(1);
    expect(items.get('internet@in')!.node!.colors.border).toBe('#B877D9');
    const link = items.get('immich/immich-server->immich/redis')!.link!;
    expect(link.sides.A.query).toBe('immich/immich-server|immich/redis');
    expect(link.sides.Z.query).toBe('immich/redis|immich/immich-server');
    expect(link.sides.A.anchor).toBe(Anchor.Right);
    expect(link.sides.Z.anchor).toBe(Anchor.Left);
    const traefik = items.get('traefik/traefik')!.node!;
    expect(traefik.position[0]).toBeGreaterThan(items.get('traefik/servicelb')!.node!.position[0]);
    const merged = mergeGraph({ ...wm, nodes: [], links: [] }, items, []);
    expect(merged.nodes).toHaveLength([...items.values()].filter((i) => i.node).length);
    expect(merged.links).toHaveLength(9);
  });
});

describe('resolveNodeChain (click focus)', () => {
  it('keeps every caller up the chain and every dependency down it, nothing beside', () => {
    const { live } = liveMap();
    const items = flowItems({ ...live, mode: 'flow', flow: FLOW }, parseFlow([edgeFrame(EDGES)], 'edges')!, theme);
    const links = [...items.values()].flatMap((i) => (i.link ? [i.link] : []));
    const ghost = resolveNodeChain(links, 'ghost/ghost');
    expect([...ghost.nodes].sort()).toEqual([
      'cloudflared/cloudflared-home', 'ghost/ghost', 'ghost/mysql', 'internet@in', 'internet@out', 'lan-88@in',
      'traefik/servicelb', 'traefik/traefik',
    ]);
    expect(ghost.links.has('immich/immich-server->immich/redis')).toBe(false);
    expect(ghost.links.has('internet->cloudflared/cloudflared-home')).toBe(true);
    const redis = resolveNodeChain(links, 'immich/redis');
    expect([...redis.nodes].sort()).toEqual(['immich/immich-server', 'immich/redis']);
  });
});
