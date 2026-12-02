// Added in the Home Weathermap fork (2026). See NOTICE.
import { FADE_S, MAX_STEP_S, SPACING_PULL, newTrack, stepTrack, Track, TrackTarget } from './dotMotion';

const FRAME = 1 / 60;

/** Moved forward by d (0..1), allowing one wrap from the end of the line to the start. */
function forward(before: number, after: number): number {
  return after >= before ? after - before : after + 1 - before;
}

/** Runs frames and checks every step: no dot moves backwards or further than allowed. */
function run(track: Track, target: TrackTarget, seconds: number, dt = FRAME) {
  let wraps = 0;
  for (let t = 0; t < seconds; t += dt) {
    const before = new Map(track.dots.map((d) => [d, d.p]));
    const speedBefore = track.speed;
    stepTrack(track, target, dt);
    const step = Math.min(dt, MAX_STEP_S);
    const maxMove = (Math.max(speedBefore, track.speed) * step * (1 + SPACING_PULL)) / target.length + 1e-9;
    for (const d of track.dots) {
      if (!before.has(d)) {
        continue;
      }
      const moved = forward(before.get(d)!, d.p);
      expect(moved).toBeLessThanOrEqual(maxMove);
      if (d.p < before.get(d)!) {
        wraps++;
      }
    }
  }
  return wraps;
}

test('a new track is evenly spaced and fully visible', () => {
  const t = newTrack({ count: 4, speed: 50, length: 200 });
  expect(t.dots.map((d) => d.p)).toEqual([0, 0.25, 0.5, 0.75]);
  expect(t.dots.every((d) => d.a === 1)).toBe(true);
});

test('dots move forward at the eased speed and keep their place when the speed changes', () => {
  const track = newTrack({ count: 3, speed: 50, length: 300 });
  run(track, { count: 3, speed: 50, length: 300 }, 2);
  const p = track.dots.map((d) => d.p);
  // A five times faster value: the very next frame moves only a little more than before.
  stepTrack(track, { count: 3, speed: 250, length: 300 }, FRAME);
  track.dots.forEach((d, i) => {
    const moved = forward(p[i], d.p) * 300;
    expect(moved).toBeGreaterThan(50 * FRAME * 0.7);
    expect(moved).toBeLessThan(60 * FRAME * 1.3);
  });
  run(track, { count: 3, speed: 250, length: 300 }, 5);
  expect(track.speed).toBeGreaterThan(240);
});

test('dots wrap from the end of the line to its start', () => {
  const track = newTrack({ count: 1, speed: 100, length: 100 });
  expect(run(track, { count: 1, speed: 100, length: 100 }, 3.05)).toBe(3);
});

test('more dots fade in at the largest gap, without moving the others', () => {
  const track = newTrack({ count: 2, speed: 60, length: 400 });
  const old = [...track.dots];
  stepTrack(track, { count: 4, speed: 60, length: 400 }, FRAME);
  expect(track.dots).toHaveLength(4);
  const added = track.dots.filter((d) => !old.includes(d));
  expect(added.every((d) => d.a < 0.1)).toBe(true);
  expect(old.every((d) => d.a === 1)).toBe(true);
  run(track, { count: 4, speed: 60, length: 400 }, FADE_S + 0.1);
  expect(track.dots.every((d) => d.a === 1)).toBe(true);
});

test('fewer dots fade out and are then removed', () => {
  const track = newTrack({ count: 5, speed: 60, length: 400 });
  stepTrack(track, { count: 2, speed: 60, length: 400 }, FRAME);
  expect(track.dots).toHaveLength(5);
  expect(track.dots.filter((d) => d.leaving)).toHaveLength(3);
  run(track, { count: 2, speed: 60, length: 400 }, FADE_S + 0.1);
  expect(track.dots).toHaveLength(2);
});

test('no traffic: the dots keep moving while they fade out', () => {
  const track = newTrack({ count: 3, speed: 80, length: 300 });
  run(track, { count: 0, speed: 0, length: 300 }, 0.2);
  expect(track.speed).toBe(80);
  expect(track.dots.length).toBe(3);
  run(track, { count: 0, speed: 0, length: 300 }, FADE_S);
  expect(track.dots).toHaveLength(0);
});

test('a leaving dot comes back when it is needed again', () => {
  const track = newTrack({ count: 3, speed: 60, length: 300 });
  stepTrack(track, { count: 1, speed: 60, length: 300 }, FRAME);
  stepTrack(track, { count: 3, speed: 60, length: 300 }, FRAME);
  expect(track.dots).toHaveLength(3);
  expect(track.dots.some((d) => d.leaving)).toBe(false);
});

test('uneven dots even out over time, slowly', () => {
  const track: Track = { dots: [0, 0.05, 0.1].map((p) => ({ p, a: 1, leaving: false })), speed: 100 };
  run(track, { count: 3, speed: 100, length: 500 }, 30);
  const p = track.dots.map((d) => d.p).sort((a, b) => a - b);
  const gaps = [p[1] - p[0], p[2] - p[1], 1 - p[2] + p[0]];
  gaps.forEach((g) => expect(g).toBeGreaterThan(0.25));
});

test('a long pause moves the dots by one short step only', () => {
  const track = newTrack({ count: 2, speed: 100, length: 1000 });
  const p = track.dots.map((d) => d.p);
  stepTrack(track, { count: 2, speed: 100, length: 1000 }, 120);
  track.dots.forEach((d, i) => expect(forward(p[i], d.p) * 1000).toBeLessThanOrEqual(100 * MAX_STEP_S * 1.01));
});

test('a line with no length, or bad numbers, never produces NaN', () => {
  const track = newTrack({ count: 2, speed: 100, length: 100 });
  stepTrack(track, { count: 2, speed: 100, length: 0 }, FRAME);
  expect(track.dots).toHaveLength(0);
  const t2 = newTrack({ count: 2, speed: 100, length: 100 });
  stepTrack(t2, { count: NaN, speed: NaN, length: NaN }, NaN);
  t2.dots.forEach((d) => expect(Number.isFinite(d.p)).toBe(true));
  const t3 = newTrack({ count: 2, speed: 100, length: 100 });
  stepTrack(t3, { count: 2, speed: Infinity, length: 100 }, FRAME);
  expect(Number.isFinite(t3.speed)).toBe(true);
});
