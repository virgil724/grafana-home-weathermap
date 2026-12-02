"""Which Wi-Fi device is drawn where. No I/O, so it can be tested on its own.

state: {mac: {"name", "ap", "slot", "since", "missing_since", "band", "signal"}}
reading: {ap: [{"mac", "name", "band", "signal", "idle"}], or None if the AP could not be read}
"""


def update(state, reading, now, grace):
    """Return the new state. An AP that could not be read never removes a device."""
    seen = {}
    for ap, stations in reading.items():
        for s in stations or []:
            mac = s["mac"].lower()
            # Right after roaming, two APs can list the device. The one that heard it last wins.
            rank = (s.get("idle", 0), ap != state.get(mac, {}).get("ap"), ap)
            if mac not in seen or rank < seen[mac][0]:
                seen[mac] = (rank, ap, s)
    new = {}
    for mac, old in state.items():
        if mac in seen:
            continue
        d = dict(old)
        if reading.get(d["ap"]) is not None:
            if d["missing_since"] is None:
                d["missing_since"] = now
            if now - d["missing_since"] >= grace:
                continue
        new[mac] = d
    for mac, (_, ap, s) in seen.items():
        old = state.get(mac)
        same = old and old["ap"] == ap
        new[mac] = {
            "name": s.get("name") or (old or {}).get("name") or mac[-8:],
            "ap": ap,
            "slot": old["slot"] if same else None,
            "since": old["since"] if same else now,
            "missing_since": None,
            "band": s.get("band", ""),
            "signal": s.get("signal"),
        }
    return new


def assign_slots(state, slots):
    """Give each device a place under its AP. Devices keep their place while they can.

    If an AP has more devices than places, its last place stands for all the others (slot None).
    """
    for ap, size in slots.items():
        devs = sorted((m for m in state if state[m]["ap"] == ap), key=lambda m: (state[m]["since"], m))
        cap = size if len(devs) <= size else size - 1
        taken = set()
        for m in devs:
            s = state[m]["slot"]
            if s is None or s >= cap or s in taken:
                state[m]["slot"] = None
            else:
                taken.add(s)
        free = [s for s in range(cap) if s not in taken]
        for m in devs:
            if state[m]["slot"] is None and free:
                state[m]["slot"] = free.pop(0)
    return state


def view(state, reading):
    """Devices to draw, with a unique label and a status."""
    names = [d["name"] for d in state.values()]
    out = []
    for mac in sorted(state):
        d = state[mac]
        if reading.get(d["ap"]) is None:
            status = "unknown"
        else:
            status = "online" if d["missing_since"] is None else "offline"
        label = d["name"] if names.count(d["name"]) == 1 else f"{d['name']} {mac[-5:]}"
        out.append({**d, "mac": mac, "label": label, "status": status})
    return out
