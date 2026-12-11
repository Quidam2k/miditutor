import { describe, expect, it } from 'vitest';
import {
  addSpot, autoSpots, clearedThisWeek, clusterWindows, countPass, MAX_SPOT_BARS, prune, regroupSpots, removeSpot,
  SECTION_MAX_BARS, sectionWindows, spotAround, spotLabel, undoMerge, type Spot,
} from '../src/renderer/engine/TroubleSpots';

const WHOLE = { first: 1, last: 40 };
const TODAY = '2026-11-18';
const none = new Set<number>();

function passes(spots: Spot[], lap: { first: number; last: number }, n: number, wrong = none, need = 5) {
  let ticked: Spot[] = [];
  for (let i = 0; i < n; i++) {
    const r = countPass(spots, lap, wrong, need, TODAY);
    spots = r.spots;
    ticked = ticked.concat(r.ticked);
  }
  return { spots, ticked };
}

describe('trouble spots', () => {
  it('a spot is its bar and one each side, inside the piece', () => {
    expect(spotAround(30, WHOLE)).toEqual({ first: 29, last: 31 });
    expect(spotAround(1, WHOLE)).toEqual({ first: 1, last: 2 });
    expect(spotAround(40, WHOLE)).toEqual({ first: 39, last: 40 });
  });

  it('adds once, revives a ticked one, removes', () => {
    const one = addSpot([], { first: 31, last: 29 }, TODAY);
    expect(one).toEqual([{ first: 29, last: 31, alone: 0, inContext: 0, added: TODAY }]);
    expect(addSpot(one, { first: 29, last: 31 }, TODAY)).toBe(one);
    const ticked = [{ ...one[0], alone: 5, inContext: 5, ticked: TODAY }];
    expect(addSpot(ticked, one[0], '2026-11-19', true)).toEqual([{ first: 29, last: 31, alone: 0, inContext: 0, added: '2026-11-19', auto: true }]);
    expect(removeSpot(one, { first: 29, last: 31 })).toEqual([]);
  });

  it('comes off only after 5 clean alone AND 5 clean in context (Todd msg 63713)', () => {
    let spots = addSpot([], { first: 29, last: 31 }, TODAY);
    let r = passes(spots, { first: 29, last: 31 }, 7);
    expect(r.spots[0]).toMatchObject({ alone: 7, inContext: 0 });
    expect(r.ticked).toEqual([]);
    // A miss in bar 25 is outside the spot: the pass still counts in context.
    r = passes(r.spots, { first: 21, last: 42 }, 4, new Set([25]));
    expect(r.spots[0]).toMatchObject({ inContext: 4 });
    expect(r.ticked).toEqual([]);
    // A miss in bar 30 is inside: no count.
    r = passes(r.spots, { first: 21, last: 42 }, 1, new Set([30]));
    expect(r.spots[0].inContext).toBe(4);
    r = passes(r.spots, { first: 25, last: 35 }, 1);
    expect(r.ticked).toHaveLength(1);
    expect(r.spots[0].ticked).toBe(TODAY);
    // Ticked spots aren't counted again.
    spots = passes(r.spots, { first: 29, last: 31 }, 3).spots;
    expect(spots[0].alone).toBe(7);
  });

  it('alone needs a clean lap; laps that miss the spot or only overlap it do not count', () => {
    const spots = addSpot([], { first: 29, last: 31 }, TODAY);
    expect(passes(spots, { first: 29, last: 31 }, 1, new Set([29])).spots[0].alone).toBe(0);
    expect(passes(spots, { first: 30, last: 30 }, 1).spots[0].alone).toBe(1);
    expect(passes(spots, { first: 1, last: 10 }, 1).spots[0]).toMatchObject({ alone: 0, inContext: 0 });
    expect(passes(spots, { first: 30, last: 35 }, 1).spots[0]).toMatchObject({ alone: 0, inContext: 0 });
  });

  it('uses the setting: need 2 ticks off sooner', () => {
    const spots = addSpot([], { first: 29, last: 31 }, TODAY);
    const r = passes(passes(spots, { first: 29, last: 31 }, 2, none, 2).spots, { first: 28, last: 32 }, 2, none, 2);
    expect(r.ticked).toHaveLength(1);
  });

  it('keeps ticked spots on show for 7 days', () => {
    const s = (ticked: string) => ({ first: 1, last: 2, alone: 5, inContext: 5, added: '2026-11-01', ticked });
    expect(prune([s('2026-11-11'), s('2026-11-10')], TODAY).map((x) => x.ticked)).toEqual(['2026-11-11']);
  });

  it('auto-adds bars in his range over the threshold, 3 at a time, not twice', () => {
    const bars = [
      { bar: 30, misses: 2, hesitations: 1 }, { bar: 31, misses: 3, hesitations: 0 }, { bar: 10, misses: 9, hesitations: 0 },
      { bar: 34, misses: 1, hesitations: 1 }, { bar: 22, misses: 3, hesitations: 0 }, { bar: 25, misses: 0, hesitations: 4 },
      { bar: 38, misses: 5, hesitations: 0 },
    ];
    const r = autoSpots([], [], bars, { first: 21, last: 42 }, WHOLE, Date.now(), TODAY, () => 0);
    // 10 is outside his range; 34 is under 3. #7805: the 3-5 bar loops round 22, 25 and 30+31 sit at most
    // 4 bars apart, so they join into one 12-bar section (heaviest first); 38 stays its own loop.
    expect(r.added).toEqual([{ first: 21, last: 32 }, { first: 37, last: 39 }]);
    expect(r.spots.every((sp) => sp.auto)).toBe(true);
  });

  it('leaves a spot he removed this week alone unless it got bad again', () => {
    const now = Date.now();
    const bars = [{ bar: 30, misses: 4, hesitations: 0 }];
    const gone = [{ first: 29, last: 31, at: now - 1000 }];
    expect(autoSpots([], gone, bars, WHOLE, WHOLE, now, TODAY, () => 2).added).toEqual([]);
    expect(autoSpots([], gone, bars, WHOLE, WHOLE, now, TODAY, () => 3).added).toEqual([{ first: 29, last: 31 }]);
    const old = [{ first: 29, last: 31, at: now - 8 * 86_400_000 }];
    expect(autoSpots([], old, bars, WHOLE, WHOLE, now, TODAY, () => 0).added).toEqual([{ first: 29, last: 31 }]);
  });

  it('hesitations alone add a spot, anywhere in the piece (#6513)', () => {
    const bars = [{ bar: 5, misses: 0, hesitations: 3 }, { bar: 38, misses: 0, hesitations: 2 }];
    expect(autoSpots([], [], bars, WHOLE, WHOLE, Date.now(), TODAY, () => 0).added).toEqual([{ first: 4, last: 6 }]);
  });

  it('a whole-piece check adds no more than it is allowed (#6513 open cap)', () => {
    const bars = [5, 15, 25, 35].map(bar => ({ bar, misses: 4, hesitations: 0 }));
    expect(autoSpots([], [], bars, WHOLE, WHOLE, Date.now(), TODAY, () => 0, 1).added).toHaveLength(1);
    expect(autoSpots([], [], bars, WHOLE, WHOLE, Date.now(), TODAY, () => 0, 0).added).toEqual([]);
  });

  it('labels', () => {
    const sp = { first: 29, last: 31, alone: 7, inContext: 2, added: TODAY };
    expect(spotLabel(sp, 5)).toBe('Bars 29–31 · alone 5/5 · in context 2/5');
    expect(spotLabel({ ...sp, ticked: '2026-11-08' }, 5)).toBe('✓ Bars 29–31 · off 11/8');
  });

  describe('window rule (#6530, Todd msg 64399)', () => {
    const w = (bar: number, weight = 3) => ({ bar, weight });
    it('a lone rough bar is the bar before, it, and the bar after', () => {
      expect(clusterWindows([w(10)], WHOLE)).toEqual([{ first: 9, last: 11 }]);
      expect(clusterWindows([w(1)], WHOLE)).toEqual([{ first: 1, last: 3 }]);
    });
    it('rough bars close together share one 4-5 bar loop', () => {
      expect(clusterWindows([w(10), w(11)], WHOLE)).toEqual([{ first: 9, last: 12 }]);
      expect(clusterWindows([w(10), w(12)], WHOLE)).toEqual([{ first: 9, last: 13 }]);
      expect(clusterWindows([w(10), w(13)], WHOLE)).toEqual([{ first: 9, last: 11 }, { first: 12, last: 14 }]);
      expect(clusterWindows([w(10), w(11), w(12), w(13), w(14), w(15)], WHOLE).every(s => s.last - s.first + 1 <= 5)).toBe(true);
    });
    it('a heavy bar keeps its own tight loop rather than stretching for a light neighbour', () => {
      expect(clusterWindows([w(10, 10), w(13, 3)], WHOLE)).toEqual([{ first: 9, last: 11 }, { first: 12, last: 14 }]);
    });
    it('far apart bars get separate loops that never overlap', () => {
      const out = clusterWindows([w(10), w(17)], WHOLE);
      expect(out).toEqual([{ first: 9, last: 11 }, { first: 16, last: 18 }]);
    });
    it('windows go around spots he is working on', () => {
      expect(clusterWindows([w(10)], WHOLE, [{ first: 7, last: 9 }])).toEqual([{ first: 10, last: 12 }]);
      expect(clusterWindows([w(9), w(11), w(13)], WHOLE)).toEqual([{ first: 8, last: 12 }, { first: 13, last: 15 }]);
      expect(clusterWindows([w(10)], WHOLE, [{ first: 10, last: 12 }])).toEqual([]);
    });
  });

  describe('merging his overlapping auto spots (Jarvis ruling on plan-back 49759)', () => {
    const auto = (first: number, last: number, extra: Partial<Spot> = {}): Spot =>
      ({ first, last, alone: 0, inContext: 0, added: '2026-11-18', auto: true, ...extra });
    const rough = (bar: number) => ({ bar, misses: 3, hesitations: 0 });
    it('overlapping loose auto spots become one window, keep the least in-context count (#7805), and can be undone', () => {
      const before = [auto(29, 31, { inContext: 4 }), auto(31, 33, { inContext: 10 }), auto(33, 35, { inContext: 2 })];
      const r = autoSpots(before, [], [rough(30), rough(32), rough(34)], WHOLE, WHOLE, 5, TODAY, () => 0, 0);
      expect(r.added).toEqual([]);
      expect(r.merged).toHaveLength(1);
      expect(r.spots).toEqual([{ ...r.merged[0].to, alone: 0, inContext: 2, added: '2026-11-18', auto: true }]);
      expect(r.merged[0].to.last - r.merged[0].to.first + 1).toBeLessThanOrEqual(SECTION_MAX_BARS);
      expect(undoMerge(r.spots, r.merged[0])).toEqual(before);
    });
    it('never touches starred/hand-added spots or ones he has started on', () => {
      const hand = { first: 29, last: 31, alone: 0, inContext: 0, added: TODAY };
      const started = auto(32, 34, { alone: 2 });
      const r = autoSpots([hand, started], [], [rough(30), rough(33)], WHOLE, WHOLE, 5, TODAY, () => 0);
      expect(r.spots).toEqual([hand, started]);
      expect(r.merged).toEqual([]);
    });
    it('a loose spot that already covers its rough bars stays put (no churn)', () => {
      const one = [auto(29, 31)];
      const r = autoSpots(one, [], [rough(30)], WHOLE, WHOLE, 5, TODAY, () => 0);
      expect(r.spots).toBe(one);
      expect(r.merged).toEqual([]);
    });
  });

  describe('#7805 sections (Todd msg 75684)', () => {
    const auto = (first: number, last: number, extra: Partial<Spot> = {}): Spot =>
      ({ first, last, alone: 0, inContext: 0, added: '2026-11-18', auto: true, ...extra });
    const rough = (bar: number, n = 3) => ({ bar, misses: n, hesitations: 0 });

    it('windows with up to 4 bars between them join, up to 12 bars; a blocked span in the gap keeps them apart', () => {
      expect(sectionWindows([{ first: 16, last: 18 }, { first: 9, last: 11 }])).toEqual([{ first: 9, last: 18 }]);
      expect(sectionWindows([{ first: 9, last: 11 }, { first: 17, last: 19 }])).toEqual([{ first: 9, last: 11 }, { first: 17, last: 19 }]);
      expect(sectionWindows([{ first: 1, last: 3 }, { first: 6, last: 8 }, { first: 11, last: 13 }]))
        .toEqual([{ first: 1, last: 8 }, { first: 11, last: 13 }]);
      expect(sectionWindows([{ first: 9, last: 11 }, { first: 15, last: 17 }], [{ first: 13, last: 13 }]))
        .toEqual([{ first: 9, last: 11 }, { first: 15, last: 17 }]);
    });

    it("Sorcerer's bars 17, 18 and 20 are one section; 10 and 15 one more", () => {
      expect(autoSpots([], [], [rough(17), rough(18), rough(20)], WHOLE, WHOLE, 5, TODAY, () => 0).added)
        .toEqual([{ first: 16, last: 22 }]);
      expect(autoSpots([], [], [rough(10), rough(15)], WHOLE, WHOLE, 5, TODAY, () => 0).added)
        .toEqual([{ first: 9, last: 16 }]);
    });

    it('mid-session (join off) a loose spot stays as it is and new loops go around it', () => {
      const loose = auto(29, 31);
      const r = autoSpots([loose], [], [rough(30), rough(33)], WHOLE, WHOLE, 5, TODAY, () => 0, 3, false);
      expect(r.merged).toEqual([]);
      expect(r.spots[0]).toBe(loose);
      expect(r.added.every((w) => w.first > 31)).toBe(true);
    });

    it('on piece open, started auto spots join: alone keeps what was left, in context the least', () => {
      const before = [auto(16, 18, { alone: 4, inContext: 2 }), auto(20, 22, { alone: 4, inContext: 3 })];
      const r = regroupSpots(before, 5, 7);
      expect(r.spots).toEqual([{ first: 16, last: 22, alone: 3, inContext: 2, added: '2026-11-18', auto: true }]);
      expect(r.merged).toEqual([{ at: 7, from: before, to: { first: 16, last: 22 } }]);
      expect(undoMerge(r.spots, r.merged[0])).toEqual(before);
      expect(regroupSpots([auto(1, 3), auto(5, 7)], 5, 7).spots[0]).toMatchObject({ first: 1, last: 7, alone: 0 });
    });

    it('a hand-added spot in the gap, ticked spots and far spots are left alone', () => {
      const hand = { first: 19, last: 19, alone: 0, inContext: 0, added: TODAY };
      const two = [auto(16, 18), hand, auto(20, 22)];
      expect(regroupSpots(two, 5, 7)).toEqual({ spots: two, merged: [] });
      const ticked = [auto(16, 18, { ticked: TODAY }), auto(20, 22)];
      expect(regroupSpots(ticked, 5, 7).merged).toEqual([]);
      expect(regroupSpots([auto(1, 3), auto(20, 22)], 5, 7).merged).toEqual([]);
    });

    it('a section counts a lap alone only if it covers all but 2 of its bars', () => {
      const sec = [auto(10, 21)];
      expect(passes(sec, { first: 14, last: 16 }, 1).spots[0].alone).toBe(0);
      expect(passes(sec, { first: 11, last: 20 }, 1).spots[0].alone).toBe(1);
      // A short spot keeps today's rule.
      expect(MAX_SPOT_BARS).toBe(5);
      expect(passes([auto(10, 14)], { first: 12, last: 12 }, 1).spots[0].alone).toBe(1);
    });

    // Karen: joining must never cost him more laps than the separate spots would have.
    it('clearing a section never takes more laps than clearing its spots', () => {
      const lapsToClear = (spots: Spot[], loops: { first: number; last: number }[]) => {
        let laps = 0;
        let cur = spots;
        for (const loop of loops) {
          const i = cur.findIndex((s) => s.first === loop.first && s.last === loop.last);
          while (cur[i].alone < 5) { cur = passes(cur, loop, 1).spots; laps++; }
        }
        while (cur.some((s) => !s.ticked)) { cur = passes(cur, WHOLE, 1).spots; laps++; }
        return laps;
      };
      const sets: Partial<Spot>[][] = [
        [{}, {}, {}],
        [{ alone: 2, inContext: 1 }, { alone: 3, inContext: 4 }, {}],
        [{ alone: 4, inContext: 4 }, { alone: 4, inContext: 3 }, { alone: 5, inContext: 2 }],
        [{ alone: 5, inContext: 0 }, { alone: 5, inContext: 5 }],
      ];
      for (const set of sets) {
        const members = set.map((x, k) => auto(10 + 4 * k, 12 + 4 * k, x));
        const separate = lapsToClear(members, members);
        const { spots } = regroupSpots(members, 5, 7);
        expect(spots).toHaveLength(1);
        const joined = lapsToClear(spots, spots);
        expect(joined).toBeLessThanOrEqual(separate);
      }
    });

    it('a section is never swallowed and shrunk by a small window at its edge (review 12/11)', () => {
      const sec = auto(8, 19);
      const r = autoSpots([sec], [], [rough(7), rough(21)], WHOLE, WHOLE, 5, TODAY, () => 0);
      expect(r.spots).toContainEqual(sec);
      expect(r.merged).toEqual([]);
    });

    it('a join he undid is not made again on the next open', () => {
      const two = [auto(16, 18, { alone: 2 }), auto(20, 22, { alone: 1 })];
      const unjoined = [{ first: 16, last: 22, at: 1 }];
      expect(regroupSpots(two, 5, 7, unjoined)).toEqual({ spots: two, merged: [] });
      const loose = [auto(16, 18), auto(20, 22)];
      const r = autoSpots(loose, [], [rough(17), rough(21)], WHOLE, WHOLE, 5, TODAY, () => 0, 3, true, unjoined);
      expect(r.merged).toEqual([]);
      expect(r.spots).toEqual(loose);
    });

    it('counts spots cleared this week across pieces', () => {
      const all = {
        a: [auto(1, 3, { ticked: '2026-11-17' }), auto(5, 7)],
        b: [auto(1, 3, { ticked: '2026-11-12' }), auto(9, 11, { ticked: '2026-11-01' })],
      };
      expect(clearedThisWeek(all, TODAY)).toBe(2);
    });
  });
});
