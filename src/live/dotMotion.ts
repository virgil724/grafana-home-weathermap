// Added in the Home Weathermap fork (2026). See NOTICE.
//
// Traffic dots that keep their place. Upstream drew each dot with SMIL
// animateMotion, whose position is derived from `dur` and `begin`: every data
// refresh changed `dur` (and often the dot count), so every dot jumped to a
// new spot. Here each dot remembers how far along the line it is, and a new
// value only changes how fast it moves from now on.
//
// Pure functions, no DOM: FlowDots.tsx draws the result.

/** One dot. `p`: how far along the line (0..1). `a`: opacity (0..1). */
export interface Dot {
  p: number;
  a: number;
  leaving: boolean;
}

/** The dots of one direction of one link. `speed` is the speed now, in px/s. */
export interface Track {
  dots: Dot[];
  speed: number;
}

/** What the data asks for: how many dots, how fast (px/s), and the line length (px). */
export interface TrackTarget {
  count: number;
  speed: number;
  length: number;
}

/** Longest step one frame may take. A tab that was hidden for minutes must not teleport its dots. */
export const MAX_STEP_S = 0.1;
/** Time constant of the speed change. */
export const SPEED_EASE_S = 0.8;
/** Time a dot takes to appear or to disappear. */
export const FADE_S = 0.4;
/** Dots may run this much faster or slower than the rest to even out their spacing. */
export const SPACING_PULL = 0.25;

function wrap(p: number): number {
  return p - Math.floor(p);
}

/** Distance from a to b going forward along the line, in 0..1. */
function ahead(a: number, b: number): number {
  return wrap(b - a);
}

/** Dots for a link that is drawn for the first time: evenly spaced and fully visible. */
export function newTrack(target: TrackTarget): Track {
  const count = Math.max(0, Math.floor(target.count));
  return {
    dots: Array.from({ length: count }, (_, i) => ({ p: i / count, a: 1, leaving: false })),
    speed: Math.max(0, target.speed),
  };
}

function staying(track: Track): Dot[] {
  return track.dots.filter((d) => !d.leaving).sort((x, y) => x.p - y.p);
}

/** Where a new dot goes: the middle of the largest gap. */
function placeNew(sorted: Dot[]): number {
  if (sorted.length === 0) {
    return 0;
  }
  let best = 0;
  let bestGap = -1;
  for (let i = 0; i < sorted.length; i++) {
    const gap = sorted.length === 1 ? 1 : ahead(sorted[i].p, sorted[(i + 1) % sorted.length].p);
    if (gap > bestGap) {
      bestGap = gap;
      best = i;
    }
  }
  return wrap(sorted[best].p + bestGap / 2);
}

/** Which dot goes: the one whose two gaps are smallest together, so the rest stay evenly spaced. */
function pickLeaving(sorted: Dot[]): Dot {
  let best = sorted[0];
  let bestSpan = Infinity;
  for (let i = 0; i < sorted.length; i++) {
    const prev = sorted[(i - 1 + sorted.length) % sorted.length];
    const next = sorted[(i + 1) % sorted.length];
    const span = sorted.length === 1 ? 1 : ahead(prev.p, sorted[i].p) + ahead(sorted[i].p, next.p);
    if (span < bestSpan) {
      bestSpan = span;
      best = sorted[i];
    }
  }
  return best;
}

/**
 * Move a track forward by dt seconds towards what the data asks for. Changes `track` in place.
 *
 * No dot ever jumps or runs backwards: a dot only moves forward, by at most
 * (1 + SPACING_PULL) times the current speed, and only wraps from the end of the line to its start.
 */
export function stepTrack(track: Track, target: TrackTarget, dtSeconds: number): Track {
  const dt = Math.min(MAX_STEP_S, Math.max(0, Number.isFinite(dtSeconds) ? dtSeconds : 0));
  const want = Math.max(0, Math.floor(Number.isFinite(target.count) ? target.count : 0));
  const length = Number.isFinite(target.length) ? target.length : 0;

  // A line with no length cannot carry dots.
  if (length <= 0) {
    track.dots = [];
    return track;
  }

  // Speed eases towards the new value. With no traffic the dots keep moving while they fade out.
  if (want > 0 && Number.isFinite(target.speed)) {
    const k = 1 - Math.exp(-dt / SPEED_EASE_S);
    track.speed += (Math.max(0, target.speed) - track.speed) * k;
  }

  // Add or remove dots, one fade at a time. A leaving dot comes back if it is needed again.
  let live = staying(track);
  while (live.length < want) {
    const back = track.dots.find((d) => d.leaving);
    if (back) {
      back.leaving = false;
    } else {
      track.dots.push({ p: placeNew(live), a: 0, leaving: false });
    }
    live = staying(track);
  }
  while (live.length > want) {
    pickLeaving(live).leaving = true;
    live = staying(track);
  }

  // Each staying dot runs a little faster when the gap ahead is larger than the one behind.
  const base = (track.speed * dt) / length;
  const pull = new Map<Dot, number>();
  if (live.length > 1) {
    for (let i = 0; i < live.length; i++) {
      const prev = live[(i - 1 + live.length) % live.length];
      const next = live[(i + 1) % live.length];
      const diff = ahead(live[i].p, next.p) - ahead(prev.p, live[i].p);
      pull.set(live[i], Math.max(-SPACING_PULL, Math.min(SPACING_PULL, diff * live.length)));
    }
  }
  const fade = dt / FADE_S;
  for (const d of track.dots) {
    d.p = wrap(d.p + base * (1 + (pull.get(d) ?? 0)));
    d.a = d.leaving ? Math.max(0, d.a - fade) : Math.min(1, d.a + fade);
  }
  track.dots = track.dots.filter((d) => !(d.leaving && d.a <= 0));
  return track;
}
