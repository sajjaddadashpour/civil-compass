"""Run Civil Compass: python3 server.py  (Python 3.9+, stdlib only)

Environment:
  PORT           default 8080
  DATA_DIR       where compass.db lives (use a Railway volume), default ./data
  FOUNDER        handle of the first moderator, seeded with the starter questions (default: sajjad)
  FOUNDER_NAME   public name shown for that account (default: Civil Compass)
  SECURE_COOKIES set to 1 behind HTTPS (Railway)
  TRUST_PROXY    set to 1 behind Railway so rate limits use X-Real-IP (set by Railway's edge)
  ANTHROPIC_API_KEY       turns Mirror on (see compass/mirror.py); unset, Mirror never calls anything
  MIRROR_MONTHLY_CAP_USD  Mirror's own monthly spending limit, default 10
  MIRROR_MODEL            default claude-sonnet-5-5
"""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from compass import mirror
from compass.app import App

DATA = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
APP = App(os.path.join(DATA, "compass.db"), founder=os.environ.get("FOUNDER", "sajjad"),
          secure_cookies=os.environ.get("SECURE_COOKIES") == "1",
          founder_name=os.environ.get("FOUNDER_NAME", "Civil Compass"))
TRUST_PROXY = os.environ.get("TRUST_PROXY") == "1"
MAX_BODY = 64 * 1024


class Handler(BaseHTTPRequestHandler):
    server_version = "CivilCompass/1"

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            self.send_error(413, "Too large")
            return
        body = self.rfile.read(n) if n else b""
        ip = self.client_address[0]
        if TRUST_PROXY and self.headers.get("X-Real-IP"):
            # Railway's edge overwrites X-Real-IP on every request, so clients cannot forge it.
            ip = self.headers["X-Real-IP"].strip()[:64]
        status, headers, data = APP.handle(self.command, self.path, dict(self.headers), body, ip)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = _go

    def do_HEAD(self):
        self.command = "GET"
        self._go()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"Civil Compass on http://0.0.0.0:{port}  (data: {DATA})")
    if mirror.start_worker(APP.db_path, APP.mirror):
        print(f"Mirror on: {APP.mirror.model}, at most ${APP.mirror.cap_usd:g} a month")
    else:
        print("Mirror off (it needs ANTHROPIC_API_KEY, a priced MIRROR_MODEL and a cap above 0)")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
