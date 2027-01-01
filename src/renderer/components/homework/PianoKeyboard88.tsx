import { useMemo, type MouseEvent } from 'react';
import { isWhiteKey } from '../../engine/MusicTheory';
import { FINGER_COLOURS } from '../../../shared/fingering';

interface Props {
  green?: ReadonlySet<number>;
  red?: ReadonlySet<number>;
  held?: ReadonlySet<number>;
  /** #5514: keys of a chord held over from before the loop: hold these, don't strike them. */
  tied?: ReadonlySet<number>;
  /** #5519: keys leaving their colour fade over this long (a colour arriving is instant). */
  fadeMs?: number;
  /** Text drawn on a key, e.g. the finger number for a lit key (#5153). */
  labels?: ReadonlyMap<number, string>;
  /** #5562: the finger written for a held-over (tied) key, drawn faint on it. */
  tiedLabels?: ReadonlyMap<number, string>;
  /**
   * Which hand each label belongs to (#11555). Given, every numeral sits on a white badge in the
   * sheet music's colour (#9147): round for the right hand, square for the left. Left out (the
   * one-hand homework strip), numerals keep the old look.
   */
  leftHand?: ReadonlySet<number>;
  /** #9068: keys whose finger is his own, not the score's: blue added, orange changed (else the score's black). */
  origins?: ReadonlyMap<number, 'added' | 'replaced'>;
  /** The key being edited (#10238): outranks every other colour. */
  yellow?: number | null;
  onKeyHover?: (midi: number | null) => void;
  onKeyClick?: (midi: number, ev: MouseEvent) => void;
  heightRatio?: number;
  /** Lowest MIDI note drawn (default 21 = A0). */
  low?: number;
  /** Highest MIDI note drawn (default 108 = C8). */
  high?: number;
}

const WHITE_W = 10;
const BLACK_W = WHITE_W * 0.6;
const OUTLINE = '#475569';

/**
 * #9147: a key's finger number in the sheet music's colours (black score, blue added, orange
 * changed), on a white badge whose shape tells the hands apart. To use another hand marker, change
 * `shape` here; nothing else reads it.
 */
export function keyFingerPaint(origin: 'score' | 'added' | 'replaced', left: boolean) {
  return { numeral: FINGER_COLOURS[origin], badge: '#ffffff', edge: OUTLINE, shape: left ? 'square' : 'round' } as const;
}

interface KeyGeom {
  midi: number;
  x: number;
  white: boolean;
}

/** x positions of every key in low..high; black keys sit centred on the boundary between whites. */
function layout(low: number, high: number): { keys: KeyGeom[]; width: number } {
  const keys: KeyGeom[] = [];
  let whites = 0;
  for (let midi = low; midi <= high; midi++) {
    if (isWhiteKey(midi)) {
      keys.push({ midi, x: whites * WHITE_W, white: true });
      whites++;
    } else {
      keys.push({ midi, x: whites * WHITE_W - BLACK_W / 2, white: false });
    }
  }
  return { keys, width: whites * WHITE_W };
}

/** #5624: where key `midi`'s centre sits across the drawn keyboard, 0-100. */
export function keyCenterPct(midi: number, low = 21, high = 108): number {
  const { keys, width } = layout(low, high);
  const k = keys.find((g) => g.midi === midi);
  return k ? ((k.x + (k.white ? WHITE_W : BLACK_W) / 2) / width) * 100 : 50;
}

/** Display-only 88-key piano that scales to its container; keys light red / green / held. */
export function PianoKeyboard88({ green, red, held, tied, fadeMs, labels, tiedLabels, leftHand, origins, yellow, onKeyHover, onKeyClick, low = 21, high = 108, heightRatio = 7 }: Props) {
  const { keys, width } = useMemo(() => layout(low, high), [low, high]);
  const height = Math.round(width / heightRatio);
  const blackH = height * 0.62;

  const fill = (k: KeyGeom): string => {
    if (yellow === k.midi) return '#ffe600';
    if (red?.has(k.midi)) return '#ef4444';
    if (green?.has(k.midi)) return '#22c55e';
    if (held?.has(k.midi)) return '#818cf8';
    // #8893: the held family (blue-violet), never the green of a key to strike.
    if (tied?.has(k.midi)) return k.white ? '#c7d2fe' : '#3730a3';
    return k.white ? '#f8fafc' : '#111827';
  };
  const originOf = (k: KeyGeom) => origins?.get(k.midi) ?? 'score';
  // Numeral paint: the sheet's colours when hands are known (#9147), else the old rule.
  const numeral = (k: KeyGeom, faint: boolean) => {
    if (leftHand) {
      const left = leftHand.has(k.midi);
      return { fill: keyFingerPaint(originOf(k), left).numeral, 'data-hand': left ? 'L' : 'R' };
    }
    const fill = faint ? (k.white ? '#3730a3' : '#c7d2fe') : k.white || yellow === k.midi ? '#111827' : '#ffffff';
    return { fill, 'data-hand': undefined };
  };
  const badge = (k: KeyGeom, faint: boolean) => {
    if (!leftHand) return null;
    const w = k.white ? WHITE_W : BLACK_W;
    const size = k.white ? WHITE_W * 0.8 : BLACK_W * 0.9;
    const baseline = k.white ? height - WHITE_W * 0.35 : blackH - BLACK_W * 0.3;
    const origin = originOf(k);
    const paint = keyFingerPaint(origin, leftHand.has(k.midi));
    const r = Math.min(w * 0.48, size * 0.6);
    const cx = k.x + w / 2;
    const cy = baseline - size * 0.36;
    const common = {
      fill: paint.badge,
      stroke: paint.edge,
      strokeWidth: 0.4,
      opacity: faint ? 0.6 : undefined,
      pointerEvents: 'none' as const,
      'data-origin': origin,
      'data-shape': paint.shape,
    };
    return paint.shape === 'round'
      ? <circle cx={cx} cy={cy} r={r} {...common} />
      : <rect x={cx - r * 0.9} y={cy - r * 0.9} width={r * 1.8} height={r * 1.8} {...common} />;
  };
  const middleC = keys.find((k) => k.midi === 60);
  // Only a strip that edits notes reacts to the pointer.
  const events = (k: KeyGeom) => {
    // A transition follows the new style: only a key going back to plain fades (#5519).
    const plain = fill(k) === (k.white ? '#f8fafc' : '#111827');
    const style = fadeMs && plain ? { transition: `fill ${fadeMs}ms ease-out` } : {};
    const base = { 'data-green': green?.has(k.midi) ? 'true' : undefined, style };
    return onKeyHover || onKeyClick
      ? {
          ...base,
          'data-midi': k.midi,
          'data-yellow': yellow === k.midi ? 'true' : undefined,
          onMouseEnter: () => onKeyHover?.(k.midi),
          onClick: (ev: MouseEvent) => onKeyClick?.(k.midi, ev),
          style: { ...style, cursor: 'pointer' },
        }
      : base;
  };

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width="100%"
      role="img"
      aria-label="Piano keyboard"
      style={{ display: 'block' }}
      onMouseLeave={onKeyHover && (() => onKeyHover(null))}
    >
      {keys.filter((k) => k.white).map((k) => (
        <rect key={k.midi} x={k.x} y={0} width={WHITE_W} height={height} fill={fill(k)} stroke={OUTLINE} strokeWidth={0.4} {...events(k)} />
      ))}
      {keys.filter((k) => !k.white).map((k) => (
        <rect key={k.midi} x={k.x} y={0} width={BLACK_W} height={blackH} fill={fill(k)} stroke={OUTLINE} strokeWidth={0.4} {...events(k)} />
      ))}
      {/* #5514: an inset dashed outline, over the neighbours, marks a held-over key he isn't holding yet. */}
      {tied && keys.filter((k) => tied.has(k.midi) && !held?.has(k.midi) && !green?.has(k.midi) && !red?.has(k.midi)).map((k) => (
        <rect
          key={`tied-${k.midi}`}
          x={k.x + 0.7}
          y={0.7}
          width={(k.white ? WHITE_W : BLACK_W) - 1.4}
          height={(k.white ? height : blackH) - 1.4}
          fill="none"
          stroke="#4f46e5"
          strokeWidth={1.2}
          strokeDasharray="2.5 1.5"
          pointerEvents="none"
          data-tied={k.midi}
        />
      ))}
      {/* A finger number on middle C takes the dot's place. */}
      {middleC && !labels?.has(60) && <circle cx={middleC.x + WHITE_W / 2} cy={height - WHITE_W * 0.9} r={WHITE_W * 0.2} fill="#9ca3af" />}
      {labels && keys.filter((k) => labels.has(k.midi)).map((k) => (
        <g key={`label-${k.midi}`}>
        {badge(k, false)}
        <text
          x={k.x + (k.white ? WHITE_W : BLACK_W) / 2}
          y={k.white ? height - WHITE_W * 0.35 : blackH - BLACK_W * 0.3}
          textAnchor="middle"
          fontSize={k.white ? WHITE_W * 0.8 : BLACK_W * 0.9}
          fontWeight="bold"
          {...numeral(k, false)}
          pointerEvents="none"
          data-label={k.midi}
        >
          {labels.get(k.midi)}
        </text>
        </g>
      ))}
      {/* #5562: a faint finger on a held-over chord's keys, so he knows which finger keeps holding. */}
      {tiedLabels && keys.filter((k) => tiedLabels.has(k.midi) && !labels?.has(k.midi)).map((k) => (
        <g key={`tied-label-${k.midi}`}>
        {badge(k, true)}
        <text
          x={k.x + (k.white ? WHITE_W : BLACK_W) / 2}
          y={k.white ? height - WHITE_W * 0.35 : blackH - BLACK_W * 0.3}
          textAnchor="middle"
          fontSize={k.white ? WHITE_W * 0.8 : BLACK_W * 0.9}
          fontWeight="bold"
          {...numeral(k, true)}
          opacity={0.6}
          pointerEvents="none"
          data-tied-label={k.midi}
        >
          {tiedLabels.get(k.midi)}
        </text>
        </g>
      ))}
    </svg>
  );
}
