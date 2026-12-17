// Added in the Home Weathermap fork (2026). See NOTICE.
//
// The whole map from a query (live.mode 'graph'): one row per node, each with
// its parent, its place and the anchors of the link to its parent. The
// collector works out the wiring and the layout; this only draws it. A node's
// id includes its place, so a node that moves fades out and in again.
//
// Pure functions, no React: LivePanel.tsx keeps the state.
import { DataFrame, GrafanaTheme2 } from '@grafana/data';
import { Anchor, Link, LiveSettings, Node, Position, Weathermap } from '../types';
import { generateBasicLink, generateBasicNode } from '../utils';
import { DeviceStatus } from './mergeDevices';

export interface GraphRow {
  id: string;
  parent: string;
  label: string;
  icon?: string;
  status: DeviceStatus;
  x: number;
  y: number;
  aAnchor?: Anchor;
  zAnchor?: Anchor;
  aIndex: number;
  portParent: string;
  portSelf: string;
  link: string;
  /** Bends of the link from the parent; none: a straight line. */
  via: Position[];
}

const STATUSES: DeviceStatus[] = ['online', 'offline', 'unknown'];
const ANCHORS = [Anchor.Center, Anchor.Top, Anchor.Bottom, Anchor.Left, Anchor.Right];

function anchorOf(v: unknown): Anchor | undefined {
  if (v === '' || v === null || v === undefined) {
    return undefined;
  }
  const n = Number(v);
  return ANCHORS.includes(n) ? (n as Anchor) : undefined;
}

/** "x,y;x,y" -> points; anything malformed gives no bends (a straight line). */
function parseVia(v: unknown): Position[] {
  const s = String(v ?? '').trim();
  if (!s) {
    return [];
  }
  const pts = s.split(';').map((p) => p.split(',').map(Number));
  if (pts.some((p) => p.length !== 2 || !p.every(Number.isFinite))) {
    return [];
  }
  return pts.map(([x, y]) => ({ x, y }));
}

function column(frame: DataFrame, name: string): unknown[] | undefined {
  const f = frame.fields.find((x) => x.name === name || x.config?.displayNameFromDS === name);
  return f ? (Array.from(f.values as ArrayLike<unknown>) as unknown[]) : undefined;
}

/**
 * The rows of the graph query. null when the query gave no frame (failed or
 * missing). Bad rows are skipped, and so is any row whose parent is not there:
 * a parent always comes before its children in the result.
 */
export function parseGraph(series: DataFrame[], refId: string): GraphRow[] | null {
  const frames = series.filter((f) => f.refId === refId);
  if (frames.length === 0) {
    return null;
  }
  const rows: GraphRow[] = [];
  const seen = new Set<string>();
  for (const frame of frames) {
    const col = (n: string) => column(frame, n);
    const [id, parent, label, icon, status, x, y, aa, za, ai, pp, ps, link, via] = [
      'id', 'parent', 'label', 'icon', 'status', 'x', 'y', 'a_anchor', 'z_anchor', 'a_index', 'port_parent', 'port_self', 'link', 'via',
    ].map(col);
    if (!id) {
      continue;
    }
    for (let i = 0; i < frame.length; i++) {
      const r: GraphRow = {
        id: String(id[i] ?? '').trim(),
        parent: String(parent?.[i] ?? '').trim(),
        label: String(label?.[i] ?? '').trim(),
        icon: icon?.[i] ? String(icon[i]) : undefined,
        status: String(status?.[i] ?? '').trim() as DeviceStatus,
        x: Number(x?.[i]),
        y: Number(y?.[i]),
        aAnchor: anchorOf(aa?.[i]),
        zAnchor: anchorOf(za?.[i]),
        aIndex: Number(ai?.[i] ?? 0) || 0,
        portParent: String(pp?.[i] ?? ''),
        portSelf: String(ps?.[i] ?? ''),
        link: String(link?.[i] ?? ''),
        via: parseVia(via?.[i]),
      };
      if (!r.id || seen.has(r.id) || !STATUSES.includes(r.status) || !Number.isFinite(r.x) || !Number.isFinite(r.y)) {
        continue;
      }
      if (r.parent && (r.aAnchor === undefined || r.zAnchor === undefined)) {
        continue;
      }
      seen.add(r.id);
      rows.push(r);
    }
  }
  // Parents first; drop rows whose parent is missing (and their children).
  const byId = new Map(rows.map((r) => [r.id, r]));
  const depth = (r: GraphRow): number => {
    let d = 0;
    let p = r.parent;
    while (p && d < 64) {
      const up = byId.get(p);
      if (!up) {
        return -1;
      }
      p = up.parent;
      d++;
    }
    return d;
  };
  return rows
    .map((r) => [r, depth(r)] as const)
    .filter(([, d]) => d >= 0)
    .sort((a, b) => a[1] - b[1] || a[0].id.localeCompare(b[0].id))
    .map(([r]) => r);
}

export interface Shown {
  node: Node;
  link?: Link;
}

/** What mergeGraph draws: a node, a link, or a node with its link (graph mode). */
export interface Drawn {
  node?: Node;
  link?: Link;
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

/** Nodes and the links to their parents, by node id. */
export function graphItems(live: LiveSettings, rows: GraphRow[], theme: GrafanaTheme2): Map<string, Shown> {
  const counts = new Map<string, Record<number, number>>();
  const bump = (id: string, a: Anchor) => {
    const c = counts.get(id) ?? {};
    c[a] = (c[a] ?? 0) + 1;
    counts.set(id, c);
  };
  for (const r of rows) {
    if (r.parent && r.aAnchor !== undefined && r.zAnchor !== undefined) {
      // Links down all leave from the middle of the parent's bottom (the bus starts there).
      if (r.aAnchor !== Anchor.Bottom || !counts.get(r.parent)?.[Anchor.Bottom]) {
        bump(r.parent, r.aAnchor);
      }
      bump(r.id, r.zAnchor);
    }
  }
  const byId = new Map(rows.map((r) => [r.id, r]));
  const tpl = live.nodeTemplate ?? {};
  const ltpl = live.linkTemplate ?? {};
  const nodes = new Map<string, Node>();
  const out = new Map<string, Shown>();
  for (const r of rows) {
    const mark =
      r.status === 'online'
        ? ''
        : `（${(r.status === 'offline' ? live.statusText?.offline : live.statusText?.unknown) ?? r.status}）`;
    const basic = generateBasicNode(r.label + mark, [r.x, r.y], theme);
    const anchors = freshAnchors();
    for (const [a, n] of Object.entries(counts.get(r.id) ?? {})) {
      anchors[Number(a) as Anchor].numLinks = n;
    }
    const iconName = r.icon || tpl.nodeIcon?.name || '';
    const node: Node = {
      ...basic,
      ...tpl,
      id: r.id,
      position: [r.x, r.y],
      label: r.label + mark,
      anchors,
      nodeIcon:
        tpl.nodeIcon || basic.nodeIcon
          ? {
              ...(basic.nodeIcon as NonNullable<Node['nodeIcon']>),
              ...(tpl.nodeIcon ?? {}),
              name: iconName,
              src: iconName && live.iconBase ? `${live.iconBase}${iconName}.svg` : tpl.nodeIcon?.src ?? '',
            }
          : null,
      liveDevice: true,
    };
    nodes.set(r.id, node);
    const parent = r.parent ? nodes.get(r.parent) : undefined;
    if (!parent || r.aAnchor === undefined || r.zAnchor === undefined) {
      out.set(r.id, { node });
      continue;
    }
    const base = generateBasicLink([parent, node]);
    const query = r.link && r.status === 'online' ? r.link : undefined;
    const parentLabel = String(parent.label ?? '');
    // A link down to a child: the parent's port is written at the child's end, where it has room
    // (at the parent all its downward links meet in one spot).
    const down = r.aAnchor === Anchor.Bottom;
    // Down a bus: both traffic labels go on the last, vertical piece, which is this link's alone.
    let labelA: number | undefined;
    let labelZ: number | undefined;
    const up = byId.get(r.parent);
    if (down && up) {
      const pts = [{ x: up.x, y: up.y + NODE_HALF }, ...r.via, { x: r.x, y: r.y - NODE_HALF }];
      let total = 0;
      for (let i = 1; i < pts.length; i++) {
        total += Math.abs(pts[i].x - pts[i - 1].x) + Math.abs(pts[i].y - pts[i - 1].y);
      }
      const drop = pts[pts.length - 1].y - pts[pts.length - 2].y;
      if (total > 0 && drop > 0) {
        // labelOffset is twice the percentage along the line (A from A, Z from Z).
        labelA = (200 * (total - drop * 0.78)) / total;
        labelZ = (200 * (drop * 0.42)) / total;
      }
    }
    out.set(r.id, {
      node,
      link: {
        ...base,
        ...ltpl,
        id: `${r.id}~link`,
        nodes: [parent, node],
        ...(r.via.length > 0 ? { waypoints: r.via, cornerRadius: 10 } : {}),
        sides: {
          A: {
            ...base.sides.A,
            ...(ltpl.sides?.A ?? {}),
            anchor: r.aAnchor,
            anchorIndex: down ? 0 : r.aIndex,
            ...(labelA !== undefined ? { labelOffset: labelA } : {}),
            portLabel: down ? '' : r.portParent,
            directionLabel: `往 ${r.label}`,
            query: query ? `${query}|A` : undefined,
          },
          Z: {
            ...base.sides.Z,
            ...(ltpl.sides?.Z ?? {}),
            anchor: r.zAnchor,
            anchorIndex: undefined,
            portLabel: down ? r.portParent : r.portSelf,
            portLabelUpright: down,
            ...(labelZ !== undefined ? { labelOffset: labelZ } : {}),
            directionLabel: `往 ${parentLabel}`,
            query: query ? `${query}|Z` : undefined,
          },
        },
        liveDevice: true,
      },
    });
  }
  return out;
}

/** The saved map (in graph and flow mode, normally empty) plus the graph. `leaving` items fade out with no traffic. */
export function mergeGraph(wm: Weathermap, items: Map<string, Drawn>, leaving: Drawn[]): Weathermap {
  const nodes: Node[] = [];
  const links: Link[] = [];
  for (const { node, link } of items.values()) {
    if (node) {
      nodes.push(node);
    }
    if (link) {
      links.push(link);
    }
  }
  for (const { node, link } of leaving) {
    const id = node?.id ?? link?.id;
    if (id !== undefined && items.has(id)) {
      continue;
    }
    if (node) {
      nodes.push({ ...node, liveFx: 'leaving' });
    }
    if (link) {
      links.push({
        ...link,
        liveFx: 'leaving',
        sides: { A: { ...link.sides.A, query: undefined }, Z: { ...link.sides.Z, query: undefined } },
      });
    }
  }
  // The canvas fits the graph (with room for labels), so any wiring is drawn whole.
  let maxX = 0;
  let maxY = 0;
  for (const n of [...wm.nodes, ...nodes]) {
    maxX = Math.max(maxX, n.position[0]);
    maxY = Math.max(maxY, n.position[1]);
  }
  const panelSize =
    nodes.length > 0 ? { width: Math.round(maxX + FIT_MARGIN), height: Math.round(maxY + FIT_MARGIN) } : wm.settings.panel.panelSize;
  return {
    ...wm,
    nodes: [...wm.nodes, ...nodes],
    links: [...wm.links, ...links],
    settings: { ...wm.settings, panel: { ...wm.settings.panel, panelSize } },
  };
}

const FIT_MARGIN = 130;
// About half a node's height: where a vertical link meets the node.
const NODE_HALF = 35;
