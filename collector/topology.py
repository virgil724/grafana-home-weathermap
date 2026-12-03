"""Works out how the network is wired from the switches' MAC tables, and lays it out. No I/O.

infra: {key: {"label", "icon", "kind", "macs": [...], "ports": {port: label}, "uplink": port,
              "root": True, "wan": port, "pve": module}}
  kind: "switch" (has a MAC table), "host" (Proxmox: the MACs behind it are its guests and are not
  drawn; the guests come from pve-exporter), "hub" (an AP or switch we cannot read: what is behind
  it is drawn under it), "device", "ont" (drawn on the root's WAN port).
views: {key: None (could not be read) or {"self": {mac}, "ports": {port: {mac}}, "wireless": {port},
              "uplink": port or None}}

A switch's uplink is its configured one, else the one its view names, else the port where it sees
the most of the switches above it. MACs are found top-down from the root: at each switch, follow the
port the MAC was learned on. A switch further down may still list a MAC that moved away (its
table ages out after minutes); the switches above learn a move at once, so the walk trusts them.
"""

import re


def natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


def is_unicast(mac):
    return bool(re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac)) and int(mac[:2], 16) & 1 == 0


class Tree:
    """The wiring of the infrastructure: {key: {"parent", "port", "uplink"}}. Hubs we had to assume
    (several devices on one port of a switch) are keys "hub:<switch>:<port>"."""

    def __init__(self, views, infra):
        self.views, self.infra = views, infra
        self.root = next(k for k, c in infra.items() if c.get("root"))
        self.owner = {}
        for k, c in infra.items():
            for m in c.get("macs", []):
                self.owner[m.lower()] = k
            for m in (views.get(k) or {}).get("self", ()):
                self.owner[m] = k
        self.nodes = {self.root: {"parent": None, "port": None, "uplink": infra[self.root].get("wan")}}
        self._grow()

    def macs_of(self, k):
        return {m for m, o in self.owner.items() if o == k}

    def uplink_of(self, k):
        c, v = self.infra.get(k, {}), self.views.get(k)
        if c.get("uplink") or not v:
            return c.get("uplink")
        if v.get("uplink"):
            return v["uplink"]
        above = set().union(*(self.macs_of(a) for a in self.nodes))
        best = max(sorted(v["ports"], key=natural), key=lambda p: len(v["ports"][p] & above), default=None)
        return best if best is not None and v["ports"][best] & above else None

    def downstream(self, k, uplink=None):
        v = self.views.get(k)
        if not v:
            return {}
        up = self.nodes[k]["uplink"] if k in self.nodes else uplink
        skip = {up, self.infra.get(k, {}).get("wan")}
        return {p: ms for p, ms in v["ports"].items() if p not in skip}

    def _sees_below(self, i, c):
        """Whether switch i lists c on one of its downstream ports."""
        ms = self.macs_of(c)
        return any(ms & s for s in self.downstream(i, self.uplink_of(i)).values())

    def _grow(self):
        """Breadth first from the root. On each port, what is behind it is what the switch lists there
        plus what the switches behind it list below them: a switch that forwards in hardware (the
        OpenWrt APs, DSA) only learns part of the MACs in software, so one table alone is not enough.
        The direct children are the ones no other switch behind that port lists below itself."""
        queue = [self.root]
        while queue:
            s = queue.pop(0)
            for p, ms in sorted(self.downstream(s).items(), key=lambda x: natural(x[0])):
                behind = self._owners(ms) - set(self.nodes) - {s}
                placed_macs = set().union(*(self.macs_of(a) for a in self.nodes))
                while True:
                    todo = list(behind)
                    while todo:
                        i = todo.pop()
                        for below in self.downstream(i, self.uplink_of(i)).values():
                            for k in self._owners(below) - set(self.nodes) - {s} - behind:
                                behind.add(k)
                                todo.append(k)
                    # A switch s has not heard from lately (its entry aged out) still counts when it
                    # lists below itself something behind this port and sees s's side on its uplink.
                    more = set()
                    for c, v in self.views.items():
                        if not v or c in self.nodes or c in behind:
                            continue
                        up = self.uplink_of(c)
                        if not up or not (v["ports"].get(up, set()) & placed_macs):
                            continue
                        if any(self._owners(m) & behind for m in self.downstream(c, up).values()):
                            more.add(c)
                    if not more:
                        break
                    behind |= more
                direct = sorted(c for c in behind if not any(i != c and self._sees_below(i, c) for i in behind))
                parent, port = s, p
                if len(direct) > 1:
                    parent, port = f"hub:{s}:{p}", None
                    self.nodes[parent] = {"parent": s, "port": p, "uplink": None}
                for c in direct:
                    self.nodes[c] = {"parent": parent, "port": port, "uplink": None}
                    self.nodes[c]["uplink"] = self.uplink_of(c)
                    queue.append(c)

    def _owners(self, macs):
        return {self.owner[m] for m in macs if m in self.owner and self.infra.get(self.owner[m], {}).get("kind") != "ont"}

    def children(self, k, port=None):
        return sorted(c for c, n in self.nodes.items() if n["parent"] == k and (port is None or n["port"] == port))

    def locate(self, mac):
        """Where a device MAC is attached: ("wifi", switch), ("port", switch, port), ("node", key), or None.

        Starts at the root. A router further down (the RB5009) hides its own LAN from the switches
        above, so a MAC nobody above lists is looked for from each lower switch in turn.
        """
        for start in self.nodes:  # root first, then in the order the tree was grown
            if self.views.get(start) and any(mac in ms for ms in self.downstream(start).values()):
                return self._walk(start, mac)
        return None

    def subtree(self, k):
        """Nodes below k, nearest first."""
        out, todo = [], self.children(k)
        while todo:
            c = todo.pop(0)
            out.append(c)
            todo += self.children(c)
        return out

    def _walk(self, s, mac):
        at = None
        while True:
            ports = sorted((p for p, ms in self.downstream(s).items() if mac in ms), key=natural)
            if not ports:
                break
            p = ports[0]
            at = (s, p)
            kids = self.children(s, p)
            for h in [k for k in kids if k.startswith("hub:")]:
                kids = [k for k in kids if k != h] + self.children(h)
            below = kids + [d for k in kids for d in self.subtree(k)]
            # The nearest switch further down that lists it (one in between may forward in hardware).
            nxt = [k for k in below if self.views.get(k) and any(mac in ms for ms in self.downstream(k).values())]
            if nxt:
                s = nxt[0]
                continue
            blind = [k for k in kids if not self.views.get(k)]
            if kids and not blind:
                return None  # behind a switch that does not list it (yet, or any more)
            if len(blind) == 1:
                return ("node", blind[0])
            if blind:
                return None
            break
        if at is None:
            return None
        s, p = at
        return ("wifi", s) if p in self.views[s].get("wireless", ()) else ("port", s, p)


def attach_id(where):
    """The key a device is kept under: the AP for Wi-Fi, "<switch>/<port>" for a port, or the node."""
    if where[0] == "wifi":
        return where[1]
    if where[0] == "port":
        return f"{where[1]}/{where[2]}"
    return where[1]


def stable_tree(state, fresh, readable, need=3):
    """Hold a changed wiring back until it was seen `need` times in a row.

    state: {"tree": {...}, "pending": {"tree": {...}, "count": n}}. A node the fresh tree lost
    because the switch it hung from could not be read keeps its old place. Returns (state, tree).
    """
    old = state.get("tree") or {}
    merged = dict(fresh)
    changed = True
    while changed:  # parents first, so whole lost branches come back
        changed = False
        for k, n in old.items():
            p = n["parent"]
            sw = p.split(":")[1] if p and p.startswith("hub:") else p
            if k not in merged and p in merged and sw not in readable:
                merged[k] = n
                changed = True
    if not old or merged == old:
        return {"tree": merged, "pending": None}, merged
    pend = state.get("pending")
    count = pend["count"] + 1 if pend and pend["tree"] == merged else 1
    if count >= need:
        return {"tree": merged, "pending": None}, merged
    return {"tree": old, "pending": {"tree": merged, "count": count}}, old


# Layout --------------------------------------------------------------------------------------
# The chain of switches from the root goes left to right along the top; everything else hangs
# below its parent as a tidy tree. A node's leaves (nothing below them) come first, in rows of at
# most WRAP; its branches follow to their right. Each chain node owns a column as wide as what hangs
# below it.
#
# Links down are drawn at right angles, like a bus: from the parent straight down to a bus line BUS
# below it, along the bus, then straight down into the child. The last, vertical piece is the
# child's alone, so its labels never meet another link's. A child in a later row of leaves is
# reached along a lane in the gap left of the parent's column, then a bus of its own just above
# that row.
UNIT, ROW, LEAF_ROW, TOP, LEFT, GAP, WRAP = 190, 270, 250, 130, 110, 40, 3
BUS, ROW_BUS = 80, 70  # below the parent; below the row of leaves above
R, L, B, T = 4, 3, 2, 1  # panel anchors


def layout(items, root):
    """items: {key: {"parent", "kind", "order"}} -> {key: (x, y, a_anchor, z_anchor, a_index, via)}.

    a_* are anchors of the link from the parent (A) to the node (Z); a_index orders a parent's
    links on one anchor; via is the bends of that link, [(x, y), ...]. Same input, same output.
    """
    kids = {}
    for k, it in items.items():
        if it["parent"] is not None:
            kids.setdefault(it["parent"], []).append(k)
    for v in kids.values():
        v.sort(key=lambda k: items[k]["order"])

    def size(k):
        return 1 + sum(size(c) for c in kids.get(k, []))

    chain = [root]
    while True:
        nxt = [c for c in kids.get(chain[-1], []) if items[c]["kind"] in ("switch", "ont")]
        if not nxt:
            break
        # The biggest branch; on a tie, the first in order.
        chain.append(max(nxt, key=lambda c: (size(c), -nxt.index(c))))
    in_chain = set(chain)

    def below(k):
        return [c for c in kids.get(k, []) if c not in in_chain]

    def split(k):
        bl = below(k)
        return [c for c in bl if not kids.get(c)], [c for c in bl if kids.get(c)]

    def width(k):  # in units, of k and what hangs below it
        leaves, branches = split(k)
        return max(1, min(len(leaves), WRAP) + sum(width(c) for c in branches))

    out, via = {}, {}

    def place(k, left, y):
        w = width(k)
        px = left + (w - 1) * UNIT / 2
        out[k] = [px, y]
        bus = y + BUS
        lane = left - UNIT / 2
        leaves, branches = split(k)
        for i, c in enumerate(leaves):
            row = i // WRAP
            cx = left + (i % WRAP) * UNIT
            cy = y + ROW + row * LEAF_ROW
            out[c] = [cx, cy]
            if row == 0:
                via[c] = [] if cx == px else [(px, bus), (cx, bus)]
            else:
                rb = cy - LEAF_ROW + ROW_BUS
                via[c] = [(px, bus), (lane, bus), (lane, rb), (cx, rb)]
        cl = left + min(len(leaves), WRAP) * UNIT
        for c in branches:
            place(c, cl, y + ROW)
            cx = out[c][0]
            via[c] = [] if cx == px else [(px, bus), (cx, bus)]
            cl += width(c) * UNIT

    left = LEFT
    for k in chain:
        place(k, left, TOP)
        left += width(k) * UNIT + GAP
    result = {}
    for k, (x, y) in out.items():
        p = items[k]["parent"]
        if p is None:
            result[k] = (round(x), round(y), None, None, 0, [])
        elif k in in_chain:
            result[k] = (round(x), round(y), R, L, 0, [])
        else:
            pts = [(round(a), round(b)) for a, b in via.get(k, [])]
            result[k] = (round(x), round(y), B, T, below(p).index(k), pts)
    return result
