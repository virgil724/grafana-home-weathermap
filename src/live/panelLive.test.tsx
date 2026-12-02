// Added in the Home Weathermap fork (2026). See NOTICE.
// The real panel, drawing a map with devices merged in.
import React from 'react';
import { FieldType, getDefaultRelativeTimeRange, getTimeZone, LoadingState, PanelProps, toDataFrame } from '@grafana/data';
import { fireEvent, render } from '@testing-library/react';
import { WeathermapPanel } from '../WeathermapPanel';
import { SimpleOptions, Weathermap } from '../types';
import { theme } from '../testData';
import { deviceItems, LiveDevice, mergeDevices } from './mergeDevices';
import { liveMap } from './testLive';

function draw(wm: Weathermap) {
  const p = {
    id: 1,
    data: { state: LoadingState.Done, series: [], timeRange: getDefaultRelativeTimeRange() },
    timeRange: getDefaultRelativeTimeRange(),
    timeZone: getTimeZone(),
    options: { weathermap: wm },
    onOptionsChange: () => {},
    width: 1000,
    height: 600,
    fieldConfig: {},
    renderCounter: 1,
    eventBus: {},
  } as unknown as PanelProps<SimpleOptions>;
  return p;
}

const dev = (mac: string, ap: string, slot: number): LiveDevice => ({ mac, label: mac, ap, slot, status: 'online' });

function linePoints(container: HTMLElement): string[] {
  return [...container.querySelectorAll('[data-testid="link"] polyline')].map((p) => p.getAttribute('points') ?? '');
}

test('a device that comes or goes does not move the links already there', () => {
  const { wm, ap, live } = liveMap();
  const one = mergeDevices(wm, live, deviceItems(wm, live, [dev('aa:01', ap, 0)], theme), []);
  const two = mergeDevices(wm, live, deviceItems(wm, live, [dev('aa:01', ap, 0), dev('aa:02', ap, 2)], theme), []);
  const r = render(<WeathermapPanel {...draw(one)} />);
  const before = linePoints(r.container);
  r.rerender(<WeathermapPanel {...draw(two)} />);
  const after = linePoints(r.container);
  // Every line drawn before is still drawn, at the same place; one more line pair is added.
  before.forEach((pts) => expect(after).toContain(pts));
  expect(after.length).toBeGreaterThan(before.length);
  r.rerender(<WeathermapPanel {...draw(one)} />);
  expect(linePoints(r.container)).toEqual(before);
});

test('device nodes and links fade in, and leaving ones fade out', () => {
  const { wm, ap, live } = liveMap();
  const items = deviceItems(wm, live, [dev('aa:01', ap, 0)], theme);
  const r = render(<WeathermapPanel {...draw(mergeDevices(wm, live, items, []))} />);
  const lines = r.container.querySelectorAll('[data-testid="link"]');
  const deviceLine = [...lines].find((l) => (l.getAttribute('class') ?? '').split(' ').length > 1);
  expect(deviceLine).toBeTruthy();
  // The element is kept and its class changes, so keep the class itself.
  const enteringClass = deviceLine!.getAttribute('class');
  r.rerender(<WeathermapPanel {...draw(mergeDevices(wm, live, new Map(), [...items.values()]))} />);
  const leaving = [...r.container.querySelectorAll('[data-testid="link"]')].filter(
    (l) => (l.getAttribute('class') ?? '').split(' ').length > 1
  );
  expect(leaving).toHaveLength(1);
  expect(leaving[0].getAttribute('class')).not.toEqual(enteringClass);
});

test('a traffic value that stopped updating shows n/a and gets no dots', () => {
  const { wm } = liveMap();
  wm.settings.animation = { enabled: true };
  wm.settings.live!.staleAfterSec = 30;
  wm.links[0].sides.A.query = 'old';
  wm.links[0].sides.A.bandwidth = 100;
  wm.links[0].sides.Z.query = 'fresh';
  wm.links[0].sides.Z.bandwidth = 100;
  const p = draw(wm);
  const to = p.data.timeRange.to.valueOf();
  const series = (name: string, t: number) =>
    toDataFrame({
      refId: 'A',
      fields: [
        { name: 'Time', type: FieldType.time, values: [t - 5000, t] },
        { name: 'Value', type: FieldType.number, values: [50, 50], config: { displayNameFromDS: name } },
      ],
    });
  p.data = { ...p.data, series: [series('old', to - 120_000), series('fresh', to - 2_000)] };
  const r = render(<WeathermapPanel {...p} />);
  // One direction is fresh: 1 + round(0.5 * 7) = 5 dots, the stale one none.
  expect(r.container.querySelectorAll('circle[data-testid="link-anim-dot"]')).toHaveLength(5);
  expect(r.getAllByText('n/a').length).toBeGreaterThan(0);
  // Without the limit, upstream behaviour: both directions keep their last value.
  delete wm.settings.live!.staleAfterSec;
  r.rerender(<WeathermapPanel {...{ ...p, options: { weathermap: { ...wm } } }} />);
  expect(r.container.querySelectorAll('circle[data-testid="link-anim-dot"]')).toHaveLength(10);
});

test('a device node is only drawn together with its link', () => {
  const { wm, ap, live } = liveMap();
  const r = render(<WeathermapPanel {...draw(wm)} />);
  const items = deviceItems(wm, live, [dev('aa:01', ap, 0)], theme);
  r.rerender(<WeathermapPanel {...draw(mergeDevices(wm, live, items, []))} />);
  const lines = [...r.container.querySelectorAll('[data-testid="link"]')].filter((l) =>
    (l.getAttribute('class') ?? '').includes('css-')
  );
  expect(lines).toHaveLength(1);
  expect(r.getAllByText('aa:01')).toHaveLength(1);
});

test('the tooltip of a device goes away with the device', () => {
  const { wm, ap, live } = liveMap();
  const items = deviceItems(wm, live, [dev('aa:01', ap, 0)], theme);
  const r = render(<WeathermapPanel {...draw(mergeDevices(wm, live, items, []))} />);
  const deviceLine = [...r.container.querySelectorAll('[data-testid="link"]')].find((l) =>
    (l.getAttribute('class') ?? '').includes('css-')
  )!;
  fireEvent.mouseMove(deviceLine.firstChild!, { clientX: 100, clientY: 150 });
  expect(r.queryAllByText(/Usage -/).length).toBeGreaterThan(0);
  r.rerender(<WeathermapPanel {...draw(wm)} />);
  expect(r.queryAllByText(/Usage -/)).toHaveLength(0);
});
