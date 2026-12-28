import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { addRun, drillGoal, runsToday } from '../src/renderer/engine/Homework';

// #8834: a scale or chord drill is ticked only after several times through.
describe('drill runs', () => {
  const saved = new Map<string, string>();
  beforeAll(() => {
    const storage = {
      getItem: (k: string) => saved.get(k) ?? null,
      setItem: (k: string, v: string) => void saved.set(k, v),
      removeItem: (k: string) => void saved.delete(k),
    };
    vi.stubGlobal('localStorage', storage);
    vi.stubGlobal('window', { localStorage: storage });
  });
  afterAll(() => vi.unstubAllGlobals());

  // A fresh module load over the same storage: the app started again.
  const start = async () => {
    vi.resetModules();
    return await import('../src/renderer/store/useSettingsStore');
  };

  it('asks for three unless the item says, and starts again each day', () => {
    expect([drillGoal({}), drillGoal({ daily_goal: null }), drillGoal({ daily_goal: 4 })]).toEqual([3, 3, 4]);
    const runs = addRun({ day: 'mon', counts: { a: 2, b: 1 } }, 'a', 'tue');
    expect(runs).toEqual({ day: 'tue', counts: { a: 1 } });
    expect(runsToday(runs, 'a', 'wed')).toBe(0);
  });

  it('keeps a count of 2 over a restart and ticks on the third', async () => {
    let { useSettingsStore, localDay } = await start();
    useSettingsStore.getState().countHomeworkRun('scale-d', 3);
    useSettingsStore.getState().countHomeworkRun('scale-d', 3);
    expect(useSettingsStore.getState().homeworkPracticed['scale-d']).toBeUndefined();
    ({ useSettingsStore, localDay } = await start());
    expect(runsToday(useSettingsStore.getState().drillRuns, 'scale-d', localDay())).toBe(2);
    useSettingsStore.getState().countHomeworkRun('scale-d', 3);
    expect(useSettingsStore.getState().homeworkPracticed['scale-d']).toBe(localDay());
  });

  it('leaves an item ticked under the old rule ticked', async () => {
    const { useSettingsStore, localDay } = await start();
    useSettingsStore.setState({ homeworkPracticed: { old: localDay() } });
    useSettingsStore.getState().countHomeworkRun('old', 3);
    expect(useSettingsStore.getState().homeworkPracticed.old).toBe(localDay());
  });
});
