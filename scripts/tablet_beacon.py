"""Status beacon and read-only update channel for the MidiTutor tablet copy (#7132).

The tablet page sends small JSON status posts (fetch mode no-cors,
Content-Type text/plain) to POST /beacon. Each request is appended as one
JSON line to the log file and summarised on stdout. GET /beacon/last?n=20
returns the last n log lines as a JSON array.

Update channel (read-only, bearer-token protected):
    GET /tablet/manifest        -> <release_root>/current/manifest.txt
    GET /tablet/file/<name>     -> a file listed in that manifest

His fingers and ties from the tablet (#8543, tablet_edits.py), off unless its key file exists:
    POST /tablet/sync           -> his taps in, the scores that changed out; signed both ways
    Only from the home network: never over Tailscale, whatever --allow-tailscale says, nor through a proxy.

<release_root>/current.txt holds the name of the active release directory;
it is re-read on every request so a rollback only needs to re-point it.
The token is read from --token-file on every request; a missing or empty
token file disables /tablet/* (503). The token is never logged or echoed.

Run:
    python3 scripts/tablet_beacon.py [--port 8000] [--bind 0.0.0.0] [--log PATH]
        [--release-root DIR] [--token-file PATH] [--allow-tailscale]
        [--tablet-box DIR] [--edits-key-file PATH]

Log: data/tablet_beacon.log under the repo root (parent of scripts/) by default.
Only loopback and private (LAN) addresses are accepted; others get 403.
Tailscale CGNAT (100.64.0.0/10) is accepted only with --allow-tailscale.
The tablet build reads this beacon's URL from ~/.config/miditutor/beacon (scripts/build_web.ts).
"""
import argparse
import hmac
import ipaddress
import json
import os
import stat
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 64 * 1024
CHUNK = 64 * 1024
LOCK = threading.Lock()
LOG_PATH = ROOT / "data" / "tablet_beacon.log"
DEFAULT_RELEASE_ROOT = ROOT / "data" / "tablet_release"
DEFAULT_TOKEN_FILE = Path.home() / ".config" / "miditutor" / "tablet-token"
DEFAULT_TABLET_BOX = ROOT / "data" / "tablet_box"
DEFAULT_EDITS_KEY_FILE = Path.home() / ".config" / "miditutor" / "tablet-edits-key"
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


class Handler(BaseHTTPRequestHandler):
    RELEASE_ROOT = DEFAULT_RELEASE_ROOT
    TOKEN_FILE = DEFAULT_TOKEN_FILE
    ALLOW_TAILSCALE = False
    TABLET_BOX = DEFAULT_TABLET_BOX
    EDITS_KEY_FILE = DEFAULT_EDITS_KEY_FILE

    def log_message(self, fmt, *args):
        pass

    def _allowed(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return False
        if ip.is_loopback or ip.is_private:
            return True
        # 100.64.0.0/10 is not is_private in Python 3.11, so Tailscale needs its own opt-in.
        return self.ALLOW_TAILSCALE and ip in TAILSCALE_NET

    def _reply(self, code, body=None, ctype="application/json"):
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        if body is not None:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body) if body else 0))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        if not self._allowed():
            return self._reply(403)
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if not self._allowed():
            return self._reply(403)
        path = urlparse(self.path).path
        if path == "/tablet/sync":
            return self._tablet_sync()
        if path != "/beacon":
            return self._reply(404)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._reply(400)
        if length < 0:
            return self._reply(400)
        if length > MAX_BODY:
            return self._reply(413)
        raw = self.rfile.read(length)
        text = raw.decode("utf-8", errors="replace")
        try:
            body = json.loads(text)
        except ValueError:
            body = {"bad": text[:200]}
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        ip = self.client_address[0]
        line = json.dumps({"at": now, "ip": ip, "body": body})
        with LOCK:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()
        summary = f"{now} {ip}"
        events = body.get("events") if isinstance(body, dict) else None
        if isinstance(events, list):
            kinds = [str(e.get("kind")) if isinstance(e, dict) else "?" for e in events]
            summary += f" events={len(events)} kinds={','.join(kinds)}"
        print(summary, flush=True)
        self._reply(204)

    def do_GET(self):
        if not self._allowed():
            return self._reply(403)
        url = urlparse(self.path)
        if url.path.startswith("/tablet/"):
            return self._tablet(url.path)
        if url.path != "/beacon/last":
            return self._reply(404)
        try:
            n = int(parse_qs(url.query).get("n", ["20"])[0])
        except ValueError:
            return self._reply(400)
        n = max(0, min(n, 1000))
        with LOCK:
            try:
                lines = LOG_PATH.read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                lines = []
        out = []
        for ln in (lines[-n:] if n else []):
            try:
                out.append(json.loads(ln))
            except ValueError:
                out.append({"bad": ln[:200]})
        self._reply(200, json.dumps(out).encode())

    # ---- his fingers and ties from the tablet (#8543) ---------------------

    def _tablet_sync(self):
        try:
            import tablet_edits  # only here: whatever is wrong with the list's code, the updates and the log go on
        except Exception as err:
            print(f"tablet sync is off: {err!r}", flush=True)
            return self._tablet_fail("sync", 503)
        key = tablet_edits.read_key(Path(self.EDITS_KEY_FILE))
        if key is None or not Path(self.TABLET_BOX).is_dir():
            return self._tablet_fail("sync", 503)
        if ipaddress.ip_address(self.client_address[0]) in TAILSCALE_NET or self.headers.get("X-Forwarded-For"):
            return self._tablet_fail("sync", 403)
        length = self.headers.get("Content-Length") or ""
        if not (length.isascii() and length.isdigit()):
            return self._tablet_fail("sync", 400)
        if int(length) > tablet_edits.MOST_BYTES:
            return self._tablet_fail("sync", 413)
        body = self.rfile.read(int(length))
        try:
            with LOCK:
                out = tablet_edits.answer(body, Path(self.TABLET_BOX), key)
        except (OSError, ValueError) as err:  # nothing was said to be kept, so the tablet sends it again
            print(f"tablet sync failed: {err}", flush=True)
            return self._tablet_fail("sync", 500)
        if out is None:
            return self._tablet_fail("sync", 401)
        self._reply(200, out, "text/plain; charset=utf-8")
        self._tablet_log("sync", 200, len(out))

    # ---- tablet update channel -------------------------------------------

    def _tablet_log(self, kind, status, nbytes):
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        print(f"{now} tablet {self.client_address[0]} {kind} {status} {nbytes}", flush=True)

    def _tablet_fail(self, kind, status):
        self.send_response(status)
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.send_header("Content-Length", "0")
        self.end_headers()
        self._tablet_log(kind, status, 0)

    def _read_token(self):
        try:
            token = Path(self.TOKEN_FILE).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        return token or None

    def _authorized(self, token):
        header = self.headers.get("Authorization") or ""
        if not header.startswith("Bearer "):
            return False
        supplied = header[len("Bearer "):].strip()
        return hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8"))

    def _current_dir(self):
        """Resolved <release_root>/<current.txt> directory, or None."""
        try:
            root = Path(self.RELEASE_ROOT).resolve()
            name = (root / "current.txt").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        if not name or "\x00" in name:
            return None
        try:
            cur = (root / name).resolve()
        except (OSError, ValueError):
            return None
        if cur == root or not cur.is_relative_to(root) or not cur.is_dir():
            return None
        return cur

    @staticmethod
    def _manifest_names(data):
        names = set()
        for line in data.decode("utf-8", errors="replace").split("\n"):
            parts = line.rstrip("\r").split("\t")
            if parts[0] == "file" and len(parts) == 4:
                names.add(parts[3])
            elif parts[0] == "launcher" and len(parts) == 5:
                names.add(parts[4])
        return names

    def _tablet(self, path):
        if path == "/tablet/manifest":
            kind = "manifest"
        elif path.startswith("/tablet/file/"):
            kind = "file"
        else:
            kind = "other"

        token = self._read_token()
        if token is None:
            return self._tablet_fail(kind, 503)
        if not self._authorized(token):
            return self._tablet_fail(kind, 401)
        if kind == "other":
            return self._tablet_fail(kind, 404)

        cur = self._current_dir()
        if cur is None:
            return self._tablet_fail(kind, 503)
        try:
            manifest = (cur / "manifest.txt").read_bytes()
        except OSError:
            return self._tablet_fail(kind, 503)

        if kind == "manifest":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(manifest)))
            self.end_headers()
            self.wfile.write(manifest)
            return self._tablet_log(kind, 200, len(manifest))

        name = unquote(path[len("/tablet/file/"):])
        if not name or "\x00" in name or name not in self._manifest_names(manifest):
            return self._tablet_fail(kind, 404)
        try:
            target = (cur / name).resolve()
        except (OSError, ValueError):
            return self._tablet_fail(kind, 404)
        if not target.is_relative_to(cur):
            return self._tablet_fail(kind, 404)
        try:
            f = target.open("rb")
        except OSError:
            return self._tablet_fail(kind, 404)
        sent = 0
        status = 200
        with f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return self._tablet_fail(kind, 404)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(st.st_size))
                self.end_headers()
                remaining = st.st_size
                while remaining > 0:
                    chunk = f.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    sent += len(chunk)
                    remaining -= len(chunk)
            except OSError:  # client went away (Windows raises ConnectionAbortedError)
                status = 499
        self._tablet_log(kind, status, sent)


def main():
    global LOG_PATH
    ap = argparse.ArgumentParser(description="MidiTutor tablet status beacon")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--log", default=str(LOG_PATH))
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--release-root", default=str(DEFAULT_RELEASE_ROOT))
    ap.add_argument("--token-file", default=str(DEFAULT_TOKEN_FILE))
    ap.add_argument("--allow-tailscale", action="store_true",
                    help="also accept clients in 100.64.0.0/10")
    ap.add_argument("--tablet-box", default=str(DEFAULT_TABLET_BOX))
    ap.add_argument("--edits-key-file", default=str(DEFAULT_EDITS_KEY_FILE))
    args = ap.parse_args()
    LOG_PATH = Path(args.log)
    Handler.RELEASE_ROOT = Path(args.release_root)
    Handler.TOKEN_FILE = Path(args.token_file).expanduser()
    Handler.ALLOW_TAILSCALE = bool(args.allow_tailscale)
    Handler.TABLET_BOX = Path(args.tablet_box)
    Handler.EDITS_KEY_FILE = Path(args.edits_key_file).expanduser()
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"tablet beacon on {args.bind}:{args.port}, log {LOG_PATH}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
