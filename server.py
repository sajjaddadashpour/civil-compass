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
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from compass import mirror
from compass.accesslog import AccessLog, escape
from compass.app import App

DATA = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
APP = App(os.path.join(DATA, "compass.db"), founder=os.environ.get("FOUNDER", "sajjad"),
          secure_cookies=os.environ.get("SECURE_COOKIES") == "1",
          founder_name=os.environ.get("FOUNDER_NAME", "Civil Compass"))
TRUST_PROXY = os.environ.get("TRUST_PROXY") == "1"
MAX_BODY = 64 * 1024
LOG = AccessLog()


class Handler(BaseHTTPRequestHandler):
    server_version = "CivilCompass/1"

    def _body_length(self):
        """Content-Length as an int, or None if it is missing; raises ValueError if it is not one
        plain non-negative number (letters, a sign, spaces inside, or two different values)."""
        values = self.headers.get_all("Content-Length") or []
        if not values:
            return None
        seen = {v.strip() for v in values}
        if len(seen) != 1:
            raise ValueError("conflicting Content-Length headers")
        v = seen.pop()
        if not v.isdigit() or not v.isascii() or len(v) > 18:
            raise ValueError("Content-Length is not a plain number")
        return int(v)

    def _go(self):
        # HEAD is answered exactly like GET, but without the body (RFC 9110, 9.3.2).
        head = self.command == "HEAD"
        try:
            n = self._body_length() or 0
        except ValueError:
            self.close_connection = True
            self.send_error(400, "Bad Content-Length")
            return
        if n > MAX_BODY:
            self.close_connection = True
            self.send_error(413, "Too large")
            return
        body = self.rfile.read(n) if n else b""
        ip = self.client_address[0]
        if TRUST_PROXY and self.headers.get("X-Real-IP"):
            # Railway's edge overwrites X-Real-IP on every request, so clients cannot forge it.
            ip = self.headers["X-Real-IP"].strip()[:64]
        status, headers, data = APP.handle("GET" if head else self.command, self.path, dict(self.headers), body, ip)
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not head:
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _go

    # Access lines: stdout (info) for normal requests, stderr only for 5xx, bot probes summed up.
    # See compass/accesslog.py. Uncaught exceptions still print their traceback to stderr.
    def log_request(self, code="-", size="-"):
        LOG.request(getattr(self, "command", None), getattr(self, "path", ""), getattr(code, "value", code))

    def log_error(self, format, *args):
        if format.startswith("code "):
            return  # send_error's own note; the access line for the same request follows
        self.log_message(format, *args)

    def log_message(self, format, *args):
        # Other http.server notes (e.g. "Request timed out") go to stdout, escaped like access lines.
        try:
            sys.stdout.write("civil-compass: " + escape(format % args, keep_space=True) + "\n")
            sys.stdout.flush()
        except Exception:
            pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"Civil Compass on http://0.0.0.0:{port}  (data: {DATA})", flush=True)
    LOG.start()
    if mirror.start_worker(APP.db_path, APP.mirror):
        print(f"Mirror on: {APP.mirror.model}, at most ${APP.mirror.cap_usd:g} a month", flush=True)
    else:
        print("Mirror off (it needs ANTHROPIC_API_KEY, a priced MIRROR_MODEL and a cap above 0)", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
