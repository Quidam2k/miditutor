import { useCallback, useEffect, useRef, useState } from 'react';
import { useMidi } from './components/midi/useMidi';
import { MidiStatus } from './components/midi/MidiStatus';
import { PianoPicker, PianoNotice } from './components/midi/PianoPicker';
import { followPianoSettings } from './audio/keySound';
import { MidiMonitor } from './components/midi/MidiMonitor';
import { VirtualKeyboardDev } from './components/midi/VirtualKeyboardDev';
import { ExerciseView } from './components/exercise/ExerciseView';
import { ScoreView } from './components/score/ScoreView';
import { useTutorBridge } from './components/tutor/useTutorBridge';
import { RecordButton, PIANO_CREDIT } from './components/tutor/RecordButton';
import { TutorButton } from './components/tutor/TutorButton';
import { ReviewView } from './components/review/ReviewView';
import { ScoreErrorBoundary } from './components/ScoreErrorBoundary';
import { TopClock } from './components/TopClock';
import { readStartupSnapshot } from './components/score/sessionSnapshot';
import { PauseButton, PauseBanner } from './components/PauseButton';
import { UpdateButton } from './components/UpdateButton';
import { WristReminder } from './components/WristReminder';
import { useSettingsStore } from './store/useSettingsStore';
import { useMidiStore } from './store/useMidiStore';
import { useTutorStore } from './store/useTutorStore';
import { afterPaint } from './afterPaint';
import { Spinner } from './components/Spinner';

type View = 'practice' | 'monitor' | 'score' | 'review';

const TABS: { id: View; label: string }[] = [
  { id: 'practice', label: 'Practice' },
  { id: 'monitor', label: 'MIDI Monitor' },
  { id: 'score', label: 'Score' },
];
// Scan review (#9664): only on the desk, when main was started with a review library.
const REVIEW_TAB = { id: 'review' as const, label: 'Review' };

export function App() {
  useMidi();
  useEffect(() => followPianoSettings(), []); // #6294
  // #10162: a restart reopens the tab he left (Review is desk-only, so not that one).
  const [view, setView] = useState<View>(() => {
    const last = useSettingsStore.getState().lastView;
    return last === 'monitor' || last === 'score' ? last : 'practice';
  });
  const setLastView = useSettingsStore((s) => s.setLastView);
  useEffect(() => setLastView(view), [view, setLastView]);
  // #5522: main holds the display awake while he plays, unless he turned it off.
  const keepAwake = useSettingsStore((s) => s.keepAwake);
  useEffect(() => window.tutorBridge?.setKeepAwake?.(keepAwake), [keepAwake]);
  const scoreLayout = useSettingsStore((s) => s.scoreLayout);
  const strip = view === 'score' && scoreLayout === 'strip';
  const mainWidth =
    view === 'review' ? 'max-w-7xl'
    : strip ? 'max-w-none min-h-0'
    : view === 'score' && (scoreLayout === 'pages' || scoreLayout === 'scroll') ? 'max-w-none' // #6852: Scroll gets the full width too, so the sticky toolbar is not a half-width strip over the music
    : 'max-w-3xl';
  // Bumped on every click of Practice (or the title) so it always lands on the drill's start screen.
  const [practiceVisit, setPracticeVisit] = useState(0);
  const mainRef = useRef<HTMLElement>(null);
  const [reviewOn, setReviewOn] = useState(false);
  useEffect(() => {
    window.tutorBridge?.reviewInfo?.().then((info) => {
      setReviewOn(info !== null);
      if (info?.startHere) setView('review'); // #8269: the "MidiTutor Review" icon
    }, () => undefined);
  }, []);
  const tabs = reviewOn ? [...TABS, REVIEW_TAB] : TABS;
  const cancelGoRef = useRef<() => void>(() => undefined);
  const [pending, setPending] = useState<View | null>(null);
  const cancelGo = () => {
    cancelGoRef.current();
    setPending(null);
  };
  // A persona pushing a task or piece brings the Score tab forward.
  // #8334: a pushed piece wins over a tab tap still waiting to switch (cancelGo).
  useTutorBridge(useCallback(() => { cancelGo(); setView('score'); }, []));
  useEffect(() => {
    document.title = `MidiTutor ${__APP_VERSION__}`;
    void readStartupSnapshot();
  }, []);
  // #5259: a homework line opens its piece there too.
  const pieceRequested = useTutorStore((s) => s.pieceRequest !== null);
  useEffect(() => {
    if (pieceRequested) {
      cancelGo();
      setView('score');
    }
  }, [pieceRequested]);

  // Every tab click does something visible: switch, back to the top, and Practice restarts (#5058).
  // #5948: a pause never carries over to another screen.
  useEffect(() => useMidiStore.getState().setPaused(false), [view]);
  // #8214: the main process says when the tablet tutor is being played; the next 3 s poll re-pauses after a screen change.
  useEffect(() => window.tutorBridge?.onCommand((cmd) => {
    if (cmd.type === 'tablet-quiet') useMidiStore.getState().setTabletQuiet(cmd.on);
  }), []);
  // #8334: the Score stays mounted (hidden) once opened, so coming back to it is instant instead of
  // laying the whole score out again (2 s at 6x CPU, far longer on the Fire). Hidden, it follows no notes.
  const [scoreOpened, setScoreOpened] = useState(view === 'score');
  if (view === 'score' && !scoreOpened) setScoreOpened(true);
  // #8334: the tapped tab shows it heard him (pressed, spinner) before the new screen is built.
  useEffect(() => () => cancelGoRef.current(), []);
  const go = (next: View) => {
    useMidiStore.getState().setPaused(false); // also when it is the same tab: Practice restarts
    cancelGoRef.current();
    setPending(next);
    cancelGoRef.current = afterPaint(() => {
      if (next === 'practice') setPracticeVisit((n) => n + 1);
      setView(next);
      setPending(null);
      mainRef.current?.scrollTo({ top: 0 });
    });
  };

  return (
    // The page itself never scrolls: <main> does, so the header (and its tabs) stay on screen
    // however far down a score he has gone (#5058).
    // #8256: the tablet copy sets --app-h to the visible height (full screen, on-screen keyboard up),
    // where 100vh was taller than the screen and the page scrolled. Unset on the desk: 100vh as before.
    <div className="bg-gray-950 text-white flex flex-col" style={{ height: 'var(--app-h, 100vh)' }}>
      {/* Header */}
      <header className="flex items-center justify-between gap-4 px-6 py-3 border-b border-gray-800/50">
        <div className="flex items-center gap-6">
          <h1>
            <button
              onClick={() => go('practice')}
              title="Back to Practice"
              className="text-lg font-bold tracking-tight text-indigo-400 hover:text-indigo-300"
            >
              MidiTutor
            </button>
          </h1>
          <nav className="flex items-center gap-1">
            {tabs.map((t) => (
              <button title="Switch to this screen."
                key={t.id}
                onClick={() => go(t.id)}
                aria-busy={pending === t.id ? true : undefined}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-sm font-medium transition-colors ${
                  pending === t.id
                    ? 'bg-indigo-700 text-white'
                    : view === t.id && pending === null
                    ? 'bg-gray-800 text-white'
                    : 'text-gray-400 hover:bg-gray-800/60 hover:text-gray-200'
                }`}
              >
                {t.label}
                {pending === t.id && <Spinner />}
              </button>
            ))}
          </nav>
        </div>
        <TopClock />
        <div className="flex items-center gap-4">
          <PianoPicker inHeader />
          <PauseButton />
          <UpdateButton />
          <TutorButton />
          <RecordButton />
          <MidiStatus />
        </div>
      </header>

      <PauseBanner />
      <PianoNotice />
      <WristReminder />

      {/* Main content */}
      <main ref={mainRef} className="flex-1 min-h-0 overflow-y-auto flex flex-col items-center p-6 gap-6">
        {/* Review puts a full-width scan line beside the score: it gets the wide column. */}
        {/* Pages side by side (#5137) and the strip (#5153) need the whole screen width; the
            strip also fits the screen's height, so it never scrolls the page. */}
        <div
          className={`w-full flex-1 ${mainWidth}`}
        >
          {view === 'practice' && <ExerciseView key={practiceVisit} />}
          {view === 'monitor' && <MidiMonitor />}
          {scoreOpened && (
            // display: contents keeps the Score laid out as before; none hides it without unmounting.
            <div style={{ display: view === 'score' ? 'contents' : 'none' }} data-testid="score-keep">
              <ScoreErrorBoundary key="score"><ScoreView active={view === 'score'} /></ScoreErrorBoundary>
            </div>
          )}
          {view === 'review' && <ScoreErrorBoundary key="review"><ReviewView /></ScoreErrorBoundary>}
        </div>

        {/* DEV-ONLY virtual keyboard: exercise the app without hardware/loopMIDI.
            import.meta.env.DEV is false in packaged builds, so this never ships. */}
        {import.meta.env.DEV && !strip && (
          <div className="w-full max-w-3xl">
            <VirtualKeyboardDev />
          </div>
        )}
      </main>
      <footer className="flex justify-between gap-4 px-6 py-1 text-[10px] text-gray-600">
        <span>{PIANO_CREDIT}</span>
        {/* The title bar can't be seen in full screen. */}
        <span data-testid="app-version">MidiTutor {__APP_VERSION__}</span>
      </footer>
    </div>
  );
}
