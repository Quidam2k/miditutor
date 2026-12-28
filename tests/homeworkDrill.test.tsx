import * as React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { HomeworkExercise } from '../src/renderer/components/exercise/HomeworkExercise';
import { localDay, useSettingsStore } from '../src/renderer/store/useSettingsStore';
import { useMidiStore } from '../src/renderer/store/useMidiStore';
import { runsToday, scaleOffsets, type Homework, type HomeworkItem } from '../src/renderer/engine/Homework';

// #8834: the drill screens, run with no DOM: a few hooks handed to React, enough to click and play.
type Props = Record<string, unknown> & { children?: unknown };
type Element = { type: unknown; key: string | null; props: Props };
const internals = (React as unknown as { __CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: { H: unknown } })
  .__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE;

interface Slot { value?: unknown; deps?: unknown[]; cleanup?: void | (() => void) }

function mount(root: unknown) {
  const instances = new Map<string, Slot[]>();
  let hosts: Element[] = [];
  let dirty = true;
  const same = (a?: unknown[], b?: unknown[]) => !!a && !!b && a.length === b.length && a.every((v, i) => Object.is(v, b[i]));
  const drop = (slots: Slot[]) => slots.forEach((s) => s.cleanup?.());

  function render() {
    dirty = false;
    hosts = [];
    const seen = new Set<string>();
    const effects: (() => void)[] = [];
    const walk = (node: unknown, path: string) => {
      if (Array.isArray(node)) return node.forEach((n, i) => walk(n, `${path}/${(n as Element)?.key ?? i}`));
      if (!node || typeof node !== 'object') return;
      const el = node as Element;
      if (typeof el.type !== 'function') {
        hosts.push(el);
        return walk(el.props.children, `${path}>`);
      }
      const id = `${path}:${el.type.name}:${el.key ?? ''}`;
      seen.add(id);
      const slots = instances.get(id) ?? [];
      instances.set(id, slots);
      let at = 0;
      const slot = () => (slots[at] ??= {}, slots[at++]);
      const memo = <T,>(make: () => T, deps: unknown[]) => {
        const s = slot();
        if (!same(s.deps, deps)) Object.assign(s, { value: make(), deps });
        return s.value as T;
      };
      const effect = (run: () => void | (() => void), deps?: unknown[]) => {
        const s = slot();
        if (same(s.deps, deps)) return;
        s.deps = deps;
        effects.push(() => {
          s.cleanup?.();
          s.cleanup = run();
        });
      };
      internals.H = {
        useState(initial: unknown) {
          const s = slot();
          if (!('value' in s)) s.value = typeof initial === 'function' ? (initial as () => unknown)() : initial;
          return [s.value, (next: unknown) => {
            const value = typeof next === 'function' ? (next as (v: unknown) => unknown)(s.value) : next;
            if (!Object.is(value, s.value)) dirty = true;
            s.value = value;
          }];
        },
        useRef: (initial: unknown) => memo(() => ({ current: initial }), []),
        useMemo: memo,
        useCallback: <T,>(fn: T, deps: unknown[]) => memo(() => fn, deps),
        useEffect: effect,
        useSyncExternalStore(subscribe: (cb: () => void) => () => void, get: () => unknown) {
          effect(() => subscribe(() => (dirty = true)), [subscribe]);
          return get();
        },
        useDebugValue: () => undefined,
      };
      const out = (el.type as (p: Props) => unknown)(el.props);
      internals.H = null;
      walk(out, `${id}>`);
    };
    walk(root, '');
    for (const [id, slots] of instances) {
      if (!seen.has(id)) {
        drop(slots);
        instances.delete(id);
      }
    }
    effects.forEach((run) => run());
  }

  const flush = () => {
    for (let i = 0; dirty && i < 50; i++) render();
  };
  flush();
  const text = (node: unknown): string =>
    Array.isArray(node) ? node.map(text).join('')
      : typeof node === 'string' || typeof node === 'number' ? String(node)
        : node && typeof node === 'object' ? text((node as Element).props.children) : '';
  return {
    flush,
    click(match: (el: Element) => boolean) {
      const el = hosts.find((h) => h.type === 'button' && match(h));
      if (!el) throw new Error('no such button');
      (el.props.onClick as () => void)();
      flush();
    },
    says: (words: string) => hosts.some((h) => text(h).includes(words)),
    unmount: () => instances.forEach(drop),
    text,
  };
}

let app: ReturnType<typeof mount>;

async function open(item: HomeworkItem) {
  const homework = { date: '2026-12-01', items: [item] } as Homework;
  vi.stubGlobal('window', { tutorBridge: { getHomework: () => Promise.resolve(homework) } });
  app = mount(React.createElement(HomeworkExercise));
  await vi.advanceTimersByTimeAsync(0);
  app.flush();
  app.click((h) => app.text(h).includes(item.label));
}

const press = (held: number[], note?: number) => {
  useMidiStore.setState({
    held: new Set(held),
    ...(note === undefined ? {} : { lastNoteOn: { note, velocity: 80, timestamp: Date.now() } as never }),
  });
  app.flush();
};
const wait = async () => {
  await vi.advanceTimersByTimeAsync(1200);
  app.flush();
};
const runs = (id: string) => runsToday(useSettingsStore.getState().drillRuns, id, localDay());

beforeEach(() => {
  vi.useFakeTimers();
  useSettingsStore.setState({ drillRuns: { day: '', counts: {} }, homeworkPracticed: {} });
});
afterEach(() => {
  app.unmount();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('homework drill screens (#8834)', () => {
  it('does not count again after Restart in the pause that follows the left hand', async () => {
    await open({ id: 's', kind: 'scale', key: 'C', quality: 'major', label: 'C major scale' } as HomeworkItem);
    const hand = () => scaleOffsets('major', 2).forEach((o) => press([48 + o], 48 + o));
    hand();
    await wait();
    hand();
    expect(runs('s')).toBe(1);
    app.click((h) => h.props['data-testid'] === 'scale-restart');
    expect(app.says('Right hand')).toBe(true);
    hand(); // one hand only is not another time through
    await wait();
    expect(runs('s')).toBe(1);
  });

  it('does not count keys still held as another time through a one-triad lesson', async () => {
    await open({ id: 't', kind: 'triads', label: 'Triads', groups: { WWW: ['C'] } } as unknown as HomeworkItem);
    press([60, 64, 67]);
    await wait();
    await wait();
    expect(runs('t')).toBe(1);
    press([]);
    press([60, 64, 67]);
    expect(runs('t')).toBe(2);
  });
});
