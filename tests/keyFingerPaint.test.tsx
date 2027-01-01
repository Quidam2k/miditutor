import * as React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { PianoKeyboard88, keyFingerPaint } from '../src/renderer/components/homework/PianoKeyboard88';
import { FINGER_COLOURS } from '../src/shared/fingering';

// #9147: finger numbers on the keys use the sheet music's colours; the badge shape tells the hands apart.
describe('keyFingerPaint', () => {
  it.each(['score', 'added', 'replaced'] as const)('%s numeral is the sheet colour, both hands', (origin) => {
    expect(keyFingerPaint(origin, true).numeral).toBe(FINGER_COLOURS[origin]);
    expect(keyFingerPaint(origin, false).numeral).toBe(FINGER_COLOURS[origin]);
  });
  it('round is the right hand, square the left', () => {
    expect(keyFingerPaint('score', false).shape).toBe('round');
    expect(keyFingerPaint('score', true).shape).toBe('square');
  });
});

describe('PianoKeyboard88 key numerals', () => {
  const html = renderToStaticMarkup(
    <PianoKeyboard88
      labels={new Map([[60, '1'], [64, '3'], [48, '5'], [52, '2']])}
      leftHand={new Set([48, 52])}
      origins={new Map([[64, 'added' as const], [52, 'replaced' as const]])}
    />,
  );
  const numeral = (midi: number) => html.match(new RegExp(`<text[^>]*data-label="${midi}"[^>]*>`))?.[0] ?? '';
  const badgeBefore = (midi: number) => {
    const at = html.indexOf(numeral(midi));
    const before = html.slice(0, at);
    return before.slice(Math.max(before.lastIndexOf('<circle'), before.lastIndexOf('<rect')));
  };

  it('every numeral has the sheet colour', () => {
    expect(numeral(60)).toContain(`fill="${FINGER_COLOURS.score}"`);
    expect(numeral(64)).toContain(`fill="${FINGER_COLOURS.added}"`);
    expect(numeral(48)).toContain(`fill="${FINGER_COLOURS.score}"`);
    expect(numeral(52)).toContain(`fill="${FINGER_COLOURS.replaced}"`);
  });
  it('every numeral sits on a white badge: round right, square left', () => {
    expect(badgeBefore(60)).toMatch(/^<circle[^>]*data-origin="score"[^>]*data-shape="round"/);
    expect(badgeBefore(64)).toMatch(/^<circle[^>]*data-origin="added"/);
    expect(badgeBefore(48)).toMatch(/^<rect[^>]*data-shape="square"/);
    expect(badgeBefore(52)).toMatch(/^<rect[^>]*data-origin="replaced"/);
    for (const m of [60, 64, 48, 52]) expect(badgeBefore(m)).toContain('fill="#ffffff"');
  });
  it('the one-hand homework strip keeps the old look, no badge', () => {
    const plain = renderToStaticMarkup(<PianoKeyboard88 labels={new Map([[60, '1']])} />);
    expect(plain).not.toContain('data-shape');
  });
});
