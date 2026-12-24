"""#8543: no finger or tie of his is ever lost, moved to another note, or put back after he took it away."""
import json
import random
import re
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import omr_fix  # noqa: E402
from score_master import HIS, Master, Refused, _spot, main  # noqa: E402
from score_notes import FINGER, TIE, Sheet, match, notes_hash, tagged, with_marks  # noqa: E402

LENGTH = {"q": ("quarter", 2), "e": ("eighth", 1), "h": ("half", 4)}


def note(text: str) -> str:
    """"A4q1" = A4, a quarter, finger 1; "+": with the note before; "~": tied by him; "r" = a rest; "/2": left hand."""
    text, _, staff = text.partition("/")
    chord, tie = "<chord/>" if "+" in text else "", "~" in text
    text = text.strip("+~")
    if text[0] == "r":
        pitch, kind, finger = "<rest/>", text[1], ""
    else:
        pitch, kind, finger = f"<pitch><step>{text[0]}</step><octave>{text[1]}</octave></pitch>", text[2], text[3:]
    name, length = LENGTH[kind]
    marks = f"<notations><technical><fingering>{finger}</fingering></technical></notations>" if finger else ""
    play = '<play><other-play type="miditutor">hold</other-play></play>' if tie else ""
    return f"<note>{chord}{pitch}<duration>{length}</duration><voice>1</voice><type>{name}</type><staff>{staff or 1}</staff>{marks}{play}</note>"


def score(*bars: str) -> bytes:
    """Bars of notes; "|" in a bar goes back to its start, for a second voice."""
    out = []
    for i, bar in enumerate(bars):
        body, length, voice = "", 0, 1
        for word in bar.split():
            if word == "|":
                body, length, voice = body + f"<backup><duration>{length}</duration></backup>", 0, voice + 1
            else:
                body += note(word).replace("<voice>1<", f"<voice>{voice}<")
                length += 0 if "+" in word else LENGTH[word.strip("+~")[1 if word[0] == "r" else 2]][1]
        divisions = "<attributes><divisions>2</divisions></attributes>" if not i else ""
        out.append(f'<measure number="{i + 1}">{divisions}{body}</measure>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>P</part-name>'
            f'</score-part></part-list><part id="P1">{"".join(out)}</part></score-partwise>').encode()


def marks(data: bytes) -> dict:
    return {f"{key} {kind}": value for (key, kind), value in Sheet(data).marks().items()}


def opened(file: Path) -> Master:
    m = Master(file, new=not Path(file).exists())
    m.db.execute("PRAGMA synchronous=OFF")  # these tests end programs, not the computer: no wait for the disk
    return m


@pytest.fixture
def master(tmp_path):
    m = opened(tmp_path / "list.db")
    yield m
    m.db.close()


class Device:
    """What the app does: each tap is written down with the score that was on screen."""

    def __init__(self, master: Master, name: str, piece: str = "p"):
        self.master, self.name, self.piece, self.counter = master, name, piece, 0
        self.look()

    def look(self):
        self.notes, self.seen, self.id = self.master.head(self.piece), self.master.settle(self.piece).number, self.master.ids[-1]

    def tap(self, key: str, value: str, kind: str = FINGER, made: int = 1000) -> dict:
        self.counter += 1
        bar, staff, onset, midi = _spot(key)
        return {"id": f"{self.name}-{self.counter}", "piece": self.piece, "notes": self.notes, "device": self.name, "counter": self.counter,
                "made": made, "master": self.id, "seen": self.seen,
                "marks": [{"id": f"{self.name}-{self.counter}-0", "kind": kind, "value": value, "measure": bar, "staff": staff,
                           "onset": onset, "midi": midi}]}


A1, A2 = "1/1/0/69", "1/1/1/69"


# --- the start ---

@pytest.mark.parametrize("harm", ["empty", "not one", "another program's", "gone"])
def test_only_import_starts_a_list(tmp_path, capsys, harm):
    """An empty file passes for an empty database, and all his marks would be gone from it without a word."""
    db, folder = tmp_path / "list.db", tmp_path / "scores"
    folder.mkdir()
    (folder / "p.musicxml").write_bytes(score("A4q1"))
    if harm == "another program's":
        other = sqlite3.connect(db)
        other.execute("CREATE TABLE t (a)")
        other.close()
    elif harm != "gone":
        db.write_bytes(b"" if harm == "empty" else b"no list at all" * 100)
    was = db.read_bytes() if db.exists() else None
    with pytest.raises(ValueError):
        Master(db)
    for command in (["status"], ["get", "p", str(tmp_path / "work.musicxml")], ["restored"], ["import", str(folder)][:0 if harm == "gone" else 2]):
        if command:
            try:
                assert main(["--db", str(db), *command]) == 2
            except SystemExit as stop:
                assert stop.code == 2
    assert (db.read_bytes() if db.exists() else None) == was
    assert "Traceback" not in capsys.readouterr().err
    if harm == "gone":
        assert main(["--db", str(db), "import", str(folder)]) == 0
        assert main(["--db", str(db), "status"]) == 0



def test_what_is_in_the_file_is_in_the_list_and_the_file_comes_back_byte_for_byte(master):
    data = score("A4q1 A4q2 ~C5h", "E3h5/2 G3h")
    master.start("p", data, "mac")
    assert master.build("p") == data
    bare = with_marks(data, {})
    assert marks(bare) == {}
    assert with_marks(bare, master.settle("p").marks) != bare
    assert marks(with_marks(bare, master.settle("p").marks)) == marks(data) != {}
    with pytest.raises(Refused):
        master.start("p", data, "again")


def test_a_mark_on_two_notes_that_share_a_spot_stops_the_start(master):
    with pytest.raises(ValueError, match="share a spot"):
        master.start("p", score("A4q1 | A4h"), "mac")
    assert master.pieces() == []


# --- taps ---

def test_a_tap_goes_in_and_sending_it_twice_changes_nothing(master):
    master.start("p", score("A4q1 A4q"), "mac")
    tap = Device(master, "mac").tap(A2, "3")
    assert [master.receive(tap), master.receive(tap)] == ["stored", "known"]
    assert marks(master.build("p")) == {f"{A1} finger": "1", f"{A2} finger": "3"}


def test_taking_a_mark_away_is_a_mark_too_and_no_tool_puts_it_back(master):
    data = score("A4q1 ~A4q2 C5h")
    master.start("p", data, "mac")
    mac = Device(master, "mac")
    master.receive(mac.tap(A1, ""))
    master.receive(mac.tap(A2, "", TIE))
    assert marks(master.build("p")) == {f"{A2} finger": "2"}
    # A tool that writes both again, on a copy it was given.
    sheet = Sheet(master.get("p"))
    work = with_marks(sheet.data(), {(A1, FINGER): "4", (A2, FINGER): "2", (A2, TIE): "hold"})
    assert len(master.put("p", work, "tool")) == 2
    assert marks(master.build("p")) == {f"{A2} finger": "2"}
    # And a corrected note keeps it away.
    work = master.get("p").replace(b"<step>C</step>", b"<step>D</step>")
    master.put("p", work, "tool")
    assert marks(master.build("p")) == {f"{A2} finger": "2"}
    assert {e["value"] for e in master.settle("p").standing.values()} == {"", "2"}


def test_a_repair_may_not_print_a_tie_he_took_away(master):
    master.start("p", score("A4q ~A4q"), "mac")
    master.receive(Device(master, "mac").tap(A2, "", TIE))
    printed = master.get("p").replace(b"<duration>2</duration>", b'<duration>2</duration><tie type="stop"/>')
    with pytest.raises(Refused, match="printed again"):
        master.put("p", printed, "tool")


def test_two_voices_on_one_note_wait_and_are_named(master):
    master.start("p", score("A4q | A4h"), "mac")
    assert master.receive(Device(master, "mac").tap(A1, "3")) == "stored"
    assert list(master.settle("p").waiting.values()) == ["two notes share this spot"]


def a_waiting_one(master, value: str = "3", device: str = "tablet") -> str:
    away = Device(master, device)
    away.notes = "notes nobody has"
    master.receive(away.tap(A2, value))
    return next(iter(master.settle("p").waiting))


def test_a_waiting_mark_is_put_on_its_note_by_us_and_stays_on_it(master):
    master.start("p", score("A4q1 A4q2 C5h"), "mac")
    id = a_waiting_one(master)
    before = [tuple(r) for r in master.db.execute("SELECT * FROM edits")]
    assert master.place("p", id, A1) == "in the score"
    assert master.place("p", id, A2) == "in the score"  # the first was the wrong note
    assert marks(master.build("p")) == {f"{A1} finger": "1", f"{A2} finger": "3"} and not master.settle("p").waiting
    assert [tuple(r) for r in master.db.execute("SELECT * FROM edits")] == before
    master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "tool")
    assert marks(master.build("p")) == {f"{A1} finger": "1", f"{A2} finger": "3"}


@pytest.mark.parametrize("newer", ["4", "", "3"])
def test_a_waiting_mark_never_beats_what_he_did_since(master, newer):
    master.start("p", score("A4q1 A4q2 C5h"), "mac")
    id = a_waiting_one(master)
    mac = Device(master, "mac")
    master.receive(mac.tap(A2, newer, made=2000))
    assert "newer" in master.place("p", id, A2)
    s = master.settle("p")
    assert s.marks.get((A2, FINGER), "") == newer and id in s.replaced and not s.waiting


def test_only_a_waiting_mark_is_placed_and_only_on_one_note(master, tmp_path, capsys):
    master.start("p", score("A4q A4q2 C5h | A4h"), "mac")
    id = a_waiting_one(master)
    before = master.build("p")
    cli = lambda *a: main(["--db", str(tmp_path / "list.db"), "place", "p", *a])  # noqa: E731
    standing = master.db.execute("SELECT id FROM edits WHERE key = ?", (A2,)).fetchone()["id"]
    assert cli(standing, A2) == cli("nobody", A2) == 2
    assert cli(id, A1) == 2 and A2 in capsys.readouterr().err  # two voices there; what there is instead is named
    assert cli(id, "9/1/0/69") == 2
    assert master.build("p") == before and list(master.settle("p").waiting) == [id]
    assert cli(id, A2) == 0 and "in the score" in capsys.readouterr().out
    assert marks(master.build("p"))[f"{A2} finger"] == "3"


def test_an_edit_on_notes_we_never_saw_waits_until_we_have_them(master):
    master.start("p", score("A4q A4q"), "mac")
    tablet = Device(master, "tablet")
    other = score("A4q A4q", "C5h")
    tablet.notes = notes_hash(other)
    master.receive(tablet.tap(A2, "3"))
    assert len(master.settle("p").waiting) == 1
    master.register("p", score("A4q A4q").replace(b"P</part-name>", b"Q</part-name>"), "unrelated")
    assert len(master.settle("p").waiting) == 1
    master.put("p", other, "import", place={A1: A1})
    assert marks(master.build("p")) == {f"{A2} finger": "3"}


@pytest.mark.parametrize("broken", [None, 7, {}, {"piece": "p"}, "marks", "value", "nan", "counter", "made", "seen", "onset", "id"])
def test_a_broken_tap_is_set_aside_and_holds_nothing_up(master, broken):
    master.start("p", score("A4q A4q"), "mac")
    mac = Device(master, "mac")
    tap = broken
    if isinstance(broken, str):
        tap = mac.tap(A1, "3")
        if broken == "marks":
            tap["marks"] = []
        elif broken == "value":
            tap["marks"][0]["value"] = "6"
        elif broken == "nan":
            tap["made"] = float("nan")
        elif broken == "onset":
            tap["marks"][0]["onset"] = float("inf")
        elif broken == "id":
            tap["marks"][0]["id"] = tap["id"] = "\ud800"
        else:
            tap[broken] = 2 ** 63
    assert [master.receive(tap), master.receive(tap)] == ["refused", "refused"]
    assert master.db.execute("SELECT count(*) FROM refused").fetchone()[0] == 1
    assert master.receive(mac.tap(A2, "2")) == "stored"


# --- which one stands ---

def test_the_edit_made_with_the_other_on_screen_stands_whatever_the_clocks_say(master):
    master.start("p", score("A4q"), "mac")
    mac, tablet = Device(master, "mac"), Device(master, "tablet")
    master.receive(mac.tap(A1, "2", made=9_000_000))
    tablet.look()
    master.receive(tablet.tap(A1, "3", made=1))
    s = master.settle("p")
    assert s.marks == {(A1, FINGER): "3"} and not s.unseen


def test_of_two_that_did_not_know_of_each_other_the_newer_stands_and_he_can_be_told(master):
    master.start("p", score("A4q"), "mac")
    mac, tablet = Device(master, "mac"), Device(master, "tablet")
    master.receive(mac.tap(A1, "3", made=2000))
    master.receive(tablet.tap(A1, "2", made=1000))
    s = master.settle("p")
    assert s.marks == {(A1, FINGER): "3"}
    assert [(lost["device"], lost["value"], stands["value"]) for lost, stands in s.unseen] == [("tablet", "2", "3")]


def test_a_clock_that_runs_ahead_is_set_right(master):
    master.start("p", score("A4q"), "mac")
    mac, tablet = Device(master, "mac"), Device(master, "tablet")
    master.receive(mac.tap(A1, "3", made=2000))
    master.receive(tablet.tap(A1, "2", made=600_000), clock_ahead=599_000)
    assert master.settle("p").marks == {(A1, FINGER): "3"}


def test_one_device_goes_by_its_own_counter(master):
    master.start("p", score("A4q"), "mac")
    mac = Device(master, "mac")
    first, second = mac.tap(A1, "2", made=5000), mac.tap(A1, "3", made=1000)  # its clock was set back in between
    master.receive(second)
    master.receive(first)
    assert master.settle("p").marks == {(A1, FINGER): "3"}


def test_three_edits_one_already_seen(master):
    master.start("p", score("A4q"), "mac")
    mac, tablet, desk = (Device(master, n) for n in ("mac", "tablet", "desk"))
    master.receive(mac.tap(A1, "1", made=9000))  # the newest by the clock, but the desk had it on screen
    desk.look()
    master.receive(desk.tap(A1, "2", made=100))
    master.receive(tablet.tap(A1, "3", made=50))
    assert master.settle("p").marks == {(A1, FINGER): "2"}


def test_after_a_restore_an_old_number_does_not_pass_for_a_new_one(master):
    master.start("p", score("A4q"), "mac")
    mac = Device(master, "mac")
    mac.seen = 50  # it had seen fifty edits that the backup lacks
    old = mac.tap(A1, "2", made=1000)
    master.renew()
    master.receive(Device(master, "tablet").tap(A1, "3", made=2000))
    master.receive(old)
    assert master.settle("p").marks == {(A1, FINGER): "3"}


def test_a_device_whose_counter_went_back_keeps_its_new_tap(master):
    master.start("p", score("A4q"), "mac")
    mac = Device(master, "mac")
    mac.counter = 50
    master.receive(mac.tap(A1, "2", made=1000))
    mac.look()  # the 2 is on screen, and its folder of taps came back from a backup
    mac.counter = 0
    master.receive(mac.tap(A1, "4", made=500))
    s = master.settle("p")
    assert s.marks == {(A1, FINGER): "4"} and not s.unseen


def test_the_restored_command_gives_the_list_a_new_id(tmp_path):
    db = tmp_path / "list.db"
    master = opened(db)
    master.start("p", score("A4q"), "mac")
    mac, tablet = Device(master, "mac"), Device(master, "tablet")
    mac.seen = 1000  # what it had seen is not in the backup
    master.db.close()
    assert main(["--db", str(db), "restored"]) == 0
    master = opened(db)
    tablet.master = master
    tablet.look()
    master.receive(tablet.tap(A1, "3", made=9000))
    master.receive(mac.tap(A1, "2", made=10))
    s = master.settle("p")
    assert s.marks == {(A1, FINGER): "3"} and len(s.unseen) == 1
    master.db.close()


def test_every_one_that_crossed_is_named(master):
    master.start("p", score("A4q"), "mac")
    for i, device in enumerate([Device(master, n) for n in ("mac", "tablet", "desk")]):
        master.receive(device.tap(A1, str(i + 1), made=1000 + i))
    s = master.settle("p")
    assert s.marks == {(A1, FINGER): "3"} and {lost["value"] for lost, _ in s.unseen} == {"1", "2"}


def test_a_tap_with_two_marks_is_taken_whole_or_not_at_all(master, monkeypatch):
    master.start("p", score("A4q A4q"), "mac")
    mac = Device(master, "mac")
    both = mac.tap(A1, "1")
    both["marks"] += [m | {"id": "second"} for m in mac.tap(A2, "2")["marks"]]
    real, calls = master._add, []

    def fails_second(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("the disk is full")
        return real(*a, **k)
    monkeypatch.setattr(master, "_add", fails_second)
    with pytest.raises(OSError):
        master.receive(both)
    monkeypatch.undo()
    assert not master.settle("p").marks
    assert master.receive(both) == "stored"
    assert marks(master.build("p")) == {f"{A1} finger": "1", f"{A2} finger": "2"}


def test_what_the_apps_are_told_is_in_the_score_they_get(master, monkeypatch):
    """An edit that comes in while the score is being built is not said to be in it."""
    import score_master
    master.start("p", score("A4q A4q"), "mac")
    file = master.db.execute("PRAGMA database_list").fetchone()["file"]
    tap, other, real = Device(master, "mac").tap(A1, "3"), opened(Path(file)), score_master.with_marks

    def meanwhile(*a):
        out = real(*a)
        try:
            other.db.execute("PRAGMA busy_timeout=0")
            other.receive(tap)
        except sqlite3.OperationalError:
            pass  # held off until the score is done: just as good
        return out
    monkeypatch.setattr(score_master, "with_marks", meanwhile)
    data, manifest = master.publish("p")
    monkeypatch.undo()
    assert marks(data) == {} and manifest["got"] == []
    assert other.receive(tap) in ("stored", "known")  # a list that was in use a moment ago can still be written
    other.db.close()
    data, manifest = master.publish("p")
    assert marks(data) == {f"{A1} finger": "3"} and manifest["got"] == [tap["marks"][0]["id"]]


def test_an_edit_right_after_the_score_was_read_is_not_said_to_be_in_it(master, monkeypatch):
    from contextlib import contextmanager
    master.start("p", score("A4q A4q"), "mac")
    tap, real = Device(master, "mac").tap(A1, "3"), master.reading

    @contextmanager
    def then_a_tap():
        with real():
            yield
        master.receive(tap)
    monkeypatch.setattr(master, "reading", then_a_tap)
    data, manifest = master.publish("p")
    assert marks(data) == {} and manifest["got"] == []


# --- corrected notes ---

def test_one_more_of_the_same_note_in_front_is_refused_not_guessed(master):
    master.start("p", score("A4e1 A4e2 C5e3"), "mac")
    with pytest.raises(Refused, match="can't be placed"):
        master.put("p", score("A4e A4e A4e C5e"), "outside")
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/1/2/69 finger": "2", "1/1/1/72 finger": "3"}


def test_a_changed_rhythm_keeps_each_mark_on_its_note(master):
    master.start("p", score("A4q1 A4e2 C5e3"), "mac")
    master.put("p", score("A4e A4q C5e"), "outside")
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/1/2/69 finger": "2", "1/1/3/2/72 finger": "3"}


def test_a_corrected_pitch_keeps_its_mark_and_a_late_edit_on_the_old_notes_lands_on_it(master):
    master.start("p", score("A4q1 C5q2 E5q"), "mac")
    tablet = Device(master, "tablet")
    master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "tool")
    master.receive(tablet.tap("1/1/1/72", "4"))
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/1/74 finger": "4"}


def test_bars_that_moved_are_refused_when_nothing_says_which_is_which(master):
    a, b, c = "A4q1 C5q", "D5q2 E5q", "F5q3 G5q"
    master.start("p", score(a, b, c), "mac")
    for other in ((a, a, b, c), (b, c), (c, a, b)):
        with pytest.raises(Refused):
            master.put("p", with_marks(score(*other), {}), "outside")


def test_marks_go_along_when_a_tool_adds_or_drops_a_bar(master):
    master.start("p", score("A4q1 C5q", "A4q2 C5q", "A4q3 C5q"), "mac")
    sheet = Sheet(master.get("p"))
    parent = next(p for p in sheet.root if sheet.bars[0] in list(p))
    parent.insert(1, Sheet(score("A4q C5q")).bars[0])
    master.put("p", sheet.data(), "tool")
    assert marks(master.build("p")) == {f"{bar}/1/0/69 finger": str(n) for bar, n in ((1, 1), (3, 2), (4, 3))}
    # A bar that holds a mark of his can't be dropped, one without can.
    for bar, ok in ((2, False), (1, True)):
        sheet = Sheet(master.get("p"))
        next(p for p in sheet.root if sheet.bars[0] in list(p)).remove(sheet.bars[bar])
        if ok:
            master.put("p", sheet.data(), "tool")
        else:
            with pytest.raises(Refused):
                master.put("p", sheet.data(), "tool")


def pairs(old: bytes, new: bytes) -> dict:
    return match(Sheet(old), Sheet(new))


def test_a_pitch_whose_neighbours_changed_is_not_paired():
    # Two A's before and after, but the first went and another came: only the bar next to it stays as it was.
    old, new = score("A4e C5e A4e E5e", "G4q"), score("C5e A4e E5e A4e", "G4q")
    assert pairs(old, new) == {"2/1/0/67": "2/1/0/67"} | {k: v for k, v in pairs(old, new).items() if k.endswith(("/72", "/76"))}
    assert not {"1/1/0/69", "1/1/1/69"} & pairs(old, new).keys()


def test_a_pitch_that_comes_more_often_now_is_not_paired():
    assert "1/1/0/69" not in pairs(score("A4e C5e"), score("A4e C5e A4e C5e"))


def test_a_corrected_note_keeps_its_place_in_the_chord():
    """C with finger 1 under an E, written again as E and G: the 1 was not the G's."""
    old = score("C5q1 +E5q3".replace("+E5q3", "E5q3+") + " A4q")
    for new in (score("E5q G5q+ A4q"), score("G5q E5q+ A4q")):
        assert "1/1/0/72" not in pairs(old, new)
    assert pairs(old, score("D5q E5q+ A4q"))["1/1/0/72"] == "1/1/0/74"


def test_one_corrected_note_must_be_on_the_same_beat():
    got = pairs(score("A4q C5q r1q E5q".replace("r1q", "rq")), score("A4q rq D5q E5q"))
    assert "1/1/1/72" not in got


def test_two_hands_are_kept_apart():
    old, new = score("A4e C5e | E4e/2 G4e/2"), score("A4q C5e | E4e/2 G4e/2")
    got = pairs(old, new)
    assert all(a.split("/")[1] == b.split("/")[1] for a, b in got.items())
    # The same pitch in the other hand is another note.
    assert "1/1/0/69" not in pairs(score("A4e C5e | E4e/2"), score("rh | A4e/2 E4e/2"))


@pytest.mark.parametrize("bars", [
    ("A4q1 C5q", "F5q3 G5q", "D5q2 E5q"),           # moved as they are
    ("A4q C5q", "F5q G5q", "D5q B4q"),               # and one note corrected on the way
    ("A4q C5q", "F5q G5q", "D5q F5q"),
    ("F5q B4q", "D5q E5q", "A4q B4q"),               # the first and the last
    ("A4q C5q", "D5q E5q", "F5q G5q", "A4q C5q"),    # one more, wherever it came
])
def test_bars_that_changed_places_are_not_taken_for_corrected(bars):
    assert pairs(score("A4q C5q", "D5q2 E5q", "F5q3 G5q"), score(*bars)) == {}


def test_bars_that_changed_places_in_one_hand_are_not_hidden_by_the_other():
    was = ("C5q D5q | E3q1/2 G3q2/2", "E5q F5q | E3q4/2 F3q5/2")
    assert pairs(score(*was), score("C5q D5q | E3q/2 F3q/2", "E5q F5q | E3q/2 G3q/2")) == {}
    # One corrected note in that hand is still a correction.
    assert pairs(score(*was), score("C5q D5q | E3q/2 A3q/2", "E5q F5q | E3q/2 F3q/2"))["1/2/1/55"] == "1/2/1/57"


def test_a_voice_that_changed_bars_is_not_hidden_by_the_other_voice_of_that_hand():
    was = ("C6q E6q G5q | G4h2", "D6q F6q A5q | A4h5")
    assert pairs(score(*was), score("C6q E6q G5q | A4h", "D6q F6q A5q | G4h")) == {}
    # One corrected note in that voice is still a correction.
    assert pairs(score(*was), score("C6q E6q G5q | B4h", "D6q F6q A5q | A4h"))["1/1/0/67"] == "1/1/0/71"


def test_a_bar_replaced_by_the_one_beside_it_is_not_paired():
    assert pairs(score("A4q1 C5q E5q", "A4q2 D5q F5q", "G5q"), score("A4q D5q F5q", "A4q D5q F5q", "G5q")) == {}


def test_a_copied_note_or_bar_with_its_number_is_not_the_note(master):
    master.start("p", score("A4q1 C5q", "E5q"), "mac")
    import copy
    sheet = Sheet(master.get("p"))
    sheet.bars[0].append(copy.deepcopy(sheet.notes[0].element))
    assert "1/1/0/69" not in match(master.sheet("p", master.head("p")), Sheet(sheet.data()))
    sheet = Sheet(master.get("p"))
    part = next(p for p in sheet.root if sheet.bars[0] in list(p))
    for note in sheet.notes:
        del note.element.attrib["mt-note"]  # all written anew, and the bar is there twice
    part.insert(1, copy.deepcopy(sheet.bars[0]))
    assert not {"1/1/0/69", "1/1/1/72"} & match(master.sheet("p", master.head("p")), Sheet(sheet.data())).keys()


def test_a_kept_number_beats_a_likeness_and_a_shared_spot_is_never_matched():
    old = score("A4e C5e A4e")
    sheet = Sheet(tagged(old, "x"))
    a, _, b = sheet.notes
    first, last = a.element.get("mt-note"), b.element.get("mt-note")
    a.element.set("mt-note", last)
    b.element.set("mt-note", first)
    assert match(Sheet(old), Sheet(sheet.data()))["1/1/0/69"] == "1/1/1/69"
    # Two written anew, and the kept one has moved to where an equal one was.
    sheet = Sheet(tagged(old, "x"))
    for n in sheet.notes:
        del n.element.attrib["mt-note"]
    sheet.notes[2].element.set("mt-note", first)
    got = match(Sheet(old), Sheet(sheet.data()))
    assert got["1/1/0/69"] == "1/1/1/69" and "1/1/1/69" not in got
    twice = score("A4q C5q | A4h")
    assert "1/1/0/69" not in pairs(twice, twice)
    assert "1/1/0/69" not in pairs(score("A4q C5q"), twice)


def test_the_beat_an_app_says_is_its_own_note_or_none():
    sheet = Sheet(score("A4e A4e"))
    assert sheet.find(1, 1, 0.5, 69) == "1/1/1/2/69"
    with pytest.raises(ValueError, match="no such note"):
        sheet.find(1, 1, 0.3, 69)


def test_with_marks_checks_what_it_made(monkeypatch):
    import score_notes
    monkeypatch.setattr(score_notes, "_edit", lambda *_: None)
    with pytest.raises(ValueError, match="came out different"):
        with_marks(score("A4q"), {(A1, FINGER): "1"})


def test_a_removal_that_has_no_note_any_more_stops_a_repair(master):
    master.start("p", score("A4e1 A4e C5e"), "mac")
    master.receive(Device(master, "mac").tap(A1, ""))
    with pytest.raises(Refused, match="taken away"):
        master.put("p", score("A4e A4e A4e C5e"), "outside")


def test_a_removal_that_would_come_out_on_another_note_stops_a_repair(master):
    """It shows nothing, so the marks alone don't tell: a repair adds an A in front, the next takes the last A out, and
    the notes are the same as at the start."""
    start = score("A4q A4q")
    master.start("p", start, "mac")
    master.receive(Device(master, "mac").tap(A1, ""))
    sheet = Sheet(master.get("p"))
    sheet.bars[0].insert(1, Sheet(score("A4q")).notes[0].element)
    master.put("p", sheet.data(), "tool")
    assert [at for at, _ in master.settle("p").standing] == [A2]
    sheet = Sheet(master.get("p"))
    sheet.bars[0].remove(sheet.notes[2].element)
    with pytest.raises(Refused, match="came out different"):
        master.put("p", sheet.data(), "tool")


def test_an_edit_on_older_notes_lands_by_the_way_the_notes_went(master):
    """Made on a tablet's copy whose bar 1 has one more note: found by the map, not by its address."""
    master.start("p", score("A4e C5e E5e"), "mac")
    tablet = Device(master, "tablet")
    copy = score("A4e C5q E5e")
    master.register("p", copy, "tablet")
    tablet.notes = notes_hash(copy)
    master.receive(tablet.tap("1/1/3/2/76", "4"))
    assert marks(master.build("p")) == {"1/1/1/76 finger": "4"}


def test_an_edit_made_on_the_new_notes_finds_its_way_when_the_old_come_back(master):
    first = score("A4q C5q")
    master.start("p", first, "mac")
    changed = master.get("p").replace(b"<step>C</step>", b"<step>D</step>")
    master.put("p", changed, "tool")
    tablet = Device(master, "tablet")
    master.put("p", master.get("p").replace(b"<step>D</step>", b"<step>C</step>"), "tool")
    assert master.head("p") == notes_hash(first)
    master.receive(tablet.tap("1/1/1/74", "4"))
    assert marks(master.build("p")) == {"1/1/1/72 finger": "4"}


def test_a_late_edit_on_the_copy_a_repair_was_later_undone_to(master):
    """The way back is known from the repair itself: an edit made on the corrected notes is placed on the old ones."""
    master.start("p", score("A4q C5q"), "mac")
    before = master.head("p")
    master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "tool")
    after = master.head("p")
    maps = master._maps("p")
    assert master._carry("p", after, "1/1/1/74", before, maps) == "1/1/1/72"


def test_ways_that_disagree_give_no_place(master):
    master.start("p", score("A4q C5q"), "mac")
    ways = {"a": {"b": {"x": "1"}, "c": {"x": "2"}}, "b": {"d": {"1": "here"}}, "c": {"d": {"2": "there"}}}
    assert master._carry("p", "a", "x", "d", ways) is None
    ways["c"]["d"]["2"] = "here"
    assert master._carry("p", "a", "x", "d", ways) == "here"
    ways["c"] = {"e": {"2": "y"}}
    ways["e"] = {"d": {"y": "there"}}
    assert master._carry("p", "a", "x", "d", ways) == "here"  # the shortest way


def test_a_repair_seen_again_takes_the_newest_map(master):
    master.start("p", score("A4e1 A4e2 C5e3"), "mac")
    new, back = score("A4e A4e A4e C5e"), score("A4e A4e C5e")
    master.put("p", new, "hand", place={"1/1/0/69": "1/1/0/69", "1/1/1/2/69": "1/1/1/2/69", "1/1/1/72": "1/1/3/2/72"})
    master.put("p", back, "hand", place={"1/1/0/69": "1/1/0/69", "1/1/1/2/69": "1/1/1/2/69", "1/1/3/2/72": "1/1/1/72"})
    place = {"1/1/0/69": "1/1/1/2/69", "1/1/1/2/69": "1/1/1/69", "1/1/1/72": "1/1/3/2/72"}
    master.put("p", new, "hand", place=place)
    assert marks(master.build("p")) == {"1/1/1/2/69 finger": "1", "1/1/1/69 finger": "2", "1/1/3/2/72 finger": "3"}


def test_two_marks_are_never_placed_on_one_note(master):
    master.start("p", score("A4e1 A4e2 C5e"), "mac")
    with pytest.raises(Refused, match="can't be placed"):
        master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "hand", place={"1/1/0/69": "1/1/1/2/69"})
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/1/2/69 finger": "2"}


def test_an_edit_that_comes_in_during_a_repair_stops_it(master, monkeypatch):
    master.start("p", score("A4q C5q"), "mac")
    work, tap, real = master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), Device(master, "mac").tap(A1, "3"), master.settle
    taps = [tap]

    def meanwhile(piece):
        out = real(piece)
        if taps:
            master.receive(taps.pop())
        return out
    monkeypatch.setattr(master, "settle", meanwhile)
    with pytest.raises(Refused, match="try again"):
        master.put("p", work, "tool")
    monkeypatch.undo()
    assert marks(master.build("p")) == {f"{A1} finger": "3"}


@pytest.mark.parametrize("dropped", ["", FINGER])
def test_marks_that_come_out_different_stop_a_repair(master, monkeypatch, dropped):
    """Whatever goes wrong inside: what the list says after must be what it said before."""
    master.start("p", score("A4q1 C5q2 E5q"), "mac")
    work, real = master.get("p").replace(b"<step>E</step>", b"<step>F</step>"), master._link

    def loses(piece, old, new, pairs, source):
        broken = {A1: "1/1/1/72", "1/1/1/72": A1} if not dropped else {A1: A1}
        real(piece, old, new, broken, source)
    monkeypatch.setattr(master, "_link", loses)
    with pytest.raises(Refused, match="came out different"):
        master.put("p", work, "tool")
    monkeypatch.undo()
    assert marks(master.build("p")) == {f"{A1} finger": "1", "1/1/1/72 finger": "2"}


def test_a_finger_a_tool_wrote_with_a_note_of_its_own_is_not_taken(master):
    master.start("p", score("A4q C5q"), "mac")
    sheet = Sheet(master.get("p"))
    sheet.bars[0].append(Sheet(score("E5q4")).notes[0].element)
    assert master.put("p", sheet.data(), "tool") == ["finger 4 at 1/1/2/76"]
    # A note the tool wrote anew where one was: it is matched, but its finger is the tool's guess.
    sheet = Sheet(master.get("p"))
    del sheet.notes[1].element.attrib["mt-note"]
    work = with_marks(sheet.data(), {("1/1/1/72", FINGER): "5"})
    assert master.put("p", work, "tool") == ["finger 5 at 1/1/1/72"]
    assert marks(master.build("p")) == {}


def test_a_mark_that_was_there_counts_more_than_a_tool(master):
    master.start("p", score("A4q1"), "mac")
    master._add("p", "tool", FINGER, "5", master.head("p"), A1, device="tool", made=10 ** 15)
    assert marks(master.build("p")) == {f"{A1} finger": "1"}


@pytest.mark.parametrize("bad", ["two fingers", "torn", "shared"])
def test_a_score_that_cannot_be_used_is_refused_in_words(master, bad):
    master.start("p", score("A4q1 | rh"), "mac")
    work = master.get("p")
    if bad == "two fingers":
        work = work.replace(b"<fingering>1</fingering>", b"<fingering>1</fingering><fingering>2</fingering>")
    elif bad == "torn":
        work = work[:-20]
    else:
        work = score("A4q1 | A4h")
    with pytest.raises(Refused, match="can't be used"):
        master.put("p", work, "annotate_scan")


def lane(*events):
    return {"1": {"1": [{"dur": d, "notes": [n]} for d, n in events]}}


def fix(tmp_path, data: bytes, *edits) -> bytes:
    piece, todo = tmp_path / "work.musicxml", tmp_path / "edits.json"
    piece.write_bytes(data)
    todo.write_text(json.dumps({"edits": list(edits)}), encoding="utf-8")
    assert omr_fix.main([str(piece), str(todo)]) == 0
    return piece.read_bytes()


def test_omr_fix_through_get_and_put(master, tmp_path):
    master.start("p", score("A4q1 A4q2 C5q3 ~C5q", "E5q4 F5q5"), "mac")
    # It pairs by pitch in order: one more A in front would move both fingers a note early.
    work = fix(tmp_path, master.get("p"), {"op": "replace_measure", "measure": 1, "staves": lane(
        ("1/2", "A4"), ("1/2", "A4"), ("1", "A4"), ("1", "C5"), ("1", "C5"))})
    with pytest.raises(Refused):
        master.put("p", work, "omr_fix")
    # A new rhythm on the same notes: every mark stays with its note, and nothing is left over.
    work = fix(tmp_path, master.get("p"), {"op": "replace_measure", "measure": 1, "staves": lane(
        ("3/2", "A4"), ("1/2", "A4"), ("1", "C5"), ("1", "C5"))}, {"op": "transpose_note", "measure": 2, "staff": 1, "pitch": "F5", "semitones": 1})
    assert master.put("p", work, "omr_fix") == []
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/3/2/69 finger": "2", "1/1/2/72 finger": "3", "1/1/3/72 tie": "hold",
                                        "2/1/0/76 finger": "4", "2/1/1/78 finger": "5"}
    work = fix(tmp_path, master.get("p"), {"op": "split_measure", "measure": 1, "first": {"staves": lane(("3/2", "A4"), ("1/2", "A4"))},
                                           "second": {"staves": lane(("1", "C5"), ("1", "C5"))}})
    assert master.put("p", work, "omr_fix") == []
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/3/2/69 finger": "2", "2/1/0/72 finger": "3", "2/1/1/72 tie": "hold",
                                        "3/1/0/76 finger": "4", "3/1/1/78 finger": "5"}


def test_a_tool_may_finger_a_note_he_never_touched(master):
    master.start("p", score("A4q1 C5q"), "mac")
    work = with_marks(master.get("p"), {(A1, FINGER): "5", ("1/1/1/72", FINGER): "3"})
    assert master.put("p", work, "annotate_scan") == [f"finger 5 at {A1}"]
    assert marks(master.build("p")) == {f"{A1} finger": "1", "1/1/1/72 finger": "3"}


def test_put_refuses_a_copy_that_is_out_of_date_and_a_dry_run_changes_nothing(master):
    master.start("p", score("A4q1 C5q"), "mac")
    stale, work = master.get("p"), master.get("p").replace(b"<step>C</step>", b"<step>D</step>")
    head = master.head("p")
    master.put("p", work, "tool", dry_run=True)
    assert master.head("p") == head and master.db.execute("SELECT count(*) FROM versions").fetchone()[0] == 1
    master.put("p", work, "tool")
    with pytest.raises(Refused, match="take a new one"):
        master.put("p", stale, "tool")


def test_we_can_place_one_by_hand(master):
    master.start("p", score("A4e1 A4e2 C5e3"), "mac")
    new = score("A4e A4e A4e C5e")
    place = {"1/1/0/69": "1/1/1/2/69", "1/1/1/2/69": "1/1/1/69"}
    master.put("p", new, "by hand", place=place | {"1/1/1/72": "1/1/3/2/72"})
    assert marks(master.build("p")) == {"1/1/1/2/69 finger": "1", "1/1/1/69 finger": "2", "1/1/3/2/72 finger": "3"}


# --- the old way, for the shadow week ---

def test_a_score_file_written_by_the_old_app_gives_its_changes(master):
    data = score("A4q1 ~A4q2 C5q3")
    master.start("p", data, "mac")
    assert master.observe("p", data, "mac") == 0
    his = with_marks(data, {(A1, FINGER): "4", (A2, FINGER): "2", ("1/1/2/72", FINGER): "3"})
    assert master.observe("p", his, "mac") == 2  # one changed, one tie taken away
    assert marks(master.build("p")) == marks(his)
    assert master.observe("p", his, "mac") == 0


def test_a_file_that_never_knew_of_a_newer_edit_does_not_undo_it(master):
    data = score("A4q1 C5q2")
    master.start("p", data, "mac")
    master.receive(Device(master, "tablet").tap(A1, "4"))
    assert master.observe("p", data, "mac") == 0
    assert marks(master.build("p")) == {f"{A1} finger": "4", "1/1/1/72 finger": "2"}
    # What he does change there goes in, and nothing else.
    assert master.observe("p", with_marks(data, {(A1, FINGER): "1", ("1/1/1/72", FINGER): "5"}), "mac") == 1
    assert marks(master.build("p")) == {f"{A1} finger": "4", "1/1/1/72 finger": "5"}
    # On the same note without the 4 on screen: the newer stands, and he can be told.
    assert master.observe("p", with_marks(data, {(A1, FINGER): "2", ("1/1/1/72", FINGER): "5"}), "mac") == 1
    s = master.settle("p")
    assert s.marks[A1, FINGER] == "2" and [lost["value"] for lost, _ in s.unseen] == ["4"]


def test_a_file_from_before_our_repair_does_not_undo_the_repair(master):
    data = score("A4q1 C5q2")
    master.start("p", data, "mac")
    master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "tool")
    head = master.head("p")
    assert master.observe("p", data, "mac") == 0
    assert master.observe("p", with_marks(data, {(A1, FINGER): "1", ("1/1/1/72", FINGER): "4"}), "mac") == 1
    assert master.head("p") == head and marks(master.build("p")) == {f"{A1} finger": "1", "1/1/1/74 finger": "4"}
    # When the repair reaches it, with his 4 on the corrected note, that is no edit.
    assert master.observe("p", master.build("p"), "mac") == 0
    # Notes corrected there from what we have: ours follow, his marks with them.
    his = with_marks(score("B4q D5q"), {("1/1/0/71", FINGER): "1", ("1/1/1/74", FINGER): "3"})
    assert master.observe("p", his, "mac") == 1
    assert master.head("p") == notes_hash(his) and marks(master.build("p")) == marks(his)


def test_a_file_from_a_computer_we_never_looked_at_is_not_compared_with_the_macs(master):
    data = score("A4q1 ~A4q")
    master.start("p", data, "mac")
    with pytest.raises(Refused, match="we don't know what the file on pc was"):
        master.observe("p", with_marks(data, {(A1, FINGER): "1"}), "pc")
    assert marks(master.build("p")) == marks(data)


def test_a_part_that_fails_leaves_the_rest_of_the_whole(master):
    with master.writing():
        keep = lambda name: master.db.execute("INSERT INTO arrived VALUES (?)", (name,))  # noqa: E731
        keep("a")
        with pytest.raises(ZeroDivisionError), master.writing():
            keep("b")
            1 / 0
        with master.writing():
            keep("c")
    assert [r["file"] for r in master.db.execute("SELECT file FROM arrived ORDER BY file")] == ["a", "c"]


def test_mixes_and_backups_are_no_pieces(tmp_path):
    for name in ("p", "p-my-mix", "other", "p.pre-1"):
        (tmp_path / f"{name}.musicxml").write_bytes(score("A4q1"))
    (tmp_path / "mixes.json").write_text(json.dumps({"p": {"file": "other.musicxml"}}))
    main(["--db", str(tmp_path / "l.db"), "import", str(tmp_path)])
    m = opened(tmp_path / "l.db")
    assert m.pieces() == ["p"]
    m.db.close()
    (tmp_path / "mixes.json").write_text("{")
    assert main(["--db", str(tmp_path / "l2.db"), "import", str(tmp_path)]) == 2


def test_a_file_corrected_while_ours_was_too_is_named_and_looked_at_again(master):
    data = score("A4q1 C5q2")
    master.start("p", data, "mac")
    master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "tool")
    for _ in range(2):
        with pytest.raises(Refused, match="so were ours"):
            master.observe("p", with_marks(score("A4q C5q E5q"), {(A1, FINGER): "3"}), "mac")
    assert marks(master.build("p")) == {f"{A1} finger": "1", "1/1/1/74 finger": "2"}


def test_a_file_with_other_notes_whose_marks_cannot_be_followed_is_named(master):
    data, other = score("A4e1 A4e2 C5e3"), score("A4e A4e A4e C5e")
    master.start("p", data, "mac")
    master.register("p", other, "tablet")
    master.put("p", master.get("p").replace(b"<step>C</step>", b"<step>D</step>"), "tool")
    with pytest.raises(Refused, match="can't tell which marks"):
        master.observe("p", with_marks(other, {("1/1/0/69", FINGER): "1"}), "mac")
    assert marks(master.build("p")) == {"1/1/0/69 finger": "1", "1/1/1/2/69 finger": "2", "1/1/1/74 finger": "3"}


# --- everything at once ---

NOTES = ["A4", "A4", "C5", "E5", "A4", "C5"]


@pytest.mark.parametrize("seed", range(60))
def test_no_order_of_taps_repairs_restarts_and_restores_loses_an_edit(tmp_path, seed):
    """Three devices, away or not, sending late, twice or torn; repairs in between; the list restored from a backup.

    Every edit is in the score, waiting, or replaced by a newer one of his: the three add up to all of them, always."""
    roll = random.Random(seed)
    file = tmp_path / "list.db"
    master = opened(file)
    master.start("p", score(*(" ".join(f"{n}e{roll.choice(['', '1', '2'])}" for n in NOTES) for _ in range(3))), "mac")
    devices = [Device(master, n) for n in ("mac", "tablet", "desk")]
    sent: dict[str, dict] = {}  # every tap ever made: a device keeps them
    home = {d.name: [] for d in devices}  # not sent yet
    clock, backup = 1_000_000, None

    def account():
        s = master.settle("p")
        his = {e["id"]: e for e in master.db.execute("SELECT * FROM edits WHERE source = ?", (HIS,))}
        standing = {e["id"]: at for at, e in s.standing.items()}
        real = Sheet(master.build("p")).marks()
        for id, e in his.items():
            assert (id in standing) + (id in s.waiting) + (id in s.replaced) == 1
            if id in standing:
                assert real.get(standing[id], "") == e["value"]
            if id in s.replaced:
                assert s.replaced[id] in standing
        assert set(real) <= set(s.standing)
        return his

    for _ in range(40):
        clock += roll.choice([50, 5_000, 900_000])
        d = roll.choice(devices)
        step = roll.choice(["tap"] * 5 + ["send"] * 4 + ["look"] * 3 + ["repair"] * 2 + ["restart", "backup", "restore", "torn"])
        if step == "tap":
            at = roll.choice([n for n in master.sheet("p", d.notes).notes if n.bar == 1 and master.sheet("p", d.notes).only(n.key)] or [None])
            if at is None:
                continue
            kind = roll.choice([FINGER, TIE])
            tap = d.tap("0/0/0/0", roll.choice(["", "1", "2", "5"] if kind == FINGER else ["", "hold"]), kind, clock)
            tap["marks"][0].update(measure=at.bar, staff=at.staff, onset=float(at.onset), midi=float(at.midi))
            sent[tap["id"]] = tap
            home[d.name].append(tap)
        elif step == "send":
            order = home[d.name] + ([roll.choice(list(sent.values()))] if sent else [])
            roll.shuffle(order)
            for tap in order:
                assert master.receive(json.loads(json.dumps(tap))) in ("stored", "known")
            home[d.name] = []
        elif step == "torn":
            assert master.receive({"id": uuid.uuid4().hex, "piece": "p"}) == "refused"
        elif step == "look":
            d.look()
        elif step == "repair":
            sheet = Sheet(master.get("p"))
            kind = roll.choice(["pitch", "bar", "length"])
            if kind == "bar":
                next(p for p in sheet.root if sheet.bars[0] in list(p)).insert(roll.randrange(4), Sheet(score("A4e A4e C5e")).bars[0])
            elif kind == "pitch":
                roll.choice(sheet.notes).element.find("pitch/step").text = roll.choice("BDFG")
            else:
                roll.choice(sheet.notes).element.find("duration").text = "2"
            before, old = master.settle("p").marks, Sheet(master.get("p"))
            try:
                master.put("p", sheet.data(), "tool")
            except Refused:
                assert master.settle("p").marks == before
            else:
                now = {n.element.get("mt-note"): n.key for n in Sheet(sheet.data()).notes}
                to = {n.key: now[n.element.get("mt-note")] for n in old.notes}
                assert master.settle("p").marks == {(to[k], kind): v for (k, kind), v in before.items()}
        elif step == "restart":
            master.db.close()
            master = opened(file)
        elif step == "backup":
            backup = file.read_bytes()
        elif step == "restore" and backup:
            master.db.close()
            file.write_bytes(backup)
            master = opened(file)
            master.renew()
            for each in devices:  # the id changed: each sends everything again, and starts from what there is
                for tap in [t for t in sent.values() if t["device"] == each.name and t not in home[each.name]]:
                    master.receive(tap)
        for each in devices:
            each.master = master
            if step == "restore" and backup:
                each.look()
        account()
    for tap in sent.values():
        master.receive(tap)
    his = account()
    assert set(his) == {m["id"] for t in sent.values() for m in t["marks"]}
    master.db.close()


# --- the commands ---

def test_the_commands(tmp_path, capsys):
    folder, db, work = tmp_path / "in", tmp_path / "list.db", tmp_path / "work.musicxml"
    folder.mkdir()
    (folder / "a.musicxml").write_bytes(score("A4q1 C5q"))
    (folder / "a.pre-9.musicxml").write_bytes(b"old")
    run = lambda *a: main(["--db", str(db), *map(str, a)])  # noqa: E731
    assert run("import", folder) == 0 and run("get", "a", work) == 0
    work.write_bytes(work.read_bytes().replace(b"<step>C</step>", b"<step>D</step>"))
    assert run("put", "a", work, "--by", "me", "--dry-run") == 0 and run("put", "a", work, "--by", "me") == 0
    assert run("put", "a", work, "--by", "me") == 2
    assert run("status") == 0 and run("build", tmp_path / "out") == 0
    assert "REFUSED" in capsys.readouterr().err
    assert marks((tmp_path / "out" / "a.musicxml").read_bytes()) == {f"{A1} finger": "1"}
    assert b"mt-" not in (tmp_path / "out" / "a.musicxml").read_bytes()


def test_numbers_without_the_notes_they_were_given_on_are_refused(master):
    """A tool that drops the root's own attribute but keeps the numbers: nothing says how old they are."""
    master.start("p", score("A4q1 B4q C5h"), "mac")
    old = master.get("p")
    master.put("p", old.replace(b"<step>B</step>", b"<step>D</step>"), "tool")
    lost = old.replace(b' mt-from="' + notes_hash(score("A4q1 B4q C5h")).encode() + b'"', b"")
    assert lost != old
    with pytest.raises(Refused, match="which notes"):
        master.put("p", lost, "tool")
    with pytest.raises(Refused, match="which notes"):  # the bars alone will do
        master.put("p", re.sub(rb' mt-note="[0-9]+"', b"", lost), "tool")
    with pytest.raises(Refused, match="which notes"):  # and so will the notes
        master.put("p", re.sub(rb' mt-bar="[0-9]+"', b"", lost), "tool")


@pytest.mark.parametrize("name", ["klingon", "UTF-7", "idna"])
def test_an_encoding_nobody_knows_is_a_score_we_cannot_read(master, name):
    bad = score("A4q").replace(b'"UTF-8"', f'"{name}"'.encode())
    with pytest.raises(ValueError):
        Sheet(bad)
    with pytest.raises(ValueError):
        notes_hash(bad)
    master.start("p", score("A4q"), "mac")
    with pytest.raises(Refused):
        master.put("p", bad, "tool")
