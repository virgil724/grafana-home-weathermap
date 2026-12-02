// Added in the Home Weathermap fork (2026). See NOTICE.
import { isStale } from './stale';

const NOW = 1_000_000;

test('a recent value is not stale, an old one is', () => {
  expect(isStale([NOW - 60_000, NOW - 5_000], [1, 2], NOW, 30)).toBe(false);
  expect(isStale([NOW - 60_000, NOW - 40_000], [1, 2], NOW, 30)).toBe(true);
});

test('only finite values count, so trailing gaps make a series stale', () => {
  expect(isStale([NOW - 60_000, NOW - 5_000], [7, null], NOW, 30)).toBe(true);
  expect(isStale([NOW - 10_000, NOW - 5_000], [7, NaN], NOW, 30)).toBe(false);
});

test('a real zero is a value', () => {
  expect(isStale([NOW - 5_000], [0], NOW, 30)).toBe(false);
});

test('no values at all is stale', () => {
  expect(isStale([NOW], [null], NOW, 30)).toBe(true);
});

test('without a limit, a time field or a clock, nothing is judged', () => {
  expect(isStale([NOW - 999_000], [1], NOW, undefined)).toBe(false);
  expect(isStale([NOW - 999_000], [1], NOW, 0)).toBe(false);
  expect(isStale(undefined, [1], NOW, 30)).toBe(false);
  expect(isStale([NOW - 999_000], [1], undefined, 30)).toBe(false);
});
