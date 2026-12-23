"""#8543: no finger or tie of his is ever lost, moved to another note, or put back after he took it away."""
import json
import random
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import omr_fix  # noqa: E402
from score_master import HIS, Master, Refused, main  # noqa: E402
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
        body, length = "", 0
        for word in bar.split():
            if word == "|":
                body, length = body + f"<backup><duration>{length}</duration></backup>", 0
            else:
                body += note(word)
                length += 0 if "+" in word else LENGTH[word.strip("+~")[1 if word[0] == "r" else 2]][1]
        divisions = "<attributes><divisions>2</divisions></attributes>" if not i else ""
        out.append(f'<measure number="{i + 1}">{divisions}{body}</measure>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<score-partwise version="4.0"><part-list><score-part id="P1"><part-name>P</part-name>'
            f'</score-part></part-list><part id="P1">{"".join(out)}</part></score-partwise>').encode()


def marks(data: bytes) -> dict:
    return {f"{key} {kind}": value for (key, kind), value in Sheet(data).marks().items()}


def opened(file: Path) -> Master:
    m = Master(file)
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
        bar, staff, onset, midi = key.split("/")
        return {"id": f"{self.name}-{self.counter}", "piece": self.piece, "notes": self.notes, "device": self.name, "counter": self.counter,
                "made": made, "master": self.id, "seen": self.seen,
                "marks": [{"id": f"{self.name}-{self.counter}-0", "kind": kind, "value": value, "measure": int(bar), "staff": int(staff),
                           "onset": float(onset), "midi": int(midi)}]}


A1, A2 = "1/1/0/69", "1/1/1/69"


# --- the start ---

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


def test_an_edit_from_before_the_list_is_known_and_never_applied(master):
    master.start("p", score("A4q A4q"), "mac")
    mac = Device(master, "mac")
    old = mac.tap(A2, "hold", TIE)
    master.remember(old["marks"][0]["id"], "p", "{}")
    assert master.receive(old) == "known"
    assert marks(master.build("p")) == {}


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


@pytest.mark.parametrize("broken", [None, 7, {}, {"piece": "p"}, "marks", "value", "nan"])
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
        else:
            tap["made"] = float("nan")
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
    assert master.observe("p", data, "mac file") == 0
    his = with_marks(data, {(A1, FINGER): "4", (A2, FINGER): "2", ("1/1/2/72", FINGER): "3"})
    assert master.observe("p", his, "mac file") == 2  # one changed, one tie taken away
    assert marks(master.build("p")) == marks(his)
    assert master.observe("p", his, "mac file") == 0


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
