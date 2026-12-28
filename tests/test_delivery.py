"""Isolated integration tests for the delivery scripts and the Pinocchio gate."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest


BASH = "C:/Program Files/Git/bin/bash.exe"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SLUG = "test-piece"
NAME = f"{SLUG}.musicxml"
SCORE = b"<score-partwise><movement-title>Test Piece</movement-title></score-partwise>"
PAGE = b"test scan page"

requires_bash = pytest.mark.skipif(
    not Path(BASH).is_file(), reason="Git for Windows Bash is required"
)

BASH_COMMAND = (
    'PATH="$(cygpath -u "$FAKE"):$PATH"; '
    '[[ "$(command -v ssh)" == "$(cygpath -u "$FAKE")/ssh" ]] || exit 99; '
    'exec bash "$0" "$@"'
)

FAKE_SSH = r"""#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
count=0
if [[ -f counter ]]; then
    count=$(cat counter)
fi
count=$((count + 1))
printf '%s\n' "$count" > counter
cat "reply-$count"
"""

FAKE_LAYOUT = """\
import argparse
import hashlib
import json
import os
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--library", type=Path, required=True)
parser.add_argument("slug")
args = parser.parse_args()

library = args.library
slug = args.slug
score = (library / f"{slug}.musicxml").read_bytes()
crop = f"review-pages/{slug}/s01.jpg"
(library / crop).parent.mkdir(parents=True, exist_ok=True)
(library / crop).write_bytes(b"test system crop")

layout = {
    "version": 1,
    "score_sha256": hashlib.sha256(score).hexdigest(),
    "match": os.environ.get("FAKE_MATCH", "exact"),
    "systems": [{"crop": crop}],
}
review = library / "review"
review.mkdir(parents=True, exist_ok=True)
(review / f"{slug}.layout.json").write_text(
    json.dumps(layout), encoding="utf-8"
)
"""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def state(*, connected=False, midi_enabled=True, invite=False):
    return json.dumps(
        {
            "ok": True,
            "rendererConnected": True,
            "device": {
                "connected": connected,
                "midiEnabled": midi_enabled,
            },
            "lastNoteAt": None,
            "invite": {"active": invite},
        }
    )


OFF = state()
CONNECTED = state(connected=True)


class Sandbox:
    def __init__(self, root):
        self.root = root
        self.scripts = root / "scripts"
        self.fake = root / "fake-bin"
        self.piano = root / "piano"
        self.library = self.piano / "library"
        self.solace = root / "Solace Pieces"
        self.athena = root / "Athena Pieces"
        self.record = root / "relaunch.json"
        self.score = root / "source.musicxml"
        self.page = root / "source.png"
        home = root / "home"
        temp = root / "temp"

        for folder in (
            self.scripts,
            self.fake,
            self.library,
            self.solace,
            self.athena,
            home,
            temp,
        ):
            folder.mkdir(parents=True, exist_ok=True)

        for name in (
            "deliver_piece.py",
            "sync_pieces.sh",
            "pinocchio_state.sh",
            "localcfg.py",
        ):
            shutil.copyfile(SCRIPTS / name, self.scripts / name)

        (self.scripts / "review_layout.py").write_bytes(FAKE_LAYOUT.encode("utf-8"))
        ssh = self.fake / "ssh"
        ssh.write_bytes(FAKE_SSH.encode("utf-8"))
        ssh.chmod(0o755)

        self.score.write_bytes(SCORE)
        self.page.write_bytes(PAGE)

        # Keep machine-specific configuration and shell startup files out of
        # the subprocesses. Bash's `python` should use the pytest interpreter.
        self.env = {
            key: os.environ[key]
            for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT")
            if key in os.environ
        }
        self.env.update(
            PATH=os.pathsep.join(
                [str(Path(sys.executable).parent), os.environ.get("PATH", "")]
            ),
            HOME=home.as_posix(),
            USERPROFILE=str(home),
            TEMP=str(temp),
            TMP=str(temp),
            TMPDIR=temp.as_posix(),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONUTF8="1",
            FAKE=self.fake.as_posix(),
            MIDITUTOR_LIBRARY=self.library.as_posix(),
            MIDITUTOR_PIANO_ROOT=self.piano.as_posix(),
            LIBRARY=self.library.as_posix(),
            SOLACE_PIECES=self.solace.as_posix(),
            ATHENA_PIECES=self.athena.as_posix(),
            PIECES_DEST=(root / "Mac Pieces").as_posix(),
            PINOCCHIO_HOST="",
            PIANO_OFF_WAIT="0",
            RELAUNCH_RECORD=self.record.as_posix(),
        )

    def run(self, *command):
        return subprocess.run(
            [str(arg) for arg in command],
            cwd=self.root,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )

    def bash(self, name, *args):
        result = self.run(
            BASH,
            "-c",
            BASH_COMMAND,
            (self.scripts / name).as_posix(),
            *args,
        )
        assert result.returncode != 99, f"Fake ssh was not selected:\n{result.stdout}"
        return result

    def gate(self, *replies, args=()):
        self.env["PINOCCHIO_HOST"] = "fake"
        for number, reply in enumerate(replies, 1):
            data = f"{reply}\nPID:123\nETIME:13:00\n"
            (self.fake / f"reply-{number}").write_bytes(data.encode("utf-8"))

        result = self.bash("pinocchio_state.sh", *args)
        counter = self.fake / "counter"
        assert counter.is_file(), result.stdout
        assert int(counter.read_text(encoding="utf-8")) == len(replies), result.stdout
        return result

    def deliver(self, action, *args):
        return self.run(
            sys.executable,
            self.scripts / "deliver_piece.py",
            SLUG,
            action,
            *args,
        )

    def go(self):
        return self.deliver("go", "--score", self.score, "--pages", self.page)

    def sync(self):
        self.env.pop("MIDITUTOR_LIBRARY", None)
        return self.bash("sync_pieces.sh")


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(tmp_path)


def assert_delivered(result):
    assert result.returncode == 0, result.stdout
    assert "DELIVERED:" in result.stdout
    assert "NOT DELIVERED" not in result.stdout


def assert_refused(result):
    assert result.returncode != 0, result.stdout
    assert "NOT DELIVERED" in result.stdout


def assert_no_delivery(sandbox):
    for folder in (sandbox.library, sandbox.solace, sandbox.athena):
        assert not (folder / NAME).exists()
        assert not (folder / "trust.json").exists()
        assert not (folder / "pages" / SLUG).exists()
        assert not (folder / "review" / f"{SLUG}.layout.json").exists()
        assert not (folder / "review-pages" / SLUG).exists()


@requires_bash
class TestPinocchioState:
    def test_piano_off_twice_opens_gate(self, sandbox):
        result = sandbox.gate(OFF, OFF)

        assert result.returncode == 0, result.stdout
        assert "piano off" in result.stdout
        assert "gate: OPEN" in result.stdout

    @pytest.mark.parametrize(
        ("second", "exit_code"),
        [
            pytest.param(CONNECTED, 1, id="connected"),
            pytest.param("garbage", 2, id="invalid-json"),
        ],
    )
    def test_piano_off_requires_confirmation(self, sandbox, second, exit_code):
        result = sandbox.gate(OFF, second)

        assert result.returncode == exit_code, result.stdout
        assert "piano off" not in result.stdout

    def test_connected_without_record_counts_from_launch(self, sandbox):
        result = sandbox.gate(CONNECTED)

        assert result.returncode == 1, result.stdout
        assert "none since launch 13 min" in result.stdout
        assert "gate: CLOSED" in result.stdout

    @pytest.mark.parametrize(
        ("pid", "written_ago", "exit_code"),
        [
            pytest.param("123", 13 * 60, 0, id="matching-record"),
            pytest.param("456", 13 * 60, 1, id="different-pid"),
            pytest.param("123", 13 * 3600, 1, id="expired-record"),
        ],
    )
    def test_relaunch_record(self, sandbox, pid, written_ago, exit_code):
        now = time.time()
        sandbox.record.write_text(
            json.dumps(
                {
                    "pid": pid,
                    "launched": now - 13 * 60,
                    "quiet_since": int((now - 3600) * 1000),
                    "written": now - written_ago,
                }
            ),
            encoding="utf-8",
        )

        result = sandbox.gate(CONNECTED)

        assert result.returncode == exit_code, result.stdout
        if exit_code == 0:
            assert "none since our relaunch" in result.stdout
            assert "gate: OPEN" in result.stdout
        else:
            assert "none since launch 13 min" in result.stdout
            assert "gate: CLOSED" in result.stdout

    def test_disabled_midi_does_not_mean_piano_off(self, sandbox):
        result = sandbox.gate(state(connected=False, midi_enabled=False))

        assert result.returncode == 1, result.stdout
        assert "piano off" not in result.stdout
        assert "gate: CLOSED" in result.stdout

    def test_error_reply_never_opens_gate(self, sandbox):
        result = sandbox.gate('{"error":"Unauthorized"}')

        assert result.returncode == 2, result.stdout
        assert "gate: OPEN" not in result.stdout

    def test_piano_off_opens_gate_even_with_active_invite(self, sandbox):
        invited = state(invite=True)
        result = sandbox.gate(invited, invited)

        assert result.returncode == 0, result.stdout
        assert "invite active: True" in result.stdout
        assert "piano off" in result.stdout
        assert "gate: OPEN" in result.stdout

    def test_record_writes_running_app_and_quiet_time(self, sandbox):
        before = time.time()
        result = sandbox.gate(CONNECTED, args=("record", "12345"))
        after = time.time()

        assert result.returncode == 0, result.stdout
        record = read_json(sandbox.record)
        assert record["pid"] == "123"
        assert record["quiet_since"] == 12345
        assert before - 780 - 1 <= record["launched"] <= after - 780 + 1
        assert before - 1 <= record["written"] <= after + 1


class TestDeliverPiece:
    def test_go_installs_review_and_distributes_score_and_trust(self, sandbox):
        result = sandbox.go()

        assert_delivered(result)
        library = sandbox.library
        assert (library / NAME).read_bytes() == SCORE
        assert (library / "pages" / SLUG / "01.png").read_bytes() == PAGE

        layout = read_json(library / "review" / f"{SLUG}.layout.json")
        assert layout["version"] == 1
        assert layout["score_sha256"] == hashlib.sha256(SCORE).hexdigest()
        assert layout["match"] == "exact"
        crop = f"review-pages/{SLUG}/s01.jpg"
        assert layout["systems"] == [{"crop": crop}]
        assert (library / crop).read_bytes() == b"test system crop"

        trust = read_json(library / "trust.json")
        assert trust[NAME]["status"] == "unverified"
        for folder in (sandbox.solace, sandbox.athena):
            assert (folder / NAME).read_bytes() == SCORE
            assert read_json(folder / "trust.json")[NAME] == trust[NAME]
            assert not (folder / "review").exists()
            assert not (folder / "review-pages").exists()
            assert not (folder / "pages").exists()

    def test_partial_layout_leaves_library_unchanged(self, sandbox):
        sandbox.env["FAKE_MATCH"] = "partial"

        result = sandbox.go()

        assert_refused(result)
        assert "partial" in result.stdout
        assert_no_delivery(sandbox)
        assert not any(sandbox.library.iterdir())

    def test_missing_pages_require_explicit_no_scan_reason(self, sandbox):
        result = sandbox.deliver("go", "--score", sandbox.score)

        assert_refused(result)
        assert "no scan pages" in result.stdout
        assert_no_delivery(sandbox)

        result = sandbox.deliver(
            "go", "--score", sandbox.score, "--no-scan", "midi"
        )

        assert_delivered(result)
        assert (sandbox.library / NAME).read_bytes() == SCORE
        trust = read_json(sandbox.library / "trust.json")
        assert trust[NAME]["note"] == "no scan: midi"
        assert not (sandbox.library / "pages" / SLUG).exists()
        assert not (sandbox.library / "review" / f"{SLUG}.layout.json").exists()

    def test_different_library_score_is_left_alone(self, sandbox):
        existing = b"<score-partwise>Original score</score-partwise>"
        (sandbox.library / NAME).write_bytes(existing)

        result = sandbox.go()

        assert_refused(result)
        assert "different library score" in result.stdout
        assert (sandbox.library / NAME).read_bytes() == existing
        assert not (sandbox.library / "pages" / SLUG).exists()
        assert not (sandbox.library / "trust.json").exists()
        assert not (sandbox.solace / NAME).exists()
        assert not (sandbox.athena / NAME).exists()

    def test_check_detects_changed_library_score(self, sandbox):
        assert_delivered(sandbox.go())
        assert_delivered(sandbox.deliver("check"))

        (sandbox.library / NAME).write_bytes(SCORE + b"\n<!-- edited -->")
        result = sandbox.deliver("check")

        assert_refused(result)
        assert "stale layout" in result.stdout

    def test_undo_keeps_a_piece_he_has_since_checked(self, sandbox):
        assert_delivered(sandbox.go())
        trust = read_json(sandbox.library / "trust.json")
        trust[NAME]["status"] = "checked"
        (sandbox.library / "trust.json").write_text(json.dumps(trust), encoding="utf-8")

        result = sandbox.deliver("undo")

        assert "Library: NOT undone" in result.stdout
        assert (sandbox.library / NAME).read_bytes() == SCORE
        assert (sandbox.library / "review-pages" / SLUG / "s01.jpg").exists()

    @pytest.mark.parametrize("edit_solace", [False, True], ids=["clean", "edited"])
    def test_undo_removes_only_unedited_deliveries(self, sandbox, edit_solace):
        assert_delivered(sandbox.go())
        destinations = (sandbox.library, sandbox.solace, sandbox.athena)
        for folder in destinations:
            assert (folder / NAME).read_bytes() == SCORE
            assert NAME in read_json(folder / "trust.json")

        edited = SCORE + b"\n<!-- local fingering edit -->"
        if edit_solace:
            (sandbox.solace / NAME).write_bytes(edited)

        result = sandbox.deliver("undo")

        assert result.returncode == 0, result.stdout
        for folder in destinations:
            if edit_solace and folder == sandbox.solace:
                assert (folder / NAME).read_bytes() == edited
                assert NAME in read_json(folder / "trust.json")
                assert "Solace: NOT undone" in result.stdout
                continue
            assert not (folder / NAME).exists()
            trust = folder / "trust.json"
            assert not trust.exists() or NAME not in read_json(trust)

        assert not (sandbox.library / "pages" / SLUG).exists()
        assert not (sandbox.library / "review-pages" / SLUG).exists()
        assert not (sandbox.library / "review" / f"{SLUG}.layout.json").exists()

        undo_log = sandbox.piano / "delivery-undo" / f"{SLUG}.json"
        if edit_solace:
            assert set(read_json(undo_log)) == {"Solace"}
        else:
            assert not undo_log.exists()


@requires_bash
class TestSyncPieces:
    def test_new_pieces_are_checked_for_scan_and_overlay(self, sandbox):
        library = sandbox.library
        missing = "missing-overlay"
        ready = "ready-overlay"
        unscanned = "no-scan"

        for slug in (missing, ready, unscanned):
            (library / f"{slug}.musicxml").write_bytes(SCORE)
        for slug in (missing, ready):
            pages = library / "pages" / slug
            pages.mkdir(parents=True)
            (pages / "01.png").write_bytes(PAGE)

        layout = sandbox.run(
            sys.executable,
            sandbox.scripts / "review_layout.py",
            "--library",
            library,
            ready,
        )
        assert layout.returncode == 0, layout.stdout

        result = sandbox.sync()

        assert result.returncode == 0, result.stdout
        assert not (sandbox.solace / f"{missing}.musicxml").exists()
        assert (sandbox.solace / f"{ready}.musicxml").read_bytes() == SCORE
        assert (sandbox.solace / f"{unscanned}.musicxml").read_bytes() == SCORE

        lines = result.stdout.splitlines()
        for message, slug in (
            ("no overlay", missing),
            ("no scan on file, not checked for review", unscanned),
        ):
            assert any(
                message in heading and following.strip() == f"{slug}.musicxml"
                for heading, following in zip(lines, lines[1:])
            ), result.stdout

        assert not (sandbox.fake / "counter").exists()
