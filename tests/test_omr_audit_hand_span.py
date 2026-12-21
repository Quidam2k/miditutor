"""#8342: omr_audit flags a chord one hand can't hold (Love Dance bar 14: G4 B4 G5 B5)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import omr_audit as oa
from annotate_scan import Score


def chord(pitches, staff=1, rolled=False):
    out = ''
    for i, (step, octave) in enumerate(pitches):
        roll = '<notations><arpeggiate/></notations>' if rolled else ''
        out += (f'<note>{"<chord/>" if i else ""}<pitch><step>{step}</step><octave>{octave}</octave></pitch>'
                f'<duration>4</duration><voice>1</voice><type>whole</type><staff>{staff}</staff>{roll}</note>')
    return out


def spans(tmp_path, bar):
    rest = '<backup><duration>4</duration></backup>' + chord([('C', 3)], staff=2)
    xml = ('<?xml version="1.0"?><score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name>'
           '</score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>1</divisions>'
           '<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>'
           f'{bar}{rest}</measure></part></score-partwise>')
    path = tmp_path / 'p.musicxml'
    path.write_text(xml, encoding='utf-8')
    return [f['detail'] for f in oa.lint_score(Score(path)) if f['check'] == 'hand_span']


def test_love_dance_bar_14_is_flagged(tmp_path):
    assert spans(tmp_path, chord([('G', 5), ('G', 4), ('B', 5), ('B', 4)])) == ['G4-B5 at once (4 notes, 16 semitones)']
    assert 'hand_span' in oa.VERDICT_RULE['pitch_checks']


def test_wider_than_a_tenth_is_flagged(tmp_path):
    assert spans(tmp_path, chord([('C', 4), ('F', 5)])) == ['C4-F5 at once (2 notes, 17 semitones)']


def test_playable_chords_pass(tmp_path):
    assert spans(tmp_path, chord([('G', 4), ('B', 4)])) == []  # the page's own bar 14
    assert spans(tmp_path, chord([('C', 4), ('E', 5)])) == []  # a 10th, two notes
    assert spans(tmp_path, chord([('C', 4), ('E', 4), ('G', 4), ('C', 5)])) == []  # an octave, four notes


def test_rolled_chord_passes(tmp_path):
    assert spans(tmp_path, chord([('C', 4), ('G', 4), ('E', 5), ('C', 6)], rolled=True)) == []
