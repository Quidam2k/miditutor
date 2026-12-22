"""#8380: omr_audit says where a piece starts late, short, padded, or with one hand."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import omr_audit as oa
from annotate_scan import Score


def note(duration, staff, pitch='C'):
    what = f'<pitch><step>{pitch}</step><octave>4</octave></pitch>' if pitch else '<rest/>'
    return f'<note>{what}<duration>{duration}</duration><voice>{4 * staff - 3}</voice><staff>{staff}</staff></note>'


def bar(right, left):
    """Each hand is a list of (quarters, sounds)."""
    hands = [''.join(note(d * 2, staff, 'C' if on else None) for d, on in hand) for staff, hand in ((1, right), (2, left))]
    return hands[0] + f'<backup><duration>{sum(d * 2 for d, _ in right)}</duration></backup>' + hands[1]


FULL = bar([(4, True)], [(4, True)])


def starts(tmp_path, *bars):
    time = '<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>'
    xml = ('<?xml version="1.0"?><score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name>'
           '</score-part></part-list><part id="P1">'
           + ''.join(f'<measure number="{i}">{time if i == 1 else ""}{b}</measure>' for i, b in enumerate(bars, 1))
           + '</part></score-partwise>')
    path = tmp_path / 'p.musicxml'
    path.write_text(xml, encoding='utf-8')
    flags = oa.lint_score(Score(path))
    judged = oa.VERDICT_RULE['pitch_checks'] | oa.VERDICT_RULE['rhythm_checks']
    assert not [f for f in flags if f['check'].startswith('start_') and f['check'] in judged], 'moves a trust badge'
    return sorted((f['check'], f['staff']) for f in flags if f['check'].startswith('start_'))


@pytest.mark.parametrize('first, last, expected', [
    (FULL, FULL, []),
    # A pickup the last bar makes up for is an ordinary pickup.
    (bar([(1, True)], [(1, True)]), bar([(3, True)], [(3, True)]), []),
    (bar([(1, True)], [(1, True)]), FULL, [('start_short', None)]),
    (bar([(1, False), (3, True)], [(1, False), (3, True)]), FULL, [('start_silent', None)]),
    # homr's whole rest under a one-beat pickup: the bar lasts four beats.
    (bar([(1, True)], [(4, False)]), FULL, [('start_hand', 2), ('start_padded', None)]),
    # The Stormy Sea: the left hand opens alone, right for the page, so only a note.
    (bar([(4, False)], [(4, True)]), FULL, [('start_hand', 1)]),
], ids=['full', 'balanced', 'short', 'silent', 'padded', 'one-hand'])
def test_start_checks(tmp_path, first, last, expected):
    assert starts(tmp_path, first, FULL, last) == expected


def test_lint_skips_backup_copies(tmp_path):
    (tmp_path / 'lib').mkdir()
    starts(tmp_path, FULL, FULL)
    text = (tmp_path / 'p.musicxml').read_text(encoding='utf-8')
    for name in ('p', 'p.pre-8380', 'p.pre-annotate'):
        (tmp_path / 'lib' / f'{name}.musicxml').write_text(text, encoding='utf-8')
    oa.main(['lint', str(tmp_path / 'lib'), '--out', str(tmp_path / 'out.json')])
    assert list(oa.read_json(tmp_path / 'out.json')['pieces']) == ['p']
