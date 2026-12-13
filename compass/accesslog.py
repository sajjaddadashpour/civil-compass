"""A quieter access log for server.py.

Python's http.server writes one line per request to stderr, and Railway marks every stderr line
as an error. Most of Civil Compass's traffic is bots probing for files that never exist here
(/.env, /.git/config, /wp-login.php, /phpinfo.php ...). Those lines buried real problems, and one
burst went past Railway's 500 lines a second, so Railway dropped lines.

What this does:
- Ordinary request lines go to stdout (Railway shows them as info): "GET /sky 200".
- 5xx lines go to stderr, so real server errors still show as errors. Uncaught exceptions are
  printed to stderr by http.server itself, with their traceback, as before.
- A 404 for a scanner path (see is_probe) is not printed. It is counted, and one summary line goes
  to stdout at most once every SUMMARY_SECONDS, naming the three most asked-for paths.
  A probe-looking path that does not answer 404 is printed like any other request.
- A request too broken to parse (4xx before a method is known) is counted the same way.
- Lines carry no client address and no query string. The address Python sees is Railway's
  internal proxy (100.64.x.x), so it told nothing, and a query string could hold something private.
"""
import re
import sys
import threading
import time
from collections import Counter

SUMMARY_SECONDS = 600

# Paths Civil Compass never serves, that bots ask for by the thousand. Kept narrow on purpose:
# a real page that is missing (a deleted question, a mistyped name) still prints its 404.
_PROBE = re.compile(
    r"""(
        /\.(?!well-known/)            # any dot-file or dot-folder (.env, .git/config, .DS_Store, .aws/...)
      | \.(php\d?|phtml|asp|aspx|jsp|cgi|pl|sql|bak|old|ini|env|yml|yaml|zip|tar|gz|tgz|rar|7z)$
      | /(wp-admin|wp-content|wp-includes|wp-json|wordpress|xmlrpc|cgi-bin|phpmyadmin|pma|
          vendor|actuator|_profiler|_environment|server-status|server-info|owa|autodiscover|
          ecp|boaform|hnap1|solr|telescope|debug)(/|$)
    )""",
    re.IGNORECASE | re.VERBOSE,
)


def is_probe(path):
    """True if this path (no query string) is one bots probe for and the site never serves."""
    return bool(_PROBE.search(path or ""))


def clean_path(raw):
    """The path to print: query string and fragment dropped, unprintable characters escaped, capped."""
    p = (raw or "").split("?", 1)[0].split("#", 1)[0]
    p = "".join(c if " " < c < "\x7f" else "\\x%02x" % (ord(c) & 0xFF) for c in p)
    return p[:200]


class AccessLog:
    def __init__(self, out=None, err=None, clock=time.monotonic, wall=time.time, every=SUMMARY_SECONDS):
        self.out, self.err, self.clock, self.wall, self.every = out, err, clock, wall, every
        self.lock = threading.Lock()
        self.probes = Counter()
        self.first = None       # monotonic time of the first probe in this window
        self.first_wall = None  # the same moment as wall time, for the summary line

    def _print(self, stream, line):
        stream.write(line + "\n")
        stream.flush()

    def request(self, method, raw_path, status):
        """Record one answered request."""
        path = clean_path(raw_path)
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = 0
        if method is None and 400 <= status < 500:
            path = "(malformed request)"  # a request line too broken to parse: always a bot
        if (status == 404 and is_probe(path)) or path == "(malformed request)":
            with self.lock:
                if not self.probes:
                    self.first, self.first_wall = self.clock(), self.wall()
                self.probes[path] += 1
            self.flush()
            return
        self.flush()
        line = f"{method or '-'} {path or '-'} {status}"
        if status >= 500:
            self._print(self.err or sys.stderr, line)
        else:
            self._print(self.out or sys.stdout, line)

    def flush(self, force=False):
        """Print the probe summary once its window has passed (or force=True), if anything was counted."""
        with self.lock:
            if not self.probes or (not force and self.clock() - self.first < self.every):
                return
            total = sum(self.probes.values())
            top = ", ".join(f"{p} x{n}" for p, n in self.probes.most_common(3))
            since = time.strftime("%H:%M", time.gmtime(self.first_wall))
            self.probes.clear()
        self._print(self.out or sys.stdout,
                    f"civil-compass: {total} scanner requests for files this site never serves since "
                    f"{since} UTC, all answered 404 (most asked: {top})")

    def start(self, check_every=60):
        """Check once a minute in the background, so a burst is summed up even if no request follows."""
        def loop():
            while True:
                time.sleep(check_every)
                try:
                    self.flush()
                except Exception:  # the log must never take the server down
                    pass
        threading.Thread(target=loop, name="accesslog", daemon=True).start()
