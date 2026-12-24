"""#8543: from the tablet come fingers and ties and nothing else, only signed, only from home, and only once switched on."""
import hashlib
import http.client
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import tablet_beacon  # noqa: E402
import tablet_edits  # noqa: E402
from score_notes import notes_hash  # noqa: E402
from score_sync import Folder, Sync, Tablet  # noqa: E402
from test_score_master import marks, opened, score  # noqa: E402

KEY = "k" * 43
PLAIN = score("A4q A4q C5h")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The beacon with the route switched on, and what the page would do."""
    box, key = tmp_path / "tablet", tmp_path / "key"
    box.mkdir()
    key.write_text(KEY + "\n")
    monkeypatch.setattr(tablet_beacon.Handler, "TABLET_BOX", box)
    monkeypatch.setattr(tablet_beacon.Handler, "EDITS_KEY_FILE", key)
    monkeypatch.setattr(tablet_beacon.Handler, "ALLOW_TAILSCALE", True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), tablet_beacon.Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()

    class Home:
        root, key_file = box, key

        def post(self, body: bytes, **headers):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request("POST", "/tablet/sync", body=body, headers={k.replace("_", "-"): v for k, v in headers.items()})
            reply = conn.getresponse()
            out = reply.status, reply.read()
            conn.close()
            return out

        def sync(self, taps=(), have=None, now=None, key=KEY, at=None, **headers):
            text = json.dumps({"now": now or round(time.time() * 1000), "taps": list(taps), "have": have or {}} | ({"at": at} if at else {})).encode()
            signed = tablet_edits.sign(key.encode(), b"tablet", text).encode()
            status, body = self.post(signed + b"\n" + text, **headers)
            if status != 200:
                return status
            proof, _, out = body.partition(b"\n")
            assert proof == tablet_edits.sign(key.encode(), b"solace", signed, out).encode()
            return json.loads(out)

        def files(self):
            return sorted(p.relative_to(box).as_posix() for p in box.rglob("*") if p.is_file() and p.name != "clock.json")

    yield Home()
    server.shutdown()
    server.server_close()


def tap(value="2", onset=0, data=PLAIN, **more) -> dict:
    id = str(uuid.uuid4())
    now = round(time.time() * 1000)
    return {"id": id, "piece": "p", "device": "tablet-0a1b2c3d", "counter": now, "made": now, "master": "", "seen": 0, "notes": notes_hash(data),
            "marks": [{"id": f"{id}/0", "kind": "finger", "value": value, "measure": 1, "staff": 1, "onset": onset, "midi": 69}]} | more


def test_a_tap_on_the_tablet_is_everywhere_and_comes_back_to_it(home, tmp_path):
    (tmp_path / "pc").mkdir()
    (tmp_path / "pc" / "p.musicxml").write_bytes(PLAIN)
    sync = Sync(opened(tmp_path / "list.db"), [Folder("pc", tmp_path / "pc"), Tablet("tablet", home.root)], lambda line: None)
    sync.round()
    first = home.sync(have={"p": ""})["pieces"][0]
    assert first["musicxml"].encode() == (home.root / "p.musicxml").read_bytes()
    t = tap(master=first["manifest"]["master"], seen=first["manifest"]["number"], notes=first["manifest"]["notes"])
    assert home.sync([t], {"p": first["tag"]}) | {"contact": 0, "at": 0} == {"kept": [t["id"]], "contact": 0, "pieces": [], "more": False, "at": 0}
    sync.round()
    after = home.sync(have={"p": first["tag"]})
    assert after["pieces"][0]["manifest"]["got"] == [t["marks"][0]["id"]] and abs(after["contact"] - time.time() * 1000) < 60_000
    assert list(marks((tmp_path / "pc" / "p.musicxml").read_bytes()).values()) == ["2"]
    assert after["pieces"][0]["musicxml"].encode() == (tmp_path / "pc" / "p.musicxml").read_bytes()
    assert home.sync(have={"p": after["pieces"][0]["tag"]})["pieces"] == []


def test_switched_off_without_its_key_or_its_folder(home):
    home.key_file.write_text("short")
    assert home.sync([tap()]) == 503
    home.key_file.unlink()
    assert home.sync([tap()]) == 503
    home.key_file.write_text(KEY)
    home.root.rmdir()
    assert home.sync([tap()]) == 503 and not home.root.exists()


@pytest.mark.parametrize("off", [{"key": "x" * 43}, {"X_Forwarded_For": "198.51.100.7"}])
def test_a_wrong_key_or_a_way_around_leaves_nothing(home, off):
    assert home.sync([tap()], **off) in (401, 403) and home.files() == []


def test_never_over_tailscale_even_where_the_updates_are(home, monkeypatch):
    monkeypatch.setattr(tablet_beacon, "TAILSCALE_NET", tablet_beacon.ipaddress.ip_network("127.0.0.0/8"))
    assert home.sync([tap()]) == 403 and home.files() == []


def test_a_message_changed_on_the_way_is_refused(home):
    text = json.dumps({"now": 1, "taps": [tap()], "have": {}}).encode()
    signed = tablet_edits.sign(KEY.encode(), b"tablet", text).encode()
    assert home.post(signed + b"\n" + text.replace(b'"value": "2"', b'"value": "3"'))[0] == 401
    assert home.post(b"")[0] == 401 and home.post(b"\xff\n{}")[0] == 401 and home.files() == []


BAD = {
    "a name that walks": {"id": "../../../../evil"}, "a counter that is text": {"counter": "../1"}, "a counter that is true": {"counter": True},
    "another device": {"device": "mac-0a1b2c3d"}, "no marks": {"marks": []}, "one thing more": {"score": "<x/>"}, "a huge number": {"made": 10**400},
    "a long name": {"piece": "p" * 301},
}


@pytest.mark.parametrize("why", BAD)
def test_what_is_not_a_tap_never_reaches_the_disk(home, why):
    good = tap()
    assert home.sync([tap(**BAD[why]), "x", None, good])["kept"] == [good["id"]]
    assert home.files() == [f"edits/{good['counter']:08d}-{good['id']}.json"]


@pytest.mark.parametrize("mark", [{"value": "6"}, {"kind": "note"}, {"kind": ["finger"]}, {"midi": float("nan")}, {"id": "other"}, {"measure": 1.5}, {"more": 1}])
def test_a_mark_is_a_finger_or_a_tie(home, mark):
    t = tap()
    t["marks"][0] |= mark
    assert home.sync([t])["kept"] == [] and home.files() == []


def test_a_tap_that_is_there_is_never_written_over(home):
    t = tap()
    assert home.sync([t])["kept"] == home.sync([t])["kept"] == [t["id"]]
    before = (home.root / home.files()[0]).read_bytes()
    t["marks"][0]["value"] = "4"
    assert home.sync([t])["kept"] == [] and (home.root / home.files()[0]).read_bytes() == before


def test_a_score_being_replaced_or_outside_the_folder_is_not_sent(home, tmp_path):
    (tmp_path / "secret.musicxml").write_bytes(PLAIN)
    (home.root / "p.musicxml").write_bytes(PLAIN)  # its manifest isn't there
    assert home.sync(have={"p": "", "../secret": "", "nowhere": ""})["pieces"] == []


def test_many_scores_come_a_few_at_a_time(home):
    (home.root / "master").mkdir()
    for i in range(13):
        (home.root / f"p{i}.musicxml").write_bytes(PLAIN)
        (home.root / "master" / f"p{i}.{hashlib.sha256(PLAIN).hexdigest()[:16]}.json").write_text("{}")
    have = {f"p{i}": "" for i in range(13)}
    first = home.sync(have=have)
    have |= {p["piece"]: p["tag"] for p in first["pieces"]}
    second = home.sync(have=have)
    assert (len(first["pieces"]), first["more"], len(second["pieces"]), second["more"]) == (10, True, 3, False)


def test_one_manifest_that_cannot_be_read_holds_up_no_other_piece(home, capsys):
    (home.root / "master").mkdir()
    for piece in "abc":
        data = PLAIN + piece.encode() if piece != "b" else b"\xff" + PLAIN
        (home.root / f"{piece}.musicxml").write_bytes(data)
        (home.root / "master" / f"{piece}.{hashlib.sha256(data).hexdigest()[:16]}.json").write_text('{"torn' if piece == "a" else "{}")
    t = tap()
    reply = home.sync([t], {p: "" for p in "abc"})
    assert ([p["piece"] for p in reply["pieces"]], reply["more"], reply["kept"]) == (["c"], False, [t["id"]])
    said = capsys.readouterr().out
    assert "a can't be sent" in said and "b can't be sent" in said


def test_solace_answers_a_question_with_nothing_in_it(home):
    """What the page asks first, wherever it is: the signed answer says this is Solace (webEdits.ts, post)."""
    text = json.dumps({"now": round(time.time() * 1000), "taps": [], "have": {}, "hello": str(uuid.uuid4())}).encode()
    signed = tablet_edits.sign(KEY.encode(), b"tablet", text).encode()
    status, body = home.post(signed + b"\n" + text)
    proof, _, out = body.partition(b"\n")
    assert status == 200 and proof == tablet_edits.sign(KEY.encode(), b"solace", signed, out).encode()
    said = json.loads(out)
    assert abs(said.pop("at") - time.time() * 1000) < 5000
    assert said == {"kept": [], "contact": None, "pieces": [], "more": False} and home.files() == []


def test_the_beacon_starts_without_the_code_of_the_list(tmp_path):
    """The updates and the log go on whatever is wrong with the list; the route itself is off then."""
    code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.modules['score_sync'] = sys.modules['score_master'] = None\n"
            "import tablet_beacon as b\n"
            "class H(b.Handler):\n"
            "    def __init__(self): pass\n"
            "    def _tablet_fail(self, kind, status): print(kind, status)\n"
            "H()._tablet_sync()")
    ran = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts")], capture_output=True, text=True)
    assert (ran.returncode, ran.stdout.split()[-2:]) == (0, ["sync", "503"]), ran.stderr


def test_a_key_holder_can_change_nothing_but_fingers_and_ties(home, tmp_path, monkeypatch):
    """What Todd is told before this is switched on: "Nothing else on Solace can be changed this way"."""
    pc, library, release = tmp_path / "pc", tmp_path / "library", tmp_path / "release"
    for d in (pc, library, release):
        d.mkdir()
    for d in (pc, library):
        (d / "p.musicxml").write_bytes(PLAIN)
    (release / "current.txt").write_text("r1")
    (tmp_path / "his.txt").write_text("his")
    log = library / "review" / "p.events.jsonl"
    log.parent.mkdir()
    log.write_text('{"kind":"confirm_system"}\n')
    roots = {Path.cwd(), Path(Path.cwd().anchor), Path(tmp_path.anchor), tmp_path.parent}  # where the walks below would come out

    def outside():
        return {p for root in roots for name in ("*his*", "*evil*") for p in root.glob(name)}
    around = outside()
    monkeypatch.setattr(tablet_beacon.Handler, "RELEASE_ROOT", release)
    master = opened(tmp_path / "list.db")
    master.start("p", PLAIN, "pc")
    sync = Sync(master, [Folder("pc", pc), Folder("library", library, read_only=True), Tablet("tablet", home.root)], lambda line: None)
    sync.round()

    def everything():
        return {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "list.db" not in p.name}
    before, notes = everything(), master.head("p")
    walks = ["../his", "..\\his", "/his", "\\his", str(tmp_path / "his"), "C:his", "p:x", "edits/../../his", "%2e%2e/his", "p\x00", "CON", "."]
    hostile = [tap(**{field: walk}) for walk in walks for field in ("id", "piece", "device", "master", "notes")]
    for walk in walks:
        for field in ("id", "kind", "value"):
            hostile.append(tap())
            hostile[-1]["marks"][0][field] = walk
    hostile += [tap(musicxml="<x/>"), tap(marks=[PLAIN.decode()]), PLAIN.decode(), {"file": "p.musicxml", "data": PLAIN.decode()}, tap(counter=-1), [tap()]]
    kept = []
    for i in range(0, len(hostile), 25):
        kept += home.sync(hostile[i:i + 25], {walk: "" for walk in walks})["kept"]
    old = tap("3")
    assert home.sync([old])["kept"] == home.sync([old])["kept"] == [old["id"]]  # sent once more by someone who overheard it
    assert home.post(b"x" * 100)[0] == 401
    after = everything()
    for name in before.keys() | after.keys():
        if before.get(name) != after.get(name):
            assert re.fullmatch(r"tablet/(edits/[0-9]+-[0-9a-f-]{36}\.json|clock\.json)", name), name
    # Those that were kept name a piece or a list nobody has: words, not a way.
    assert all(json.loads(v)["id"] in {*kept, old["id"]} for name, v in after.items() if re.search(r"/edits/[0-9]", name))
    try:
        assert home.post(b"x" * (tablet_edits.MOST_BYTES + 1))[0] == 413
    except ConnectionError:  # refused before it was all sent
        pass

    assert outside() == around
    sync.round()
    end = everything()
    # A finger from the tablet is one like any other: his confirmed lines in Review go on standing, by one more line.
    said = end.pop("library/review/p.events.jsonl").splitlines()
    assert said[0] == after.pop("library/review/p.events.jsonl").strip() and [json.loads(x)["kind"] for x in said[1:]] == ["fingered"]
    assert master.pieces() == ["p"] and master.head("p") == notes
    changed = {name for name in after.keys() | end.keys() if after.get(name) != end.get(name)}
    for name in changed:
        assert re.match(r"(pc|library|tablet)/(p\.musicxml$|master/|edits/contact\.json$)", name), name
    for d in (pc, library, home.root):
        data = (d / "p.musicxml").read_bytes()
        assert notes_hash(data) == notes and list(marks(data).values()) == ["3"]
    assert outside() == around and end["his.txt"] == b"his" and end["release/current.txt"] == b"r1"
    (library / "p.musicxml").chmod(0o666)
    master.db.close()


HOUR = 3_600_000


def test_the_tablets_own_clock_is_known_to_the_sync(home):
    """Also when it is put right later: forward or back, the newest word counts."""
    for ahead in (HOUR, 0, -HOUR):
        home.sync(now=round(time.time() * 1000) + ahead, at=home.sync()["at"])
        assert abs(Tablet("tablet", home.root).clock_ahead() - ahead) < 5000


@pytest.mark.parametrize("later", [0, 10, 3600], ids=["at once", "soon", "much later"])
def test_an_old_message_sent_again_never_sets_the_clock_back(home, monkeypatch, later):
    """Whoever overheard it at home can send it again; its taps are here already, its time is not the tablet's."""
    real, sent = time.time, []
    post = home.post
    monkeypatch.setattr(home, "post", lambda body, **more: sent.append(body) or post(body, **more), raising=False)
    home.sync([tap()], now=round(real() * 1000) + HOUR, at=home.sync()["at"])
    old = sent[-1]
    home.sync(now=round(real() * 1000) + 2 * HOUR, at=home.sync()["at"])  # its clock was set meanwhile
    before = Tablet("tablet", home.root).clock_ahead()
    monkeypatch.setattr(tablet_edits.time, "time", lambda: real() + later)
    assert post(old)[0] == 200 and Tablet("tablet", home.root).clock_ahead() == before


def test_after_our_own_clock_was_put_back_the_tablets_is_learned_again(home, monkeypatch):
    home.sync(at=home.sync()["at"])
    real = time.time
    monkeypatch.setattr(tablet_edits.time, "time", lambda: real() - 3600)
    home.sync(now=round(real() * 1000), at=home.sync()["at"])
    assert abs(Tablet("tablet", home.root).clock_ahead() - HOUR) < 5000


def test_a_clock_being_written_just_now_is_not_taken_for_none(home, monkeypatch):
    (home.root / "clock.json").write_text('{"ahead": 7, "at": 1}')
    real, busy = Path.read_bytes, [1, 1, 1]

    def read(path):
        if path.name == "clock.json" and busy:
            busy.pop()
            raise PermissionError("in use")
        return real(path)
    monkeypatch.setattr(Path, "read_bytes", read)
    assert Tablet("tablet", home.root).clock_ahead() == 7


def test_a_message_kept_back_on_the_way_says_nothing_of_the_clock(home, monkeypatch):
    """Nor one from a page that slept between Solace's answer and its own."""
    at, real = home.sync()["at"], time.time
    monkeypatch.setattr(tablet_edits.time, "time", lambda: real() + 3600)
    t = tap()
    assert home.sync([t], now=round(real() * 1000), at=at)["kept"] == [t["id"]] and Tablet("tablet", home.root).clock_ahead() == 0
    for bad in ("x", True, 10**400, -1, round(real() * 1000) + 5 * HOUR):  # not a time Solace ever gave
        home.sync(now=5, at=bad)
        assert Tablet("tablet", home.root).clock_ahead() == 0


def test_the_key_is_in_no_log(home, capsys):
    home.sync([tap()])
    said, end = "", time.time() + 5
    while "tablet" not in said and time.time() < end:  # the line comes after the answer
        time.sleep(0.01)
        said += "".join(capsys.readouterr())
    assert "tablet" in said and KEY not in said


def test_signs_as_the_page_does():
    """The same line is in webEdits.test.ts."""
    assert tablet_edits.sign(KEY.encode(), b"tablet", b'{"now":1}') == "f8c1157a3ae1ccb635f63610fa548f44bc5818db192c876eed224706cd499314"
