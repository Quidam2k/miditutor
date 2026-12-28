#!/usr/bin/env python3
"""txt2mxl.py - compact hand-transcription text -> MusicXML (piano, 2 staves).

A rest is r; x is a rest that is not drawn, for a second voice that is silent.
On a measure line, time=6/4 changes the meter from that bar on and double puts a
double barline at its end.

Usage: python txt2mxl.py input.txt output.musicxml
"""
import re
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction

DIV = 24
BASE = {'w': 96, 'h': 48, 'q': 24, 'e': 12, 's': 6, 't': 3}
TYPE_NAME = {'w': 'whole', 'h': 'half', 'q': 'quarter', 'e': 'eighth',
             's': '16th', 't': '32nd'}
GRACE_TYPE = {'8': 'eighth', '16': '16th', '32': '32nd'}
# label -> (staff, voice)
VOICES = {'RH': (1, 1), 'RH2': (1, 2), 'LH': (2, 5), 'LH2': (2, 6)}
VOICE_ORDER = ['RH', 'RH2', 'LH', 'LH2']
ACC = {'#': ('sharp', 1), '##': ('double-sharp', 2), 'b': ('flat', -1),
       'bb': ('flat-flat', -2), 'n': ('natural', 0)}
DYNAMICS = {'pp', 'p', 'mp', 'mf', 'f', 'ff'}
SHARP_ORDER = ['F', 'C', 'G', 'D', 'A', 'E', 'B']
FLAT_ORDER = ['B', 'E', 'A', 'D', 'G', 'C', 'F']
FLAGS = set("()'>^")
PITCH_RE = re.compile(r'([A-G])(##|#|bb|b|n)?([0-9])')


class ScoreError(Exception):
    pass


def q_str(d):
    return f"{d / DIV:g}"


def E(parent, tag, text=None, attrib=None):
    el = ET.SubElement(parent, tag, attrib or {})
    if text is not None:
        el.text = str(text)
    return el


def key_alter(step, fifths):
    if fifths > 0 and step in SHARP_ORDER[:fifths]:
        return 1
    if fifths < 0 and step in FLAT_ORDER[:-fifths]:
        return -1
    return 0


def parse_plain_dur(s):
    m = re.fullmatch(r'([whqest])(\.?)', s)
    if not m:
        raise ValueError(f"bad duration {s!r}")
    val = Fraction(BASE[m.group(1)])
    if m.group(2):
        val *= Fraction(3, 2)
    return m.group(1), bool(m.group(2)), val


def strip_comment(raw):
    # '#' starts a comment only at line start or after whitespace, so that
    # sharps such as F#5 are not mistaken for comments.
    return re.sub(r'(^|\s)#.*$', '', raw).strip()


# ---------------------------------------------------------------- parsing

def parse_dir(tok):
    body = tok[1:]
    if body in DYNAMICS:
        return ('dyn', body)
    if body == 'cresc':
        return ('wedge', 'crescendo')
    if body == 'dim':
        return ('wedge', 'diminuendo')
    if body == 'wedge-end':
        return ('wedge', 'stop')
    if body == '8va':
        return ('oct', 'down')
    if body == '8va-end':
        return ('oct', 'stop')
    if body.startswith('text='):
        words = body[5:].replace('_', ' ')
        if not words.strip():
            raise ValueError(f"empty text direction {tok!r}")
        return ('text', words)
    raise ValueError(f"unknown direction {tok!r}")


def parse_event(tok, in_triplet):
    dur_s, sep, content = tok.partition(':')
    if not sep:
        raise ValueError(f"unrecognized token {tok!r}")
    ev = {'grace': None, 'dur': 0, 'type': None, 'dotted': False,
          'triplet': False, 'tuplet_start': False, 'tuplet_stop': False,
          'rest': False, 'hidden': False, 'notes': [], 'flags': set()}
    g = re.fullmatch(r'g(8|16|32)', dur_s)
    if g:
        if in_triplet:
            raise ValueError(f"grace note not allowed inside triplet: {tok!r}")
        ev['grace'] = GRACE_TYPE[g.group(1)]
        ev['type'] = ev['grace']
    else:
        key, dotted, val = parse_plain_dur(dur_s)
        if in_triplet:
            val = val * 2 / 3
            ev['triplet'] = True
        if val.denominator != 1:
            raise ValueError(f"duration of {tok!r} is not an integer number of divisions")
        ev['dur'] = int(val)
        ev['type'] = TYPE_NAME[key]
        ev['dotted'] = dotted
    if not content:
        raise ValueError(f"missing content in {tok!r}")

    i = 0
    # x is a rest that is not drawn: it only keeps time where a second voice is silent
    if content[0] in 'rx':
        if ev['grace']:
            raise ValueError(f"grace rest not allowed: {tok!r}")
        ev['rest'] = True
        ev['hidden'] = content[0] == 'x'
        i = 1
    else:
        while True:
            m = PITCH_RE.match(content, i)
            if not m:
                raise ValueError(f"bad pitch in {tok!r} at {content[i:]!r}")
            i = m.end()
            note = {'step': m.group(1), 'acc': m.group(2),
                    'octave': int(m.group(3)), 'fing': None, 'tie': False}
            while i < len(content):
                if content[i] == '~':
                    if note['tie']:
                        raise ValueError(f"duplicate tie in {tok!r}")
                    note['tie'] = True
                    i += 1
                elif content[i] == 'f' and i + 1 < len(content) and content[i + 1].isdigit():
                    if note['fing'] is not None:
                        raise ValueError(f"more than one fingering on a note in {tok!r}")
                    note['fing'] = content[i + 1]
                    i += 2
                else:
                    break
            ev['notes'].append(note)
            if i < len(content) and content[i] == '+':
                i += 1
                continue
            break
    for ch in content[i:]:
        if ch not in FLAGS:
            raise ValueError(f"unexpected {ch!r} in {tok!r}")
        if ch in ev['flags']:
            raise ValueError(f"duplicate flag {ch!r} in {tok!r}")
        ev['flags'].add(ch)
    if ev['hidden'] and ev['flags']:
        raise ValueError(f"no flags on a hidden rest: {tok!r}")
    if ev['rest'] and (ev['flags'] - {'^'}):
        raise ValueError(f"only fermata flag is allowed on a rest: {tok!r}")
    return ev


def parse_voice(tokens):
    clef = None
    items = []
    trip = None
    for tok in tokens:
        if tok.startswith('clef='):
            c = tok[5:]
            if c not in ('bass', 'treble'):
                raise ValueError(f"bad clef {c!r} (use bass or treble)")
            if trip is not None:
                raise ValueError("clef change inside a triplet")
            items.append(('clef', c))
            continue
        if tok.startswith('!'):
            items.append(('dir', parse_dir(tok)))
            continue
        if tok == '3[':
            if trip is not None:
                raise ValueError("nested triplet")
            trip = []
            continue
        if tok == ']':
            if trip is None:
                raise ValueError("']' without matching '3['")
            if not trip:
                raise ValueError("empty triplet")
            trip[0]['tuplet_start'] = True
            trip[-1]['tuplet_stop'] = True
            trip = None
            continue
        if re.fullmatch(r'\d+\[', tok):
            raise ValueError(f"unsupported tuplet token {tok!r}")
        ev = parse_event(tok, trip is not None)
        items.append(('note', ev))
        if trip is not None:
            trip.append(ev)
    if trip is not None:
        raise ValueError("unclosed triplet '3['")
    total = sum(ev['dur'] for kind, ev in items if kind == 'note')
    return clef, items, total


# ---------------------------------------------------------------- emitting

def emit_direction(meas, d, staff, voice):
    kind, arg = d
    if kind in ('dyn', 'wedge'):
        placement = 'below' if staff == 1 else 'above'
    else:
        placement = 'above'
    el = E(meas, 'direction', attrib={'placement': placement})
    dt = E(el, 'direction-type')
    if kind == 'dyn':
        E(E(dt, 'dynamics'), arg)
    elif kind == 'wedge':
        E(dt, 'wedge', attrib={'type': arg})
    elif kind == 'oct':
        E(dt, 'octave-shift', attrib={'type': arg, 'size': '8'})
    else:
        E(dt, 'words', arg)
    E(el, 'voice', voice)
    E(el, 'staff', staff)


def emit_event(meas, ev, voice, staff, st):
    acc_state = st['acc'][staff]
    tie_state = st['ties'][staff]
    flags = ev['flags']
    notes = ev['notes'] if not ev['rest'] else [None]
    for idx, p in enumerate(notes):
        n = E(meas, 'note')
        if ev['grace']:
            E(n, 'grace')
        if idx > 0:
            E(n, 'chord')
        tie_stop = False
        tie_start = False
        show = None
        if p is None:
            if ev['hidden']:
                n.set('print-object', 'no')
            E(n, 'rest')
        else:
            key = (p['step'], p['octave'])
            if key in tie_state:
                tie_stop = True
                alter = tie_state.pop(key)
            elif p['acc'] is not None:
                show, alter = ACC[p['acc']]
                acc_state[key] = alter
            else:
                alter = acc_state.get(key, key_alter(p['step'], st['fifths']))
            if p['tie']:
                tie_start = True
                tie_state[key] = alter
            pe = E(n, 'pitch')
            E(pe, 'step', p['step'])
            if alter != 0:
                E(pe, 'alter', alter)
            E(pe, 'octave', p['octave'])
        if not ev['grace']:
            E(n, 'duration', ev['dur'])
        if tie_stop:
            E(n, 'tie', attrib={'type': 'stop'})
        if tie_start:
            E(n, 'tie', attrib={'type': 'start'})
        E(n, 'voice', voice)
        E(n, 'type', ev['type'])
        if ev['dotted']:
            E(n, 'dot')
        if show:
            E(n, 'accidental', show)
        if ev['triplet']:
            tm = E(n, 'time-modification')
            E(tm, 'actual-notes', 3)
            E(tm, 'normal-notes', 2)
        E(n, 'staff', staff)

        nt = ET.Element('notations')
        if tie_stop:
            E(nt, 'tied', attrib={'type': 'stop'})
        if tie_start:
            E(nt, 'tied', attrib={'type': 'start'})
        if idx == 0:
            if ')' in flags:
                E(nt, 'slur', attrib={'type': 'stop', 'number': '1'})
            if '(' in flags:
                E(nt, 'slur', attrib={'type': 'start', 'number': '1'})
            if ev['tuplet_start']:
                E(nt, 'tuplet', attrib={'type': 'start', 'bracket': 'yes'})
            if ev['tuplet_stop']:
                E(nt, 'tuplet', attrib={'type': 'stop'})
            if "'" in flags or '>' in flags:
                art = E(nt, 'articulations')
                if '>' in flags:
                    E(art, 'accent')
                if "'" in flags:
                    E(art, 'staccato')
        if p is not None and p['fing'] is not None:
            E(E(nt, 'technical'), 'fingering', p['fing'])
        if idx == 0 and '^' in flags:
            E(nt, 'fermata')
        if len(nt):
            n.append(nt)


def emit_clef(meas, clef, staff):
    attrs = E(meas, 'attributes')
    c = E(attrs, 'clef', attrib={'number': str(staff)})
    if clef == 'bass':
        E(c, 'sign', 'F')
        E(c, 'line', 4)
    else:
        E(c, 'sign', 'G')
        E(c, 'line', 2)


def build_measure(part, m, idx, is_last, hdr, st):
    num = m['num']
    meas = E(part, 'measure', attrib={'number': num})
    if m['pickup'] is not None:
        meas.set('implicit', 'yes')
    if m['time'] is not None:
        st['full_len'] = bar_length(*m['time'])
    length = m['pickup'] if m['pickup'] is not None else st['full_len']
    if m['key'] is not None:
        st['fifths'] = m['key']

    if m['system'] or m['page']:
        pa = {}
        if m['system']:
            pa['new-system'] = 'yes'
        if m['page']:
            pa['new-page'] = 'yes'
        E(meas, 'print', attrib=pa)

    if idx == 0 or m['key'] is not None or m['time'] is not None:
        attrs = E(meas, 'attributes')
        if idx == 0:
            E(attrs, 'divisions', DIV)
        if idx == 0 or m['key'] is not None:
            E(E(attrs, 'key'), 'fifths', st['fifths'])
        if idx == 0 or m['time'] is not None:
            t = E(attrs, 'time')
            beats, beat_type = m['time'] or (hdr['beats'], hdr['beat_type'])
            E(t, 'beats', beats)
            E(t, 'beat-type', beat_type)
        if idx == 0:
            E(attrs, 'staves', 2)
            c1 = E(attrs, 'clef', attrib={'number': '1'})
            E(c1, 'sign', 'G')
            E(c1, 'line', 2)
            c2 = E(attrs, 'clef', attrib={'number': '2'})
            E(c2, 'sign', 'F')
            E(c2, 'line', 4)

    if m['rehearsal'] is not None:
        d = E(meas, 'direction', attrib={'placement': 'above'})
        E(E(d, 'direction-type'), 'rehearsal', m['rehearsal'], {'enclosure': 'square'})
        E(d, 'staff', 1)

    if idx == 0 and (hdr.get('tempo') or hdr.get('tempo_text') or hdr['swing']):
        d = E(meas, 'direction', attrib={'placement': 'above'})
        if hdr.get('tempo_text'):
            E(E(d, 'direction-type'), 'words', hdr['tempo_text'])
        if hdr.get('tempo'):
            met = E(E(d, 'direction-type'), 'metronome')
            E(met, 'beat-unit', 'quarter')
            E(met, 'per-minute', hdr['tempo'])
        E(d, 'staff', 1)
        sattr = {'tempo': hdr['tempo']} if hdr.get('tempo') else {}
        snd = E(d, 'sound', attrib=sattr)
        if hdr['swing']:
            sw = E(snd, 'swing')
            E(sw, 'first', 2)
            E(sw, 'second', 1)
            E(sw, 'swing-type', 'eighth')

    st['acc'] = {1: {}, 2: {}}

    for need, staff in (('RH', 1), ('LH', 2)):
        if need not in m['voices']:
            raise ScoreError(f"measure {num} staff {staff}: missing {need} line")

    first = True
    for label in VOICE_ORDER:
        if label not in m['voices']:
            continue
        staff, voice = VOICES[label]
        ln, tokens = m['voices'][label]
        try:
            clef, items, total = parse_voice(tokens)
            if total != length:
                raise ValueError(f"duration mismatch: expected {q_str(length)} quarters, got {q_str(total)}")
        except ValueError as e:
            raise ScoreError(f"line {ln}: measure {num} staff {staff} ({label}): {e}")
        if not first:
            E(E(meas, 'backup'), 'duration', length)
        first = False
        pending = []
        for kind, item in items:
            if kind == 'dir':
                pending.append(item)
                continue
            if kind == 'clef':
                emit_clef(meas, item, staff)
                continue
            for d in pending:
                emit_direction(meas, d, staff, voice)
            pending = []
            emit_event(meas, item, voice, staff, st)
        for d in pending:
            emit_direction(meas, d, staff, voice)

    if is_last or m['double']:
        b = E(meas, 'barline', attrib={'location': 'right'})
        E(b, 'bar-style', 'light-heavy' if is_last else 'light-light')


# ---------------------------------------------------------------- file level

def parse_time(v):
    mm = re.fullmatch(r'(\d+)\s*/\s*(\d+)', v)
    if not mm:
        raise ValueError("time must look like 4/4")
    beats, beat_type = int(mm.group(1)), int(mm.group(2))
    if beats < 1 or beat_type < 1:
        raise ValueError("bad time signature")
    return beats, beat_type


def bar_length(beats, beat_type):
    length = Fraction(beats * 4 * DIV, beat_type)
    if length.denominator != 1:
        raise ScoreError("time signature does not give an integer measure length")
    return int(length)


def parse_measure_line(line, ln):
    toks = line.split()
    if len(toks) < 2:
        raise ScoreError(f"line {ln}: measure line needs a number")
    num = toks[1]
    m = {'num': num, 'key': None, 'time': None, 'double': False, 'pickup': None, 'rehearsal': None,
         'system': False, 'page': False, 'voices': {}, 'line': ln}
    for t in toks[2:]:
        try:
            if t.startswith('key='):
                m['key'] = int(t[4:])
            elif t.startswith('time='):
                m['time'] = parse_time(t[5:])
            elif t == 'double':
                m['double'] = True
            elif t.startswith('pickup='):
                _, _, val = parse_plain_dur(t[7:])
                if val.denominator != 1:
                    raise ValueError("pickup duration not an integer")
                m['pickup'] = int(val)
            elif t.startswith('rehearsal='):
                # underscores stand for spaces, as in !text=
                m['rehearsal'] = t[10:].replace('_', ' ')
            elif t == 'system':
                m['system'] = True
            elif t == 'page':
                m['page'] = True
            else:
                raise ValueError(f"unknown option {t!r}")
        except ValueError as e:
            raise ScoreError(f"line {ln}: measure {num}: {e}")
    return m


def parse_header_line(hdr, line, ln):
    k, sep, v = line.partition(':')
    k = k.strip()
    v = v.strip()
    if not sep:
        raise ScoreError(f"line {ln}: expected 'key: value' header, got {line!r}")
    try:
        if k in ('title', 'composer', 'arranger', 'tempo_text'):
            hdr[k] = v
        elif k == 'key':
            hdr['key'] = int(v)
        elif k == 'time':
            hdr['beats'], hdr['beat_type'] = parse_time(v)
        elif k == 'tempo':
            float(v)
            hdr['tempo'] = v
        elif k == 'swing':
            if v.lower() not in ('yes', 'no'):
                raise ValueError("swing must be yes or no")
            hdr['swing'] = v.lower() == 'yes'
        else:
            raise ValueError(f"unknown header {k!r}")
    except ValueError as e:
        raise ScoreError(f"line {ln}: header {k!r}: {e}")


def convert(src, dst):
    hdr = {'key': 0, 'beats': 4, 'beat_type': 4, 'swing': False}
    measures = []
    cur = None
    with open(src, encoding='utf-8') as f:
        lines = f.read().splitlines()
    for ln, raw in enumerate(lines, 1):
        line = strip_comment(raw)
        if not line:
            continue
        if line.split()[0] == 'm':
            cur = parse_measure_line(line, ln)
            measures.append(cur)
            continue
        label, sep, rest = line.partition(':')
        label = label.strip()
        if sep and label in VOICES:
            if cur is None:
                raise ScoreError(f"line {ln}: voice line {label} before first measure")
            if label in cur['voices']:
                raise ScoreError(f"line {ln}: measure {cur['num']} staff {VOICES[label][0]}: duplicate {label} line")
            cur['voices'][label] = (ln, rest.split())
        elif cur is None:
            parse_header_line(hdr, line, ln)
        else:
            raise ScoreError(f"line {ln}: measure {cur['num']}: unrecognized line {line!r}")
    if not measures:
        raise ScoreError("no measures found")

    full_len = bar_length(hdr['beats'], hdr['beat_type'])

    root = ET.Element('score-partwise', {'version': '4.0'})
    if hdr.get('title'):
        E(E(root, 'work'), 'work-title', hdr['title'])
    if hdr.get('composer') or hdr.get('arranger'):
        ident = E(root, 'identification')
        if hdr.get('composer'):
            E(ident, 'creator', hdr['composer'], {'type': 'composer'})
        if hdr.get('arranger'):
            E(ident, 'creator', hdr['arranger'], {'type': 'arranger'})
    pl = E(root, 'part-list')
    sp = E(pl, 'score-part', attrib={'id': 'P1'})
    E(sp, 'part-name', 'Piano')
    part = E(root, 'part', attrib={'id': 'P1'})

    st = {'fifths': hdr['key'], 'full_len': full_len, 'acc': {1: {}, 2: {}}, 'ties': {1: {}, 2: {}}}
    for i, m in enumerate(measures):
        build_measure(part, m, i, i == len(measures) - 1, hdr, st)

    nnotes = sum(1 for _ in root.iter('note'))
    ET.indent(root, space='  ')
    body = ET.tostring(root, encoding='unicode')
    with open(dst, 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write('<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
                '"http://www.musicxml.org/dtds/partwise.dtd">\n')
        f.write(body)
        f.write('\n')
    return len(measures), nnotes


def main(argv):
    if len(argv) != 3:
        print("usage: python txt2mxl.py input.txt output.musicxml", file=sys.stderr)
        return 2
    try:
        nm, nn = convert(argv[1], argv[2])
    except ScoreError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"wrote {nm} measures, {nn} notes to {argv[2]}")
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
