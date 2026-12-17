// Added in the Home Weathermap fork (2026). See NOTICE.
//
// A service map laid out from a query of who talks to whom (live.mode 'flow'),
// drawn left to right like Coroot's "flow" view: callers from outside in the
// first column, then each service one column right of the rightmost thing
// that calls it, and outside addresses that are called in the last column.
// The layout is worked out here, in the browser, on every change of the edge
// set, so a new service appears without anyone placing it.
//
// Pure functions, no React: LivePanel.tsx keeps the state.
import { DataFrame, GrafanaTheme2 } from '@grafana/data';
import { Anchor, FlowSettings, LiveSettings, Node } from '../types';
import { generateBasicLink, generateBasicNode } from '../utils';
import { DeviceStatus } from './mergeDevices';
import { Drawn } from './mergeGraph';

/** One row of the edge query: the caller, the called, and how much (any unit, for orientation). */
export interface FlowRow {
  client: string;
  server: string;
  value: number;
  status: DeviceStatus;
}

function text(frame: DataFrame, name: string): unknown[] | undefined {
  const f = frame.fields.find((x) => x.name === name || x.config?.displayNameFromDS === name);
  return f ? (Array.from(f.values as ArrayLike<unknown>) as unknown[]) : undefined;
}

/** The edge rows, or null when the query gave no frame (failed or missing). */
export function parseFlow(series: DataFrame[], refId: string): FlowRow[] | null {
  const frames = series.filter((f) => f.refId === refId);
  if (frames.length === 0) {
    return null;
  }
  const rows: FlowRow[] = [];
  for (const frame of frames) {
    const client = text(frame, 'client');
    const server = text(frame, 'server');
    const value = frame.fields.find((f) => f.type === 'number' && f.name !== 'Time');
    if (!client || !server) {
      continue;
    }
    const values = value ? Array.from(value.values as ArrayLike<unknown>) : [];
    for (let i = 0; i < frame.length; i++) {
      const c = String(client[i] ?? '').trim();
      const s = String(server[i] ?? '').trim();
      const v = Number(values[i] ?? 1);
      if (c && s && c !== s) {
        rows.push({ client: c, server: s, value: Number.isFinite(v) ? v : 1, status: 'online' });
      }
    }
  }
  return rows.sort((a, b) => a.client.localeCompare(b.client) || a.server.localeCompare(b.server));
}

/** Names without a '/' are outside addresses (internet, lan-1x); with one, namespace/workload. */
const outside = (name: string) => !name.includes('/');

/**
 * One link per pair of endpoints, oriented the way most of the bytes go (the
 * other orientation is usually a guess gone wrong); both directions are drawn
 * on it anyway.
 */
export function mergePairs(rows: FlowRow[], flow: FlowSettings = {}): FlowRow[] {
  const pairs = new Map<string, FlowRow[]>();
  for (const r of rows) {
    const key = [r.client, r.server].sort().join('\u0000');
    pairs.set(key, [...(pairs.get(key) ?? []), r]);
  }
  const out: FlowRow[] = [];
  for (const ways of pairs.values()) {
    let best = ways.reduce((a, b) => (b.value > a.value ? b : a));
    // An entry point (pinned to column 1) takes requests from outside, whichever way it connected.
    if (outside(best.server) && pinnedColumn(best.client, flow) === 1) {
      best = { ...best, client: best.server, server: best.client };
    }
    out.push({ ...best, value: ways.reduce((t, r) => t + r.value, 0) });
  }
  return out.sort((a, b) => a.client.localeCompare(b.client) || a.server.localeCompare(b.server));
}

export interface FlowLayout {
  /** Node id -> endpoint name. An outside address has one node per side it is on (`name@in`, `name@out`). */
  names: Map<string, string>;
  /** [from node, to node, client name, server name] */
  links: Array<[string, string, string, string]>;
  column: Map<string, number>;
  columns: string[][];
}

function pinnedColumn(name: string, flow: FlowSettings): number | undefined {
  for (const [pattern, col] of flow.columns ?? []) {
    try {
      if (new RegExp(`^(?:${pattern})$`).test(name)) {
        return col;
      }
    } catch {
      // A bad pattern pins nothing.
    }
  }
  return undefined;
}

/**
 * Columns by longest path from the callers, after dropping the edges that
 * close a cycle (found by depth-first search, like Coroot). Pinned services
 * (flow.columns, e.g. the entry points) keep their column, and the rest start
 * right of the last pinned column. Within a column the order comes from the
 * average row of the neighbours (barycentre sweeps), so links cross less.
 */
export function layoutFlow(rows: FlowRow[], flow: FlowSettings): FlowLayout {
  const names = new Map<string, string>();
  const nodeId = (name: string, side: 'in' | 'out') => {
    const id = outside(name) ? `${name}@${side}` : name;
    names.set(id, name);
    return id;
  };
  const links: FlowLayout['links'] = mergePairs(rows, flow).map((r) => [
    nodeId(r.client, 'in'),
    nodeId(r.server, 'out'),
    r.client,
    r.server,
  ]);
  const ids = [...names.keys()].sort();
  const pinned = new Map<string, number>();
  for (const id of ids) {
    const col = outside(names.get(id)!) ? undefined : pinnedColumn(names.get(id)!, flow);
    if (col !== undefined) {
      pinned.set(id, col);
    }
  }
  const firstFree = Math.max(0, ...pinned.values()) + 1;

  // Edges into a pinned node or out of the cluster do not push anything right.
  const out = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const [a, b] of links) {
    if (!b.endsWith('@out') && !pinned.has(b)) {
      out.get(a)!.push(b);
    }
  }
  // Drop back edges (depth-first from every node, in a fixed order).
  const state = new Map<string, 1 | 2>();
  const forward = new Map<string, string[]>(ids.map((id) => [id, []]));
  const visit = (id: string) => {
    state.set(id, 1);
    for (const next of out.get(id)!) {
      if (state.get(next) === 1) {
        continue; // closes a cycle
      }
      forward.get(id)!.push(next);
      if (!state.has(next)) {
        visit(next);
      }
    }
    state.set(id, 2);
  };
  const starts = [...ids].sort((a, b) => Number(!a.endsWith('@in')) - Number(!b.endsWith('@in')) || a.localeCompare(b));
  for (const id of starts) {
    if (!state.has(id)) {
      visit(id);
    }
  }
  // Longest path over what is left (a DAG): relax in topological order.
  const column = new Map<string, number>();
  for (const id of ids) {
    column.set(id, id.endsWith('@in') ? 0 : pinned.get(id) ?? firstFree);
  }
  const indeg = new Map<string, number>(ids.map((id) => [id, 0]));
  for (const nexts of forward.values()) {
    for (const n of nexts) {
      indeg.set(n, indeg.get(n)! + 1);
    }
  }
  const queue = ids.filter((id) => indeg.get(id) === 0);
  while (queue.length > 0) {
    const id = queue.shift()!;
    for (const n of forward.get(id)!) {
      if (!pinned.has(n)) {
        column.set(n, Math.max(column.get(n)!, column.get(id)! + 1));
      }
      indeg.set(n, indeg.get(n)! - 1);
      if (indeg.get(n) === 0) {
        queue.push(n);
      }
    }
  }
  const last = Math.max(firstFree, ...ids.filter((id) => !id.endsWith('@out')).map((id) => column.get(id)!)) + 1;
  for (const id of ids) {
    if (id.endsWith('@out')) {
      column.set(id, last);
    }
  }
  // Columns in use, packed (a pinned column nobody is in leaves no gap).
  const used = [...new Set(column.values())].sort((a, b) => a - b);
  for (const id of ids) {
    column.set(id, used.indexOf(column.get(id)!));
  }
  const columns: string[][] = used.map(() => []);
  for (const id of ids) {
    columns[column.get(id)!].push(id);
  }
  // Barycentre ordering, sweeping right then left a few times.
  const nbrs = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const [a, b] of links) {
    nbrs.get(a)!.push(b);
    nbrs.get(b)!.push(a);
  }
  const row = new Map<string, number>();
  const place = (col: string[]) => col.forEach((id, i) => row.set(id, (i + 0.5) / col.length));
  columns.forEach(place);
  for (let sweep = 0; sweep < 8; sweep++) {
    const order = columns.map((_, i) => i);
    if (sweep % 2 === 1) {
      order.reverse();
    }
    for (const c of order) {
      const bary = (id: string) => {
        const ys = nbrs.get(id)!.filter((n) => column.get(n) !== c).map((n) => row.get(n)!);
        return ys.length ? ys.reduce((t, y) => t + y, 0) / ys.length : row.get(id)!;
      };
      const keyed = columns[c].map((id) => [id, bary(id)] as const);
      keyed.sort((a, b) => a[1] - b[1] || a[0].localeCompare(b[0]));
      columns[c] = keyed.map(([id]) => id);
      place(columns[c]);
    }
  }
  return { names, links, column, columns };
}

function firstMatch(name: string, rules: Array<[string, string]> | undefined): string | undefined {
  for (const [pattern, value] of rules ?? []) {
    try {
      if (new RegExp(`^(?:${pattern})$`).test(name)) {
        return value;
      }
    } catch {
      // A bad pattern matches nothing.
    }
  }
  return undefined;
}

/** A workload's label: the workload alone when it repeats its namespace (immich/immich-server -> immich-server). */
export function flowLabel(name: string, flow: FlowSettings): string {
  const own = flow.labels?.[name] ?? flow.outside?.[name]?.label;
  if (own) {
    return own;
  }
  const slash = name.indexOf('/');
  if (slash < 0) {
    return name;
  }
  const [ns, owner] = [name.slice(0, slash), name.slice(slash + 1)];
  return owner.startsWith(ns) || ns.startsWith(owner) ? owner : name;
}

function flowIcon(name: string, flow: FlowSettings): string {
  if (outside(name)) {
    return flow.outside?.[name]?.icon ?? flow.outsideIcon ?? '';
  }
  return firstMatch(name, flow.icons) ?? flow.defaultIcon ?? '';
}

function freshAnchors(): Node['anchors'] {
  return {
    0: { numLinks: 0, numFilledLinks: 0 },
    1: { numLinks: 0, numFilledLinks: 0 },
    2: { numLinks: 0, numFilledLinks: 0 },
    3: { numLinks: 0, numFilledLinks: 0 },
    4: { numLinks: 0, numFilledLinks: 0 },
  };
}

/**
 * Nodes and links of the map, keyed by id (node ids are endpoint names, link
 * ids `client->server`). Each link's A side carries client -> server traffic
 * (series named `client|server` in the traffic query), Z the replies.
 */
export function flowItems(live: LiveSettings, rows: FlowRow[], theme: GrafanaTheme2): Map<string, Drawn> {
  const flow: FlowSettings = live.flow ?? {};
  const { names, links, column, columns } = layoutFlow(rows, flow);
  const colGap = flow.columnGap ?? 260;
  const rowGap = flow.rowGap ?? 100;
  const left = flow.left ?? 110;
  const top = flow.top ?? 60;
  const tallest = Math.max(1, ...columns.map((c) => c.length));
  const pos = new Map<string, [number, number]>();
  columns.forEach((ids, c) => {
    const offset = ((tallest - ids.length) * rowGap) / 2; // each column centred vertically
    ids.forEach((id, i) => pos.set(id, [Math.round(left + c * colGap), Math.round(top + offset + (i + 0.5) * rowGap)]));
  });
  const anchorsOf = (a: string, b: string): [Anchor, Anchor] => {
    const [ca, cb] = [column.get(a)!, column.get(b)!];
    if (ca !== cb) {
      return ca < cb ? [Anchor.Right, Anchor.Left] : [Anchor.Left, Anchor.Right];
    }
    return pos.get(a)![1] < pos.get(b)![1] ? [Anchor.Bottom, Anchor.Top] : [Anchor.Top, Anchor.Bottom];
  };
  const ends = links.map(([a, b, c, s]) => [a, b, c, s, ...anchorsOf(a, b)] as const);
  const anchors = new Map<string, Node['anchors']>([...names.keys()].map((id) => [id, freshAnchors()]));
  for (const [a, b, , , aa, ba] of ends) {
    anchors.get(a)![aa].numLinks++;
    anchors.get(b)![ba].numLinks++;
  }
  const tpl = live.nodeTemplate ?? {};
  const ltpl = live.linkTemplate ?? {};
  const out = new Map<string, Drawn>();
  const nodes = new Map<string, Node>();
  for (const [id, name] of names) {
    const label = flowLabel(name, flow);
    const basic = generateBasicNode(label, pos.get(id)!, theme);
    const icon = flowIcon(name, flow);
    const colors = { ...basic.colors, ...(tpl.colors ?? {}) };
    if (outside(name) && flow.outsideBorder) {
      colors.border = flow.outsideBorder;
    }
    const node: Node = {
      ...basic,
      ...tpl,
      id,
      position: pos.get(id)!,
      label,
      anchors: anchors.get(id)!,
      colors,
      nodeIcon:
        tpl.nodeIcon || basic.nodeIcon
          ? {
              ...(basic.nodeIcon as NonNullable<Node['nodeIcon']>),
              ...(tpl.nodeIcon ?? {}),
              name: icon,
              src: icon && live.iconBase ? `${live.iconBase}${icon}.svg` : '',
            }
          : null,
      liveDevice: true,
    };
    nodes.set(id, node);
    out.set(id, { node });
  }
  for (const [a, b, c, s, aa, ba] of ends) {
    const base = generateBasicLink([nodes.get(a)!, nodes.get(b)!]);
    const id = `${c}->${s}`;
    out.set(id, {
      link: {
        ...base,
        ...ltpl,
        id,
        nodes: [nodes.get(a)!, nodes.get(b)!],
        sides: {
          A: {
            ...base.sides.A,
            ...(ltpl.sides?.A ?? {}),
            anchor: aa,
            directionLabel: `往 ${flowLabel(s, flow)}`,
            query: `${c}|${s}`,
          },
          Z: {
            ...base.sides.Z,
            ...(ltpl.sides?.Z ?? {}),
            anchor: ba,
            directionLabel: `往 ${flowLabel(c, flow)}`,
            query: `${s}|${c}`,
          },
        },
        liveDevice: true,
      },
    });
  }
  return out;
}
