import { useEffect, useState } from 'react';
import { FOREIGN_LINE, copyLine, crossedLine, waitingLine, type Crossed, type CopyState, type PieceEdits } from '../../../shared/scoreEdits';

/**
 * #8543: where his fingers and ties stand, in a line or two under the toolbar. New words only come while he isn't
 * playing (`paused`; `edits` only changes then too), so nothing moves under his hands.
 */
export function EditLines({ edits, paused, onSettle }: {
  edits: PieceEdits;
  paused: () => boolean;
  /** He keeps the newer one, or takes the other: either way it is a new edit of that mark. */
  onSettle: (c: Crossed, value: string) => void;
}) {
  const [state, setState] = useState<CopyState | null>(null);
  useEffect(() => {
    const ask = () => {
      if (!paused()) return;
      void window.tutorBridge?.editState?.().then(setState, () => undefined);
    };
    ask();
    const timer = window.setInterval(ask, 15_000);
    return () => window.clearInterval(timer);
  }, [edits]);

  const lines = [edits.foreign ? FOREIGN_LINE : '', waitingLine(edits.waiting), state ? copyLine(state, Date.now()) : ''].filter(Boolean);
  const crossed = edits.crossed[0];
  if (!lines.length && !crossed) return null;
  const button = 'rounded bg-gray-700 px-2 py-0.5 text-sm text-gray-100 hover:bg-gray-600';
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-gray-300" data-testid="edit-lines">
      {crossed && (
        <span className="flex items-center gap-2" data-testid="edit-crossed">
          {crossedLine(crossed)}
          <button className={button} onClick={() => onSettle(crossed, crossed.other.value)}>Swap</button>
          <button className={button} onClick={() => onSettle(crossed, crossed.kept.value)}>OK</button>
        </span>
      )}
      {lines.map((line) => <span key={line}>{line}</span>)}
    </div>
  );
}
