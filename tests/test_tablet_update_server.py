import http.client
import importlib.util
import os
import subprocess
import threading
import types
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "tablet_beacon.py"
TOKEN = "s3cr3t-tablet-token-XYZ"
CUR = "20261221T070000Z"
OLD = "20261220T070000Z"
BIG = os.urandom(200_000)


def load_module():
    spec = importlib.util.spec_from_file_location("tablet_beacon_under_test", MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def manifest_text(extra=()):
    lines = [
        "stamp\t" + CUR,
        "file\tabc\t5\tapp.txt",
        "file\tabc\t%d\tcrops/big.bin" % len(BIG),
        "launcher\t7\tabc\t3\tlauncher.apk",
        "file\tabc\t1\t../secret",
        "file\tabc\t1\t%2e%2e/secret",
        "file\tabc\t1\tcrops/../../secret",
    ]
    lines.extend(extra)
    return "\n".join(lines) + "\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    mod = load_module()
    root = tmp_path / "release"
    cur = root / CUR
    (cur / "crops").mkdir(parents=True)
    (cur / "manifest.txt").write_bytes(manifest_text().encode())
    (cur / "app.txt").write_bytes(b"hello")
    (cur / "crops" / "big.bin").write_bytes(BIG)
    (cur / "launcher.apk").write_bytes(b"apk")
    (cur / "unlisted.bin").write_bytes(b"nope")
    (root / "secret").write_bytes(b"S")
    (root / "current.txt").write_text(CUR + "\n", encoding="utf-8")

    old = root / OLD
    old.mkdir()
    (old / "manifest.txt").write_bytes(("stamp\t" + OLD + "\n").encode())

    token_file = tmp_path / "token"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    log_path = tmp_path / "beacon.log"

    monkeypatch.setattr(mod, "LOG_PATH", log_path)
    monkeypatch.setattr(mod.Handler, "RELEASE_ROOT", root)
    monkeypatch.setattr(mod.Handler, "TOKEN_FILE", token_file)
    monkeypatch.setattr(mod.Handler, "ALLOW_TAILSCALE", False)

    server = ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
    server.daemon_threads = True
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    ns = types.SimpleNamespace(
        mod=mod, port=server.server_address[1], root=root,
        token_file=token_file, log_path=log_path, cur=cur,
    )
    try:
        yield ns
    finally:
        server.shutdown()
        server.server_close()
        t.join(5)


def request(env, path, token=TOKEN, method="GET", body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=10)
    h = dict(headers or {})
    if token is not None:
        h["Authorization"] = "Bearer " + token
    conn.request(method, path, body=body, headers=h)
    resp = conn.getresponse()
    data = resp.read()
    hdrs = dict(resp.getheaders())
    conn.close()
    return resp.status, hdrs, data


def test_manifest_served(env):
    status, hdrs, data = request(env, "/tablet/manifest")
    assert status == 200
    assert hdrs["Content-Type"] == "text/plain; charset=utf-8"
    assert data == (env.cur / "manifest.txt").read_bytes()


def test_wrong_or_missing_token(env):
    assert request(env, "/tablet/manifest", token="wrong")[0] == 401
    assert request(env, "/tablet/manifest", token=None)[0] == 401
    assert request(env, "/tablet/file/app.txt", token="wrong")[0] == 401
    status, _, _ = request(env, "/tablet/manifest", token=None,
                           headers={"Authorization": TOKEN})
    assert status == 401


def test_token_file_missing_or_empty(env):
    env.token_file.write_text("  \n", encoding="utf-8")
    assert request(env, "/tablet/manifest")[0] == 503
    env.token_file.unlink()
    assert request(env, "/tablet/manifest")[0] == 503
    assert request(env, "/tablet/manifest", token="")[0] == 503


def test_current_txt_missing(env):
    (env.root / "current.txt").unlink()
    assert request(env, "/tablet/manifest")[0] == 503


def test_listed_file_exact_bytes(env):
    status, hdrs, data = request(env, "/tablet/file/app.txt")
    assert status == 200
    assert hdrs["Content-Type"] == "application/octet-stream"
    assert hdrs["Content-Length"] == "5"
    assert data == b"hello"

    status, hdrs, data = request(env, "/tablet/file/crops/big.bin")
    assert status == 200
    assert int(hdrs["Content-Length"]) == len(BIG)
    assert data == BIG

    status, _, data = request(env, "/tablet/file/launcher.apk")
    assert status == 200 and data == b"apk"


def test_unlisted_file_404(env):
    assert request(env, "/tablet/file/unlisted.bin")[0] == 404
    assert request(env, "/tablet/file/missing.bin")[0] == 404
    assert request(env, "/tablet/file/")[0] == 404


@pytest.mark.parametrize("name", [
    "../secret",
    "%2e%2e/secret",
    "crops/../../secret",
    "crops/%2e%2e/%2e%2e/secret",
])
def test_traversal_404(env, name):
    # These names are even listed in the manifest; the path guard must refuse.
    status, _, data = request(env, "/tablet/file/" + name)
    assert status == 404
    assert b"S" != data


def test_current_repointed_to_older_release(env):
    (env.root / "current.txt").write_text(OLD + "\n", encoding="utf-8")
    status, _, data = request(env, "/tablet/manifest")
    assert status == 200
    assert data == ("stamp\t" + OLD + "\n").encode()
    assert request(env, "/tablet/file/app.txt")[0] == 404


def test_allowed_tailscale_and_public():
    mod = load_module()

    def stub(ip, ts):
        return types.SimpleNamespace(client_address=(ip, 1234), ALLOW_TAILSCALE=ts)

    assert mod.Handler._allowed(stub("100.100.1.1", False)) is False
    assert mod.Handler._allowed(stub("100.100.1.1", True)) is True
    assert mod.Handler._allowed(stub("8.8.8.8", False)) is False
    assert mod.Handler._allowed(stub("8.8.8.8", True)) is False
    assert mod.Handler._allowed(stub("127.0.0.1", False)) is True
    assert mod.Handler._allowed(stub("10.9.8.7", False)) is True
    assert mod.Handler._allowed(stub("100.128.0.1", True)) is False
    assert mod.Handler._allowed(stub("not-an-ip", True)) is False


def test_token_never_leaks(env, capsys):
    results = [
        request(env, "/tablet/manifest"),
        request(env, "/tablet/manifest", token="wrong"),
        request(env, "/tablet/manifest", token=None),
        request(env, "/tablet/file/app.txt"),
        request(env, "/tablet/file/../secret"),
        request(env, "/tablet/file/unlisted.bin"),
        request(env, "/beacon", method="POST", body=b'{"events":[{"kind":"x"}]}',
                headers={"Content-Type": "text/plain"}),
        request(env, "/beacon/last?n=5", token=None),
    ]
    env.token_file.unlink()
    results.append(request(env, "/tablet/manifest"))

    for status, hdrs, data in results:
        assert TOKEN.encode() not in data
        assert all(TOKEN not in str(v) for v in hdrs.values())

    out = capsys.readouterr()
    assert TOKEN not in out.out
    assert TOKEN not in out.err
    assert "tablet" in out.out  # summary lines were produced
    assert "Authorization" not in out.out
    assert env.log_path.exists()
    assert TOKEN not in env.log_path.read_text(encoding="utf-8")


def test_real_token_not_in_repo():
    """The live token (if this machine has one) appears in no tracked file. Read in-process, never on argv."""
    mod = load_module()
    try:
        token = Path(mod.DEFAULT_TOKEN_FILE).read_text(encoding="utf-8").strip().encode()
    except OSError:
        pytest.skip("no tablet token on this machine")
    if not token:
        pytest.skip("token file is empty")
    repo = MODULE_PATH.parents[1]
    names = subprocess.run(["git", "ls-files", "-z"], cwd=repo, capture_output=True, check=True).stdout
    leaks = []
    for rel in filter(None, names.decode("utf-8").split("\0")):
        try:
            if token in (repo / rel).read_bytes():
                leaks.append(rel)
        except OSError:
            pass
    assert not leaks, f"tablet token found in tracked files: {leaks}"
