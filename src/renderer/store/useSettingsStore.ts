import { addRun, runsToday, type DrillRuns } from '../engine/Homework';
import { create } from 'zustand';
import type { Reaction } from '../engine/TempoClimb';
import { EYES_UP_START_MS, EyesUpMode } from '../engine/EyesUp';
import { GRAZE_MS } from '../engine/ScoreFollower';
import { starsOf, toggleSpan } from '../engine/OutwardChunk';
import type { AdviceQuiet, AdviceRule } from '../engine/Advice';
import { quietToday } from '../engine/Advice';
import { removeSpot, SPOT_KEEP_DAYS, undoMerge, type Dismissed, type Spot, type SpotMerge, type Unjoined } from '../engine/TroubleSpots';
import { NOTE_CLEAN } from '../engine/NoteOutward';
import type { SwingMode } from '../engine/Swing';
import { persist } from 'zustand/middleware';
import { Clef } from '../types/music';
import { ExerciseType } from '../types/exercise';
import type { TrainerClef } from '../engine/NoteTrainer';
import type { MissKind } from '../audio/missKinds';
import type { PianoId } from '../audio/pianoPacks';
import { thisCopy } from '../thisCopy';
import type { SessionSnapshot } from '../components/score/sessionSnapshot';

/** Strip = one long line of music, current beat centred (#5153); pages / scroll (#5137). */
export type ScoreLayout = 'strip' | 'pages' | 'scroll';

interface SettingsState {
  clef: Clef;
  exerciseType: ExerciseType;
  audioEnabled: boolean;
  showNoteNames: boolean;
  showKeyboard: boolean;
  scoreLayout: ScoreLayout;
  /** #6373: the layout P flips back to from Pages (the one he was on before Pages). */
  layoutBeforePages: Exclude<ScoreLayout, 'pages'>;
  /** Score-tab pieces pinned to the top of the list, by displayed title (#9610). */
  favoritePieces: string[];
  /** Version group slug -> the file of the version he last switched to (#9627). */
  pieceVersions: Record<string, string>;
  /** Interval drill: right answers today toward JP's 10 a day (local date, YYYY-MM-DD). */
  intervalGoal: { day: string; correct: number };
  /** Homework item id -> local day he last finished it on the keyboard (#5058). */
  homeworkPracticed: Record<string, string>;
  /** #10133 Build backwards: clean laps each chunk needs, e.g. "3,5" (3 first, then 5). */
  backwardTargets: string;
  /** #8585 Build outward: what it adds each time, and the clean laps it takes note by note. */
  growBy: 'bar' | 'note';
  noteClean: number;
  /** #10160: the Score tab's piece at last look (id, and its title for a pushed piece). */
  lastPiece: { id: string; label: string } | null;
  /** #10162: the tab he was on, so a restart reopens it. */
  lastView: string;
  /** #5259: the last overall loop he set on each piece, by displayed title. */
  pieceLoops: Record<string, { first: number; last: number }>;
  /** #6371: bar ranges he starred on each piece, by displayed title (at most MAX_STARS). */
  pieceStars: Record<string, { first: number; last: number }[]>;
  /** #6460: trouble spots per piece (title), and spots he removed (so auto-add leaves them be). */
  troubleSpots: Record<string, Spot[]>;
  spotDismissed: Record<string, Dismissed[]>;
  // #6530: auto spots the window rule merged, newest last (last 10 per piece), so a merge can be undone.
  spotMerges: Record<string, SpotMerge[]>;
  /** #7805: teacher bar ranges he took off the Loops list, per piece, as "<lesson date>:<first>-<last>". */
  jpHidden: Record<string, string[]>;
  /** #7805: joins he undid, per piece (last 10, a week), so the next open doesn't join them again. */
  spotUnjoined: Record<string, Unjoined[]>;
  /** #6460: clean loops alone AND clean passes in context it takes to clear a spot (Todd: 5). */
  spotClean: number;
  /** #5259: the piece list shows only favorites (and the piece on screen). */
  favoritesOnly: boolean;
  /** #5260 note trainer: which clef(s) it draws from; #10262: accidentals on = the Keys toggle. */
  trainerClef: TrainerClef;
  trainerAccidentals: boolean;
  /** #5652 A: Notes asks only the ladder's notes, landmarks first. */
  trainerLadder: boolean;
  /** #5652 J: Intervals asks him to name the interval (JP's "require quality"). */
  intervalNameIt: boolean;
  /** #10262 Sight-read: pieces he marked simple, by displayed title. */
  simplePieces: string[];
  /** Times Sight-read has picked each piece, by displayed title. */
  sightDrilled: Record<string, number>;
  /** The piece Sight-read last opened, while he's still on it. */
  sightReadPiece: string | null;
  /** #11354 Fresh tune: the key he is drilling ("G", lower-case = minor) and the tunes he has had. */
  freshKey: string;
  freshSeen: string[];
  /** The drill he left for Sight-read, by piece id; going back to the piece puts it back. */
  parkedDrills: Record<string, SessionSnapshot>;
  /** #10254: the wheel off a note in Strip moves the other way. */
  reverseWheel: boolean;
  /** #7425: Two pages turns one page at a time as he plays (1-2, 2-3, 3-4, like his binder), so the
   *  next line is always in view; 'spread' = the old whole-spread turn (1-2, 3-4). */
  pageTurn: 'page' | 'spread';
  /** #6369: off (default) = the strip's wheel only looks; on = it moves his place a note per notch. */
  wheelSteps: boolean;
  /** #6105: opt-in, off by default: after a 20 s pause in playing, one on-screen line to check wrists and hand position. */
  wristReminder: boolean;
  /** #5516: a key this many ms after the strike that finished a step is a graze (0 = off). */
  grazeMs: number;
  /** #5516: keys softer than this velocity are strays (0 = off). */
  minVelocity: number;
  /** #5522: hold the display awake while he plays; let go 15 min after the last note. */
  keepAwake: boolean;
  /** #5519: the keyboard's green keys show for a lap's first bar, then only on a hesitation. */
  trainingWheels: boolean;
  /** #11354: Fresh tunes and Sight-read picks start with no hints; a miss brings them back. */
  hintsOffNew: boolean;
  /** JP 10/9: before reading in a new key, play its sharps or flats (Notes Keys mode, new pieces in Score). */
  keyFirst: boolean;
  /** #5652 B Eyes up in Notes: the note hides after a window ('timer') or on the pedal ('pedal'). */
  eyesUp: EyesUpMode;
  /** The timer window now; shrinks as he gets faster, grows after a miss. */
  eyesUpMs: number;
  /** #5652 C Read ahead (experimental): the notes at the cursor blank out, so they must be read in advance. */
  readAhead: boolean;
  /** #5652 K Keep going: a click on every beat, and +4 after a clean lap (JP 9/11). */
  keepClick: boolean;
  keepStepUp: boolean;
  /** #6530 C tempo climb: on for Keep going, how fast it reacts, the target per piece, and the Roland's own click (opt-in). */
  climbOn: boolean;
  climbReaction: Reaction;
  climbTargets: Record<string, number>;
  rolandClick: boolean;
  /** #6530 E: the tutor's own advice banners (Practice settings "Tutor advice"), and the rules he said "Not today" to. */
  adviceOn: boolean;
  adviceQuiet: AdviceQuiet;
  quietAdvice: (rule: AdviceRule, day: string) => void;
  /** #8586: swing per piece title (none = Auto, as the score is marked), and the day its "came out even" line last showed. */
  swingMode: Record<string, SwingMode>;
  swingSaid: Record<string, string>;
  setSwingMode: (title: string, mode: SwingMode) => void;
  sayingSwing: (title: string, day: string) => void;
  /** Keep going's tempo per piece, so he picks up where he left off. */
  keepBpms: Record<string, number>;
  /** #5521 clean-run celebrations, each on its own: a ding per clean lap, a glow wave, a finale. */
  celebrateChime: boolean;
  celebrateWave: boolean;
  celebrateFinale: boolean;
  /** #7230: no loop, the piece played to its end, fingers lifted: back to bar 1 after a beat. */
  wrapAtEnd: boolean;
  /** #7229: after a note held over a beat, the green column glides across at his pace (off = jump as before). */
  glideHeld: boolean;
  /** #5566: a very faint tick the moment a lap stops being clean. */
  missSound: boolean;
  /** #6047: how loud the miss sound is, 0-200 (100 = its full level, above it is limited headroom, #5799). */
  missVolume: number;
  /** #5799: which miss sound: click, buzz or knock. */
  missKind: MissKind;
  /** #5381: "Play it for me" sounds in the app (sampled piano) or on his piano itself over USB MIDI. */
  playOn: 'app' | 'piano';
  /** #6294: the tutor sounds his keys (a keyboard with no sound of its own); null = this machine's default. */
  soundKeys: boolean | null;
  /** #6294: the piano for his keys and Play it for me in the app; null = this machine's default. */
  pianoSound: PianoId | null;
  /** #5624: the notes to play now on a scrap of staff just above the keyboard. */
  miniStaff: boolean;
  /** #5630: the wheel over a note on the score changes its finger. Off: only over a key. */
  scoreWheelFingers: boolean;
  /** #5630: the wheel over a key on the keyboard changes that note's finger. */
  keyWheelFingers: boolean;
  /** #5657: Pages and Scroll number every bar, not just the bar starting each line. */
  everyBarNumbers: boolean;
  /** #6055: Strip fits the zoom to the music's ink (big notes). Off: the older box fit. */
  stripFitInk: boolean;
  /** #6086: he has dismissed (or got through) Block's how-to card; the "?" brings it back. */
  blockTipSeen: boolean;
  /** #6598: he has dismissed Climb's how-to card; the "?" beside Climb brings it back. */
  climbTipSeen: boolean;

  /** Set any of the plain number/boolean preferences above. */
  setPrefs: (prefs: Partial<Pick<SettingsState, PrefKey>>) => void;
  setReverseWheel: (on: boolean) => void;
  setPageTurn: (turn: 'page' | 'spread') => void;
  setWheelSteps: (on: boolean) => void;
  toggleSimplePiece: (title: string) => void;
  markSightRead: (id: string, title: string) => void;
  setFreshKey: (key: string) => void;
  markFreshSeen: (id: string) => void;
  clearSightRead: () => void;
  parkDrill: (snapshot: SessionSnapshot) => void;
  unparkDrill: (id: string) => void;
  setTrainerClef: (clef: TrainerClef) => void;
  setTrainerAccidentals: (on: boolean) => void;
  setTrainerLadder: (on: boolean) => void;
  setIntervalNameIt: (on: boolean) => void;
  setClef: (clef: Clef) => void;
  setExerciseType: (type: ExerciseType) => void;
  setAudioEnabled: (enabled: boolean) => void;
  setShowKeyboard: (show: boolean) => void;
  setShowNoteNames: (show: boolean) => void;
  setScoreLayout: (layout: ScoreLayout) => void;
  /** #6373: P: Pages, or back to the layout he came from. */
  togglePages: () => void;
  setBackwardTargets: (text: string) => void;
  setGrowBy: (by: 'bar' | 'note') => void;
  setNoteClean: (n: number) => void;
  setLastPiece: (piece: { id: string; label: string }) => void;
  setLastView: (view: string) => void;
  setPieceLoop: (title: string, bars: { first: number; last: number }) => void;
  toggleStar: (title: string, bars: { first: number; last: number }) => void;
  setSpots: (title: string, spots: Spot[]) => void;
  logMerges: (title: string, merges: SpotMerge[]) => void;
  undoLastMerge: (title: string) => SpotMerge | null;
  hideJp: (title: string, key: string) => void;
  dismissSpot: (title: string, span: { first: number; last: number }, keep?: boolean) => void;
  setKeepBpm: (title: string, bpm: number) => void;
  setClimbTarget: (title: string, bpm: number) => void;
  setFavoritesOnly: (on: boolean) => void;
  toggleFavoritePiece: (title: string) => void;
  setPieceVersion: (slug: string, file: string) => void;
  countIntervalCorrect: () => void;
  /** #8834: today's times through each drill; the item is ticked when it reaches its goal. */
  drillRuns: DrillRuns;
  countHomeworkRun: (id: string, goal: number) => void;
}

export type PrefKey = 'grazeMs' | 'minVelocity' | 'keepAwake' | 'trainingWheels' | 'hintsOffNew' | 'keyFirst' | 'eyesUp' | 'eyesUpMs' | 'readAhead' | 'keepClick' | 'keepStepUp' | 'climbOn' | 'climbReaction' | 'rolandClick' | 'adviceOn' | 'celebrateChime' | 'celebrateWave' | 'celebrateFinale' | 'wrapAtEnd' | 'glideHeld' | 'missSound' | 'missVolume' | 'missKind' | 'playOn' | 'soundKeys' | 'pianoSound' | 'miniStaff' | 'scoreWheelFingers' | 'keyWheelFingers' | 'everyBarNumbers' | 'stripFitInk' | 'blockTipSeen' | 'climbTipSeen' | 'wristReminder' | 'spotClean'; // #7230: + wrapAtEnd; #7229: + glideHeld

/** Today's date on this machine's clock (Pacific on Pinocchio), so the goal resets at local midnight. */
export function localDay(now = new Date()): string {
  return now.toLocaleDateString('en-CA');
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set, get) => ({
      clef: 'treble',
      exerciseType: 'note-identification',
      showKeyboard: true,
      // He plays the notes himself; the tutor only sounds when he asks (#5059).
      audioEnabled: false,
      showNoteNames: false,
      scoreLayout: 'strip',
      layoutBeforePages: 'strip',
      favoritePieces: [],
      pieceVersions: {},
      intervalGoal: { day: '', correct: 0 },
      homeworkPracticed: {},
      drillRuns: { day: '', counts: {} },
      backwardTargets: '3,5',
      growBy: 'bar',
      noteClean: NOTE_CLEAN,
      lastPiece: null,
      lastView: 'practice',
      pieceLoops: {},
      pieceStars: {},
      troubleSpots: {},
      spotDismissed: {},
      spotMerges: {},
      jpHidden: {},
      spotUnjoined: {},
      spotClean: 5,
      favoritesOnly: false,
      trainerClef: 'treble',
      trainerAccidentals: true,
      trainerLadder: false,
      intervalNameIt: true,
      simplePieces: [],
      sightDrilled: {},
      sightReadPiece: null,
      freshKey: 'C',
      freshSeen: [],
      parkedDrills: {},
      reverseWheel: false,
      pageTurn: 'page',
      wheelSteps: false,
      wristReminder: false,
      grazeMs: GRAZE_MS,
      minVelocity: 0,
      keepAwake: true,
      trainingWheels: false,
      hintsOffNew: true,
      keyFirst: true,
      eyesUp: 'off',
      eyesUpMs: EYES_UP_START_MS,
      readAhead: false,
      keepClick: true,
      keepStepUp: true,
      climbOn: false,
      climbReaction: 'normal',
      climbTargets: {},
      rolandClick: false,
      adviceOn: true,
      adviceQuiet: {},
      quietAdvice: (rule, day) => set((s) => ({ adviceQuiet: quietToday(s.adviceQuiet, rule, day) })),
      swingMode: {},
      swingSaid: {},
      setSwingMode: (title, mode) => set((s) => ({ swingMode: { ...s.swingMode, [title]: mode } })),
      sayingSwing: (title, day) => set((s) => ({ swingSaid: { ...s.swingSaid, [title]: day } })),
      keepBpms: {},
      celebrateChime: true,
      celebrateWave: false,
      celebrateFinale: true,
      wrapAtEnd: true, // #7230
      glideHeld: true, // #7229
      missSound: true,
      missVolume: 100,
      missKind: 'click',
      playOn: 'app', // #5381: App until he has heard the piano route
      soundKeys: null,
      pianoSound: null,
      miniStaff: true,
      scoreWheelFingers: false,
      keyWheelFingers: true,
      everyBarNumbers: true,
      stripFitInk: true,
      blockTipSeen: false,
      climbTipSeen: false,
      setPrefs: (prefs) => set(prefs),
      setReverseWheel: (on) => set({ reverseWheel: on }),
      setPageTurn: (turn) => set({ pageTurn: turn }),
      setWheelSteps: (on) => set({ wheelSteps: on }),

      toggleSimplePiece: (title) =>
        set((s) => ({
          simplePieces: s.simplePieces.includes(title)
            ? s.simplePieces.filter((t) => t !== title)
            : [...s.simplePieces, title],
        })),
      markSightRead: (id, title) =>
        set((s) => ({
          sightReadPiece: id,
          sightDrilled: { ...s.sightDrilled, [title]: (s.sightDrilled[title] ?? 0) + 1 },
        })),
      clearSightRead: () => set({ sightReadPiece: null }),
      setFreshKey: (freshKey) => set({ freshKey }),
      markFreshSeen: (id) => set((s) => ({ freshSeen: s.freshSeen.includes(id) ? s.freshSeen : [...s.freshSeen, id] })),
      parkDrill: (snapshot) => set((s) => ({ parkedDrills: { ...s.parkedDrills, [snapshot.pieceId]: snapshot } })),
      unparkDrill: (id) =>
        set((s) => {
          const { [id]: _gone, ...rest } = s.parkedDrills;
          return { parkedDrills: rest };
        }),
      setTrainerClef: (clef) => set({ trainerClef: clef }),
      setTrainerAccidentals: (on) => set({ trainerAccidentals: on }),
      setTrainerLadder: (on) => set({ trainerLadder: on }),
      setIntervalNameIt: (on) => set({ intervalNameIt: on }),
      setClef: (clef) => set({ clef }),
      setShowKeyboard: (show) => set({ showKeyboard: show }),
      setExerciseType: (type) => set({ exerciseType: type }),
      setAudioEnabled: (enabled) => set({ audioEnabled: enabled }),
      setShowNoteNames: (show) => set({ showNoteNames: show }),
      setScoreLayout: (layout) =>
        set((s) => (layout === 'pages' && s.scoreLayout !== 'pages'
          ? { scoreLayout: layout, layoutBeforePages: s.scoreLayout }
          : { scoreLayout: layout })),
      togglePages: () =>
        set((s) => (s.scoreLayout === 'pages'
          ? { scoreLayout: s.layoutBeforePages ?? 'strip' }
          : { scoreLayout: 'pages', layoutBeforePages: s.scoreLayout })),
      setBackwardTargets: (text) => set({ backwardTargets: text }),
      setGrowBy: (by) => set({ growBy: by }),
      setNoteClean: (n) => set({ noteClean: n }),
      setLastPiece: (piece) => set({ lastPiece: piece }),
      setLastView: (view) => set({ lastView: view }),
      setPieceLoop: (title, bars) => set((s) => ({ pieceLoops: { ...s.pieceLoops, [title]: bars } })),
      toggleStar: (title, bars) =>
        set((s) => ({ pieceStars: { ...s.pieceStars, [title]: toggleSpan(starsOf(s.pieceStars, title), bars) } })),
      setSpots: (title, spots) => set((s) => ({ troubleSpots: { ...s.troubleSpots, [title]: spots } })),
      logMerges: (title, merges) =>
        set((s) => ({ spotMerges: { ...s.spotMerges, [title]: [...own<SpotMerge>(s.spotMerges, title), ...merges].slice(-10) } })),
      hideJp: (title, key) =>
        set((s) => ({ jpHidden: { ...s.jpHidden, [title]: [...own<string>(s.jpHidden, title).filter((k) => k !== key), key].slice(-20) } })),
      undoLastMerge: (title) => {
        const list = own<SpotMerge>(get().spotMerges, title);
        const last = list[list.length - 1];
        if (!last) return null;
        set((s) => ({
          troubleSpots: { ...s.troubleSpots, [title]: undoMerge(own(s.troubleSpots, title), last) },
          spotMerges: { ...s.spotMerges, [title]: list.slice(0, -1) },
          spotUnjoined: {
            ...s.spotUnjoined,
            [title]: [...own<Unjoined>(s.spotUnjoined, title).filter((u) => Date.now() - u.at < SPOT_KEEP_DAYS * 86_400_000),
              { ...last.to, at: Date.now() }].slice(-10),
          },
        }));
        return last;
      },
      // keep: a ticked-off spot stays on show; only the misses before now stop it coming straight back.
      dismissSpot: (title, span, keep = false) =>
        set((s) => ({
          troubleSpots: keep ? s.troubleSpots : { ...s.troubleSpots, [title]: removeSpot(own(s.troubleSpots, title), span) },
          spotDismissed: {
            ...s.spotDismissed,
            [title]: [...own(s.spotDismissed, title).filter((d) => Date.now() - d.at < SPOT_KEEP_DAYS * 86_400_000), { ...span, at: Date.now() }],
          },
        })),
      setKeepBpm: (title, bpm) => set((s) => ({ keepBpms: { ...s.keepBpms, [title]: bpm } })),
      setClimbTarget: (title, bpm) => set((s) => ({ climbTargets: { ...s.climbTargets, [title]: bpm } })),
      setFavoritesOnly: (on) => set({ favoritesOnly: on }),
      toggleFavoritePiece: (title) =>
        set((s) => ({
          favoritePieces: s.favoritePieces.includes(title)
            ? s.favoritePieces.filter((t) => t !== title)
            : [...s.favoritePieces, title],
        })),
      setPieceVersion: (slug, file) => set((s) => ({ pieceVersions: { ...s.pieceVersions, [slug]: file } })),
      countIntervalCorrect: () =>
        set((s) => {
          const day = localDay();
          return { intervalGoal: { day, correct: (s.intervalGoal.day === day ? s.intervalGoal.correct : 0) + 1 } };
        }),
      countHomeworkRun: (id, goal) =>
        set((s) => {
          const day = localDay();
          const drillRuns = addRun(s.drillRuns, id, day);
          return runsToday(drillRuns, id, day) < goal
            ? { drillRuns }
            : { drillRuns, homeworkPracticed: { ...s.homeworkPracticed, [id]: day } };
        }),
    }),
    {
      name: 'miditutor-settings',
      // v1 (#5059): Audio now defaults OFF; turn off the ON every earlier install saved.
      // v2 (#5153): he asked for the strip layout as the default; move him to it once.
      version: 2,
      migrate: (persisted, version) => {
        let state = persisted as Partial<SettingsState>;
        if (version < 1) state = { ...state, audioEnabled: false };
        if (version < 2) state = { ...state, scoreLayout: 'strip' };
        return state as SettingsState;
      },
    },
  ),
);

/** #6294: his choice, or this machine's default: silent keys and the built-in piano, unless its copy.json says otherwise. */
export const soundsKeys = (s: Pick<SettingsState, 'soundKeys'>) => s.soundKeys ?? thisCopy().soundKeys ?? false;
export const pianoChoice = (s: Pick<SettingsState, 'pianoSound'>): PianoId => s.pianoSound ?? (thisCopy().piano as PianoId | undefined) ?? 'mac';

/** A per-piece list by title (an own key only: a piece called "constructor" has none). */
export function own<T>(all: Record<string, T[]>, title: string): T[] {
  return Object.hasOwn(all, title) ? all[title] : [];
}
