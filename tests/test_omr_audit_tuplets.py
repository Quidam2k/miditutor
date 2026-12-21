"""#8302: omr_audit flags homr's made-up triplets (Auld Lang Syne bar 2)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import omr_audit as oa
from annotate_scan import Score

TRIPLET = '<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>'


def note(step, octave, duration, voice, staff, kind='quarter', triplet=False, tuplet=None):
    marks = f'<notations><tuplet type="{tuplet}"/></notations>' if tuplet else ''
    return (f'<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>{duration}</duration>'
            f'<voice>{voice}</voice><type>{kind}</type>{TRIPLET if triplet else ""}<staff>{staff}</staff>{marks}</note>')


def piece(tmp_path, bar2):
    bar1 = note('C', 4, 24, 1, 1, 'whole') + '<backup><duration>24</duration></backup>' + note('F', 3, 24, 5, 2, 'whole')
    xml = ('<?xml version="1.0"?><score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name>'
           '</score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>6</divisions>'
           '<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>'
           f'{bar1}</measure><measure number="2">{bar2}</measure><measure number="3">{bar1}</measure></part></score-partwise>')
    path = tmp_path / 'p.musicxml'
    path.write_text(xml, encoding='utf-8')
    return oa.lint_score(Score(path))


def checks(flags):
    return sorted((f['check'], f['measure'], f['staff']) for f in flags if f['check'] in ('cross_staff_tuplet', 'tuplet_fit'))


def test_homr_bar_two_is_flagged(tmp_path):
    # As homr read it: LH F3 A3 squeezed into a triplet that closes on an RH eighth in voice 2.
    bar = (note('F', 4, 9, 1, 1) + '<backup><duration>9</duration></backup>'
           + note('F', 3, 4, 5, 2, triplet=True, tuplet='start') + note('A', 3, 4, 5, 2, triplet=True)
           + note('F', 4, 2, 2, 1, 'eighth', triplet=True, tuplet='stop')
           + note('F', 4, 6, 1, 1) + '<backup><duration>6</duration></backup>'
           + note('C', 4, 12, 5, 2, 'half') + '<backup><duration>6</duration></backup>' + note('A', 4, 6, 1, 1))
    assert checks(piece(tmp_path, bar)) == [('cross_staff_tuplet', 2, 1), ('tuplet_fit', 2, 2)]
    assert {'cross_staff_tuplet', 'tuplet_fit'} <= oa.VERDICT_RULE['rhythm_checks']


def test_repaired_bar_and_real_triplets_pass(tmp_path):
    fixed = (note('F', 4, 9, 1, 1) + note('F', 4, 3, 1, 1, 'eighth') + note('F', 4, 6, 1, 1) + note('A', 4, 6, 1, 1)
             + '<backup><duration>24</duration></backup>'
             + note('F', 3, 6, 5, 2) + note('A', 3, 6, 5, 2) + note('C', 4, 12, 5, 2, 'half'))
    assert checks(piece(tmp_path, fixed)) == []
    # A real triplet of quarters on one staff fills its bar as written: no flag.
    real = (note('F', 4, 4, 1, 1, triplet=True, tuplet='start') + note('G', 4, 4, 1, 1, triplet=True)
            + note('A', 4, 4, 1, 1, triplet=True, tuplet='stop') + note('C', 5, 12, 1, 1, 'half')
            + '<backup><duration>24</duration></backup>' + note('F', 3, 24, 5, 2, 'whole'))
    assert checks(piece(tmp_path, real)) == []
