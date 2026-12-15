"""Status beacon for the MidiTutor tablet copy (#7132).

The tablet page sends small JSON status posts (fetch mode no-cors,
Content-Type text/plain) to POST /beacon. Each request is appended as one
JSON line to the log file and summarised on stdout. GET /beacon/last?n=20
returns the last n log lines as a JSON array.

Run:
    python3 scripts/tablet_beacon.py [--port 8000] [--bind 0.0.0.0] [--log PATH]

Log: data/tablet_beacon.log under the repo root (parent of scripts/) by default.
Only loopback and private (LAN) addresses are accepted; others get 403.
The tablet build reads this beacon's URL from ~/.config/miditutor/beacon (scripts/build_web.ts).
"""
import argparse
import ipaddress
import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
MAX_BODY = 64 * 1024
LOCK = threading.Lock()
LOG_PATH = ROOT / "data" / "tablet_beacon.log"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _allowed(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return False
        return ip.is_loopback or ip.is_private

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
        if urlparse(self.path).path != "/beacon":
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


def main():
    global LOG_PATH
    ap = argparse.ArgumentParser(description="MidiTutor tablet status beacon")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--log", default=str(LOG_PATH))
    ap.add_argument("--bind", default="0.0.0.0")
    args = ap.parse_args()
    LOG_PATH = Path(args.log)
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"tablet beacon on {args.bind}:{args.port}, log {LOG_PATH}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
