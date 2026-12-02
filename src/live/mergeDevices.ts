// Added in the Home Weathermap fork (2026). See NOTICE.
//
// Wi-Fi devices come from a query, not from the saved map. Upstream only knew
// saved nodes, so a device list that changes meant rewriting the dashboard, and
// Grafana then rebuilt the whole panel (it flashed). Here the saved map stays
// fixed and the devices are merged in at render time.
//
// Pure functions, no React: LivePanel.tsx keeps the state.
import { DataFrame, GrafanaTheme2 } from '@grafana/data';
import { Anchor, Link, LiveSettings, Node, Weathermap } from '../types';
import { generateBasicLink, generateBasicNode } from '../utils';

export type DeviceStatus = 'online' | 'offline' | 'unknown';

export interface LiveDevice {
  mac: string;
  label: string;
  ap: string;
  // Place under the AP. -1: one of "the others".
  slot: number;
  status: DeviceStatus;
  icon?: string;
}

const STATUSES: DeviceStatus[] = ['online', 'offline', 'unknown'];

function framesOf(series: DataFrame[], refId: string): DataFrame[] {
  return series.filter((f) => f.refId === refId);
}

function column(frame: DataFrame, name: string): unknown[] | undefined {
  const f = frame.fields.find((x) => x.name === name || x.config?.displayNameFromDS === name);
  return f ? (Array.from(f.values as ArrayLike<unknown>) as unknown[]) : undefined;
}

/**
 * Devices in the query result. null when the query gave no frame at all (it
 * failed or is not there): that is not the same as "no devices".
 * Bad rows (missing mac or AP, an unknown status, a repeated mac) are skipped.
 */
export function parseDevices(series: DataFrame[], refId: string): LiveDevice[] | null {
  const frames = framesOf(series, refId);
  if (frames.length === 0) {
    return null;
  }
  const out: LiveDevice[] = [];
  const seen = new Set<string>();
  for (const frame of frames) {
    const mac = column(frame, 'mac');
    if (!mac) {
      continue;
    }
    const label = column(frame, 'label');
    const ap = column(frame, 'ap');
    const slot = column(frame, 'slot');
    const status = column(frame, 'status');
    const icon = column(frame, 'icon');
    for (let i = 0; i < frame.length; i++) {
      const m = String(mac[i] ?? '').trim().toLowerCase();
      const a = String(ap?.[i] ?? '').trim();
      const s = String(status?.[i] ?? '').trim() as DeviceStatus;
      const n = Number(slot?.[i]);
      if (!m || !a || seen.has(m) || !STATUSES.includes(s) || !Number.isInteger(n) || n < -1) {
        continue;
      }
      seen.add(m);
      out.push({
        mac: m,
        label: String(label?.[i] ?? '').trim() || m,
        ap: a,
        slot: n,
        status: s,
        icon: icon?.[i] ? String(icon[i]) : undefined,
      });
    }
  }
  return out;
}

/** Seconds since the device list was last worked out, or null when there is no usable heartbeat. */
export function heartbeatAge(series: DataFrame[], refId: string, nowMs: number): number | null {
  for (const frame of framesOf(series, refId)) {
    for (const field of frame.fields) {
      if (field.type !== 'number') {
        continue;
      }
      const values = Array.from(field.values as ArrayLike<number | null>);
      const v = values[values.length - 1];
      if (typeof v === 'number' && Number.isFinite(v) && v > 0) {
        return Math.max(0, nowMs / 1000 - v);
      }
    }
  }
  return null;
}

/** Node id of a device: changes with its AP and place, so a move is drawn as one fading out and one fading in. */
export function deviceNodeId(d: LiveDevice): string {
  const key = d.slot < 0 ? `more-${d.ap}` : `dev-${d.mac.replace(/[^0-9a-z]/g, '')}`;
  return `${key}@${d.ap}#${d.slot}`;
}

/** Name of the traffic series of a device's link, without the direction. Stable while it stays on one AP. */
export function deviceQuery(d: LiveDevice): string {
  const key = d.slot < 0 ? `more-${d.ap}` : `dev-${d.mac.replace(/[^0-9a-z]/g, '')}`;
  return `${d.ap}-${key}`;
}

interface Shown {
  node: Node;
  link: Link;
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
 * The device nodes and links to draw, by node id. Devices whose AP is not on
 * the map, or has no places, are left out. Devices that do not fit, and those
 * with slot -1, become one "others" node in the AP's last place.
 */
export function deviceItems(
  wm: Weathermap,
  live: LiveSettings,
  devices: LiveDevice[],
  theme: GrafanaTheme2
): Map<string, Shown> {
  const byId = new Map(wm.nodes.map((n) => [n.id, n]));
  const out = new Map<string, Shown>();
  const groups = new Map<string, LiveDevice[]>();
  for (const d of devices) {
    const places = live.slots[d.ap];
    if (!byId.has(d.ap) || !places || places.length === 0) {
      continue;
    }
    groups.set(d.ap, [...(groups.get(d.ap) ?? []), d]);
  }
  for (const [ap, list] of groups) {
    const places = live.slots[ap];
    const others = list.filter((d) => d.slot < 0 || d.slot >= places.length);
    const own = list.filter((d) => !others.includes(d));
    // When some do not fit, the last place shows all of them together.
    const cap = others.length > 0 ? places.length - 1 : places.length;
    const shown = own.filter((d) => d.slot < cap);
    const more = [...others, ...own.filter((d) => d.slot >= cap)];
    const items: LiveDevice[] = [...shown];
    if (more.length > 0) {
      const status: LiveDevice['status'] = more.every((d) => d.status === 'unknown')
        ? 'unknown'
        : more.some((d) => d.status === 'online')
        ? 'online'
        : 'offline';
      const label = (live.moreLabel ?? '+{n}').replace('{n}', String(more.length));
      items.push({ mac: '', label, ap, slot: -1, status, icon: live.moreIcon });
    }
    for (const d of items) {
      const place = d.slot < 0 ? places.length - 1 : d.slot;
      const id = deviceNodeId(d);
      const mark =
        d.status === 'online' || d.slot < 0
          ? ''
          : `（${(d.status === 'offline' ? live.statusText?.offline : live.statusText?.unknown) ?? d.status}）`;
      const basic = generateBasicNode(d.label + mark, places[place], theme);
      const tpl = live.nodeTemplate ?? {};
      const anchors = freshAnchors();
      anchors[live.deviceAnchor].numLinks = 1;
      const iconName = d.icon ?? tpl.nodeIcon?.name ?? '';
      const node: Node = {
        ...basic,
        ...tpl,
        id,
        position: [places[place][0], places[place][1]],
        label: d.label + mark,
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
      const link = generateBasicLink([byId.get(ap)!, node]);
      const ltpl = live.linkTemplate ?? {};
      const query = d.status === 'online' ? deviceQuery(d) : undefined;
      const baseCount = baseLinksOn(wm, ap, live.apAnchor);
      out.set(id, {
        node,
        link: {
          ...link,
          ...ltpl,
          id: `${id}~link`,
          nodes: [byId.get(ap)!, node],
          sides: {
            A: {
              ...link.sides.A,
              ...(ltpl.sides?.A ?? {}),
              anchor: live.apAnchor,
              anchorIndex: baseCount + place,
              query: query ? `${query}|A` : undefined,
            },
            Z: {
              ...link.sides.Z,
              ...(ltpl.sides?.Z ?? {}),
              anchor: live.deviceAnchor,
              anchorIndex: undefined,
              query: query ? `${query}|Z` : undefined,
            },
          },
          liveDevice: true,
        },
      });
    }
  }
  return out;
}

function baseLinksOn(wm: Weathermap, nodeId: string, anchor: Anchor): number {
  let n = 0;
  for (const l of wm.links) {
    if (l.liveDevice) {
      continue;
    }
    if (l.nodes[0]?.id === nodeId && l.sides.A.anchor === anchor) {
      n++;
    }
    if (l.nodes[1]?.id === nodeId && l.sides.Z.anchor === anchor) {
      n++;
    }
  }
  return n;
}

/**
 * The saved map plus the devices. `leaving` items are drawn fading out, with
 * no traffic. Every AP anchor reserves all its places, so a device that comes
 * or goes never moves the other links.
 */
export function mergeDevices(
  wm: Weathermap,
  live: LiveSettings,
  items: Map<string, Shown>,
  leaving: Shown[]
): Weathermap {
  const extraNodes: Node[] = [];
  const extraLinks: Link[] = [];
  for (const { node, link } of items.values()) {
    extraNodes.push(node);
    extraLinks.push(link);
  }
  for (const { node, link } of leaving) {
    if (items.has(node.id)) {
      continue;
    }
    extraNodes.push({ ...node, liveFx: 'leaving' });
    extraLinks.push({
      ...link,
      liveFx: 'leaving',
      sides: { A: { ...link.sides.A, query: undefined }, Z: { ...link.sides.Z, query: undefined } },
    });
  }
  const nodes = wm.nodes.map((n) => {
    const places = live.slots[n.id];
    if (!places || places.length === 0) {
      return n;
    }
    const anchors = { ...n.anchors };
    anchors[live.apAnchor] = {
      ...anchors[live.apAnchor],
      numLinks: baseLinksOn(wm, n.id, live.apAnchor) + places.length,
    };
    return { ...n, anchors };
  });
  // Device links point at the merged AP node, so they see its reserved places.
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const fixLink = (l: Link): Link => ({
    ...l,
    nodes: [byId.get(l.nodes[0].id) ?? l.nodes[0], l.nodes[1]],
  });
  return {
    ...wm,
    nodes: [...nodes, ...extraNodes],
    links: [...wm.links, ...extraLinks.map(fixLink)],
  };
}

/**
 * What may be saved: the map without any device. The AP anchors get back the
 * link counts of the saved map, so the reserved places are never saved either.
 */
export function stripDevices(changed: Weathermap, saved: Weathermap): Weathermap {
  const savedById = new Map(saved.nodes.map((n) => [n.id, n]));
  const restore = (n: Node): Node => {
    const original = savedById.get(n.id);
    return original ? { ...n, anchors: original.anchors } : n;
  };
  return {
    ...changed,
    nodes: changed.nodes.filter((n) => !n.liveDevice).map(restore),
    links: changed.links
      .filter((l) => !l.liveDevice && !l.nodes.some((n) => n?.liveDevice))
      .map((l) => ({ ...l, nodes: [restore(l.nodes[0]), restore(l.nodes[1])] as [Node, Node] })),
  };
}
