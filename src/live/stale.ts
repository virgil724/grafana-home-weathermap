// Added in the Home Weathermap fork (2026). See NOTICE.
//
// Upstream shows the last finite value of a series, however old it is: a
// series that stopped updating kept its last traffic (and its dots) for the
// whole time range. A value older than the limit counts as missing instead.

/**
 * True when the series has no finite value newer than `maxAgeSec` before `nowMs`.
 * Without a usable time field or `nowMs`, nothing can be judged and the series is kept.
 */
export function isStale(
  times: ArrayLike<number | null | undefined> | undefined,
  values: ArrayLike<number | null | undefined>,
  nowMs: number | undefined,
  maxAgeSec: number | undefined
): boolean {
  if (!maxAgeSec || maxAgeSec <= 0 || !times || typeof nowMs !== 'number' || !Number.isFinite(nowMs)) {
    return false;
  }
  for (let i = Math.min(times.length, values.length) - 1; i >= 0; i--) {
    const v = values[i];
    const t = times[i];
    if (typeof v === 'number' && Number.isFinite(v) && typeof t === 'number' && Number.isFinite(t)) {
      return nowMs - t > maxAgeSec * 1000;
    }
  }
  return true;
}
