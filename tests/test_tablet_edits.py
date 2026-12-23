"""#8543: from the tablet come fingers and ties and nothing else, only signed, only from home, and only once switched on."""
import hashlib
import http.client
import json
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

        def sync(self, taps=(), have=None, now=None, key=KEY, **headers):
            text = json.dumps({"now": now or round(time.time() * 1000), "taps": list(taps), "have": have or {}}).encode()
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
    assert home.sync([t], {"p": first["tag"]}) | {"contact": 0} == {"kept": [t["id"]], "contact": 0, "pieces": [], "more": False}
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


def test_the_tablets_own_clock_is_known_to_the_sync(home):
    home.sync(now=round(time.time() * 1000) + 3_600_000)
    assert abs(Tablet("tablet", home.root).clock_ahead() - 3_600_000) < 5000


def test_the_key_is_in_no_log(home, capsys):
    home.sync([tap()])
    out = capsys.readouterr()
    assert "tablet" in out.out and KEY not in out.out + out.err


def test_signs_as_the_page_does():
    """The same line is in webEdits.test.ts."""
    assert tablet_edits.sign(KEY.encode(), b"tablet", b'{"now":1}') == "f8c1157a3ae1ccb635f63610fa548f44bc5818db192c876eed224706cd499314"
