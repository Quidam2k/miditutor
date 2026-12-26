"""txt2mxl's x rest: keeps time for a second voice without being drawn."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import txt2mxl


def build(tmp_path, rh2):
    src, dst = tmp_path / 'in.txt', tmp_path / 'out.musicxml'
    src.write_text(f"m 1\nRH: w:C5\nRH2: {rh2}\nLH: w:C3\n", encoding='utf-8')
    txt2mxl.convert(str(src), str(dst))
    return ET.parse(dst).getroot()


def test_x_is_an_undrawn_rest_and_r_is_drawn(tmp_path):
    rests = [n for n in build(tmp_path, 'h:x h:r').iter('note') if n.find('rest') is not None]
    assert [n.get('print-object') for n in rests] == ['no', None]
    assert [n.findtext('duration') for n in rests] == ['48', '48']


def test_flags_on_a_hidden_rest_are_refused(tmp_path):
    with pytest.raises(txt2mxl.ScoreError):
        build(tmp_path, 'w:x^')
