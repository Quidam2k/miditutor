import hashlib
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import publish_tablet as pt  # noqa: E402


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_stamp(web: Path, stamp: str) -> None:
    (web / "stamp.js").write_text(
        f'window.__TUTOR_STAMP__ = "{stamp}";\n', encoding="utf-8"
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "release"
    monkeypatch.setenv("MIDITUTOR_RELEASE_ROOT", str(root))
    web = tmp_path / "web"
    (web / "crops").mkdir(parents=True)
    (web / "index.html").write_text("<html>hi</html>", encoding="utf-8")
    (web / "pieces.js").write_text("var pieces = [];", encoding="utf-8")
    (web / "crops" / "a.js").write_text("var a = 1;", encoding="utf-8")
    write_stamp(web, "2026-12-01T00:00:01.000Z")
    apk = tmp_path / "piano-tutor.apk"
    apk.write_bytes(b"fake-apk-bytes")

    clock = {"t": datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)}

    def fake_now():
        t = clock["t"]
        clock["t"] = t + timedelta(seconds=1)
        return t

    monkeypatch.setattr(pt, "now", fake_now)
    monkeypatch.setattr(pt, "WEB_DEFAULT", web)  # the gate only accepts the default web dir
    return SimpleNamespace(root=root, web=web, apk=apk)


def publish(env, extra=()):
    return pt.main(
        [
            "publish",
            "--web", str(env.web),
            "--apk", str(env.apk),
            "--version-code", "7",
            "--skip-e2e-for-tests",
            *extra,
        ]
    )


def current(env) -> str:
    return (env.root / "current.txt").read_text(encoding="utf-8").strip()


def test_publish_manifest(env):
    assert publish(env) == 0
    name = current(env)
    assert name == "20240101T120000Z"
    rel = env.root / name
    lines = (rel / "manifest.txt").read_text(encoding="utf-8").split("\n")
    assert lines[-1] == ""
    lines = lines[:-1]
    assert lines[0] == "stamp\t2026-12-01T00:00:01.000Z"
    expected = []
    for n in ["crops/a.js", "index.html", "pieces.js", "stamp.js"]:
        p = env.web / n
        expected.append(f"file\t{sha(p)}\t{p.stat().st_size}\t{n}")
    assert lines[1:5] == expected
    assert lines[5] == f"launcher\t7\t{sha(env.apk)}\t{env.apk.stat().st_size}\tpiano-tutor.apk"
    assert len(lines) == 6
    assert (rel / "crops" / "a.js").is_file()
    assert (rel / "piano-tutor.apk").is_file()
    assert (env.root / "history.txt").read_text(encoding="utf-8") == name + "\n"


def test_prune_keeps_three(env):
    names = []
    for i in range(4):
        write_stamp(env.web, f"2026-12-0{i + 1}T00:00:00.000Z")
        assert publish(env) == 0
        names.append(current(env))
    assert not (env.root / names[0]).exists()
    for n in names[1:]:
        assert (env.root / n).is_dir()
    hist = (env.root / "history.txt").read_text(encoding="utf-8").split()
    assert hist == names[1:]
    assert current(env) == names[3]


def stamp_of(env) -> str:
    return pt.manifest_info(env.root / current(env))["stamp"]


def test_rollback_chain(env, capsys):
    names = []
    for i in range(3):
        write_stamp(env.web, f"2026-12-0{i + 1}T00:00:00.000Z")
        assert publish(env) == 0
        names.append(current(env))
    newest = stamp_of(env)
    assert pt.main(["rollback"]) == 0
    assert current(env) == names[1]
    # The re-pointed release carries an OLDER stamp; the tablet compares by equality, so it still installs.
    assert stamp_of(env) == "2026-12-02T00:00:00.000Z" < newest
    out = capsys.readouterr().out
    assert "2026-12-03T00:00:00.000Z -> 2026-12-02T00:00:00.000Z" in out
    assert pt.main(["rollback"]) == 0
    assert current(env) == names[0]
    assert stamp_of(env) == "2026-12-01T00:00:00.000Z"
    assert pt.main(["rollback"]) == 2
    assert current(env) == names[0]
    assert pt.main(["status"]) == 0


def test_refuses_without_stamp(env):
    (env.web / "stamp.js").unlink()
    assert publish(env) != 0
    assert not (env.root / "current.txt").exists()


def test_refuses_unparsable_stamp(env):
    (env.web / "stamp.js").write_text("nothing here", encoding="utf-8")
    assert publish(env) == 1
    assert not (env.root / "current.txt").exists()


def test_gate_failure_publishes_nothing(env, monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(pt.subprocess, "run", fake_run)
    rc = pt.main(
        ["publish", "--web", str(env.web), "--apk", str(env.apk), "--version-code", "7"]
    )
    assert rc == 3
    assert calls
    assert not (env.root / "current.txt").exists()
    assert not (env.root / "history.txt").exists()
    assert not env.root.exists() or not any(env.root.iterdir())


def test_gate_detects_changed_files(env, monkeypatch):
    def fake_run(cmd, **kw):
        (env.web / "pieces.js").write_text("var pieces = [1];", encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(pt.subprocess, "run", fake_run)
    rc = pt.main(
        ["publish", "--web", str(env.web), "--apk", str(env.apk), "--version-code", "7"]
    )
    assert rc == 3
    assert not (env.root / "current.txt").exists()


def test_gate_refuses_other_web_dir(env, monkeypatch, tmp_path):
    monkeypatch.setattr(pt, "WEB_DEFAULT", tmp_path / "out" / "web")
    monkeypatch.setattr(pt.subprocess, "run", lambda *a, **k: pytest.fail("gate ran on the wrong dir"))
    rc = pt.main(["publish", "--web", str(env.web), "--apk", str(env.apk), "--version-code", "7"])
    assert rc == 3
    assert not (env.root / "current.txt").exists()


def test_gate_passes_then_publishes(env, monkeypatch):
    calls = []
    monkeypatch.setattr(pt.subprocess, "run", lambda cmd, **k: calls.append(cmd) or SimpleNamespace(returncode=0))
    assert pt.main(["publish", "--web", str(env.web), "--apk", str(env.apk), "--version-code", "7"]) == 0
    assert [c[1] for c in calls] == ["scripts/e2e_tablet_stamp.py", "scripts/e2e_tablet_review.py"]
    assert current(env)


def test_publish_after_rollback_sweeps_orphans(env):
    for i in range(3):
        write_stamp(env.web, f"2026-12-0{i + 1}T00:00:00.000Z")
        assert publish(env) == 0
    assert pt.main(["rollback"]) == 0  # the newest leaves history but stays on disk
    for i in range(2):
        write_stamp(env.web, f"2026-12-1{i}T00:00:00.000Z")
        assert publish(env) == 0
    dirs = sorted(p.name for p in env.root.iterdir() if p.is_dir())
    hist = (env.root / "history.txt").read_text(encoding="utf-8").split()
    assert dirs == hist and len(hist) == 3 and hist[-1] == current(env)


def test_refuses_names_the_tablet_rejects(env):
    (env.web / "crops" / "a b.js").write_text("x", encoding="utf-8")
    assert publish(env) == 1
    assert not (env.root / "current.txt").exists()


def test_stale_launcher_refused_unless_no_launcher(env, monkeypatch, tmp_path):
    import os
    src = tmp_path / "repo" / "tablet_launcher"
    src.mkdir(parents=True)
    (src / "AndroidManifest.xml").write_text('<manifest android:versionCode="12">', encoding="utf-8")
    os.utime(env.apk, (1, 1))  # the APK predates its sources
    monkeypatch.setattr(pt, "REPO", tmp_path / "repo")
    args = ["publish", "--web", str(env.web), "--apk", str(env.apk), "--skip-e2e-for-tests"]
    assert pt.main(args) == 1
    assert pt.main(args + ["--no-launcher"]) == 0
    assert "launcher\t" not in (env.root / current(env) / "manifest.txt").read_text(encoding="utf-8")
    os.utime(env.apk)  # rebuilt: versionCode comes from AndroidManifest.xml
    assert pt.main(args) == 0
    assert "launcher\t12\t" in (env.root / current(env) / "manifest.txt").read_text(encoding="utf-8")
