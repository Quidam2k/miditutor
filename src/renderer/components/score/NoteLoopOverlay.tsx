// #8585 Build outward note by note: a ring on every note it loops now, thicker on the pair it started from.
export interface NoteRing { x: number; y: number; r: number; start: boolean }

export function NoteLoopOverlay({ rings }: { rings: NoteRing[] }) {
  return (
    <svg className="pointer-events-none absolute inset-0 h-full w-full overflow-visible" data-testid="note-loop-overlay">
      {rings.map((c, i) => (
        <circle key={i} cx={c.x} cy={c.y} r={c.r} fill="none" stroke="#ca8a04" strokeWidth={c.start ? 3 : 1.5} strokeOpacity={0.9} data-testid="note-ring" data-start={c.start} />
      ))}
    </svg>
  );
}
