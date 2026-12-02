// Added in the Home Weathermap fork (2026). See NOTICE.
//
// Draws the traffic dots of flowDots.ts. React only says which tracks exist and
// what they should look like; the dots themselves are moved by one shared
// requestAnimationFrame loop that sets attributes directly, so a frame never
// re-renders the panel.
import React, { useEffect, useLayoutEffect, useRef } from 'react';
import { Position } from '../types';
import { pathTotalLength, pointAtPathLength } from '../utils';
import { Dot, newTrack, stepTrack, Track } from './dotMotion';

export interface FlowTrackSpec {
  // Stable across renders: the same link direction keeps the same key.
  key: string;
  path: Position[];
  count: number;
  speed: number;
  color: string;
  radius: number;
  outline?: string;
}

interface Entry {
  spec: FlowTrackSpec;
  length: number;
  track: Track;
  group: SVGGElement;
  circles: Map<Dot, SVGCircleElement>;
  // A track whose link is gone keeps fading out its dots, then is dropped.
  gone: boolean;
}

const SVG_NS = 'http://www.w3.org/2000/svg';

function lengthOf(path: Position[]): number {
  const l = pathTotalLength(path);
  return Number.isFinite(l) ? l : 0;
}

function draw(e: Entry) {
  // Each dot keeps its own circle, so a dot that leaves never hands its
  // circle to another dot somewhere else on the line.
  const { dots } = e.track;
  const alive = new Set(dots);
  for (const [d, c] of e.circles) {
    if (!alive.has(d)) {
      c.remove();
      e.circles.delete(d);
    }
  }
  dots.forEach((d) => {
    let c = e.circles.get(d);
    if (!c) {
      c = document.createElementNS(SVG_NS, 'circle');
      c.setAttribute('data-testid', 'link-anim-dot');
      e.group.appendChild(c);
      e.circles.set(d, c);
    }
    const pos = pointAtPathLength(e.spec.path, d.p * e.length);
    c.setAttribute('cx', pos.x.toFixed(2));
    c.setAttribute('cy', pos.y.toFixed(2));
    c.setAttribute('r', String(e.spec.radius));
    c.setAttribute('fill', e.spec.color);
    c.setAttribute('opacity', (0.95 * d.a).toFixed(3));
    c.setAttribute('data-p', d.p.toFixed(5));
    if (e.spec.outline) {
      c.setAttribute('stroke', e.spec.outline);
      c.setAttribute('stroke-width', '1.5');
    } else {
      c.removeAttribute('stroke');
    }
  });
}

function target(e: Entry) {
  return { count: e.gone ? 0 : e.spec.count, speed: e.spec.speed, length: e.length };
}

export const FlowDots: React.FC<{ tracks: FlowTrackSpec[] }> = ({ tracks }) => {
  const root = useRef<SVGGElement>(null);
  const entries = useRef(new Map<string, Entry>());

  // Apply the new specs before the browser paints, without moving any dot.
  useLayoutEffect(() => {
    const g = root.current;
    if (!g) {
      return;
    }
    const seen = new Set<string>();
    for (const spec of tracks) {
      seen.add(spec.key);
      const length = lengthOf(spec.path);
      const e = entries.current.get(spec.key);
      if (e) {
        e.spec = spec;
        e.length = length;
        e.gone = false;
      } else {
        const group = document.createElementNS(SVG_NS, 'g');
        group.setAttribute('data-track', spec.key);
        g.appendChild(group);
        entries.current.set(spec.key, {
          spec,
          length,
          track: newTrack({ count: spec.count, speed: spec.speed, length }),
          group,
          circles: new Map(),
          gone: false,
        });
      }
    }
    for (const [key, e] of entries.current) {
      if (!seen.has(key)) {
        e.gone = true;
      }
    }
    for (const [key, e] of entries.current) {
      stepTrack(e.track, target(e), 0);
      if (e.gone && e.track.dots.length === 0) {
        e.group.remove();
        entries.current.delete(key);
      } else {
        draw(e);
      }
    }
  }, [tracks]);

  // One loop for all dots of this panel.
  useEffect(() => {
    if (typeof window.requestAnimationFrame !== 'function') {
      return;
    }
    let frame = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;
      for (const [key, e] of entries.current) {
        stepTrack(e.track, target(e), dt);
        if (e.gone && e.track.dots.length === 0) {
          e.group.remove();
          entries.current.delete(key);
        } else {
          draw(e);
        }
      }
      frame = window.requestAnimationFrame(tick);
    };
    frame = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(frame);
  }, []);

  return <g ref={root} pointerEvents="none" data-testid="flow-dots" />;
};
