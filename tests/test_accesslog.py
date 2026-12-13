import http.client
import importlib
import io
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from compass.accesslog import AccessLog, clean_path, is_probe  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_log():
    out, err, clock = io.StringIO(), io.StringIO(), Clock()
    return AccessLog(out=out, err=err, clock=clock, wall=lambda: 0.0, every=600), out, err, clock


class ProbeTest(unittest.TestCase):
    def test_scanner_paths_are_probes(self):
        for p in ["/.env", "/mailer/.env", "/.git/config", "/.DS_Store", "/.aws/credentials",
                  "/phpinfo.php", "/admin/phpinfo.php", "/wp-login.php", "/wp-admin/", "/xmlrpc.php",
                  "/cgi-bin/luci", "/vendor/phpunit/x", "/_profiler/phpinfo", "/_environment",
                  "/webroot/index.php/_environment", "/backup.sql", "/site.zip", "/config.yml",
                  "/server-status", "/actuator/health", "/PHPINFO.PHP"]:
            self.assertTrue(is_probe(p), p)

    def test_real_pages_are_not_probes(self):
        for p in ["/", "/sky", "/questions", "/q/999", "/@nobody", "/star/kindness", "/compass",
                  "/notices", "/research.txt", "/llms.txt", "/arrive.txt", "/health", "/static/style.css",
                  "/.well-known/agent.json", "/.well-known/security.txt", "/api/me", "/api/nothing",
                  "/people.txt", "/debugging-kindness", "/star/environment", "/@vendor"]:
            self.assertFalse(is_probe(p), p)

    def test_clean_path(self):
        self.assertEqual(clean_path("/reset?code=secret#x"), "/reset")
        self.assertEqual(clean_path("/a\x1b[31mb"), "/a\\x1b[31mb")
        self.assertEqual(clean_path("/a b"), "/a\\x20b")
        self.assertEqual(len(clean_path("/" + "a" * 1000)), 200)
        self.assertEqual(clean_path(None), "")


class AccessLogTest(unittest.TestCase):
    def test_normal_lines_go_to_stdout_without_address_or_query(self):
        log, out, err, _ = make_log()
        log.request("GET", "/sky?x=1", 200)
        log.request("POST", "/login", 303)
        log.request("GET", "/q/999", 404)  # a real missing page still shows
        self.assertEqual(out.getvalue(), "GET /sky 200\nPOST /login 303\nGET /q/999 404\n")
        self.assertEqual(err.getvalue(), "")

    def test_5xx_goes_to_stderr(self):
        log, out, err, _ = make_log()
        log.request("GET", "/compass", 500)
        log.request("GET", "/.env", 502)  # a probe path that is not a 404 is never hidden
        self.assertEqual(err.getvalue(), "GET /compass 500\nGET /.env 502\n")
        self.assertEqual(out.getvalue(), "")

    def test_probe_hidden_only_when_404(self):
        log, out, err, _ = make_log()
        log.request("GET", "/.env", 200)
        self.assertEqual(out.getvalue(), "GET /.env 200\n")

    def test_probes_summed_once_per_window(self):
        log, out, err, clock = make_log()
        for p in ["/.env", "/.env", "/.env", "/.git/config", "/.git/config", "/phpinfo.php", "/x.php"]:
            log.request("GET", p, 404)
        self.assertEqual(out.getvalue(), "")
        clock.t += 599
        log.flush()
        self.assertEqual(out.getvalue(), "")
        clock.t += 1
        log.flush()
        line = out.getvalue()
        self.assertEqual(line.count("\n"), 1)
        self.assertIn("civil-compass: 7 scanner requests", line)
        self.assertIn("since 00:00 UTC", line)
        self.assertIn("/.env x3, /.git/config x2", line)
        self.assertEqual(err.getvalue(), "")
        log.flush(force=True)  # nothing left: nothing printed
        self.assertEqual(out.getvalue().count("\n"), 1)

    def test_summary_comes_before_next_line_after_window(self):
        log, out, err, clock = make_log()
        log.request("GET", "/.env", 404)
        clock.t += 700
        log.request("GET", "/", 200)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("civil-compass: 1 scanner requests"))
        self.assertEqual(lines[1], "GET / 200")

    def test_malformed_request_counted(self):
        log, out, err, clock = make_log()
        log.request(None, "", 400)
        log.request(None, "/old", 400)
        log.flush(force=True)
        self.assertIn("2 scanner requests", out.getvalue())
        self.assertIn("(malformed request) x2", out.getvalue())

    def test_bad_status_never_raises(self):
        log, out, err, _ = make_log()
        log.request("GET", "/", "-")
        self.assertEqual(out.getvalue(), "GET / 0\n")


class ServerTest(unittest.TestCase):
    """The real server.py handler: what lands on stdout and stderr for real HTTP requests."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["DATA_DIR"] = self.tmp
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import server
        self.server_mod = importlib.reload(server)
        self.out, self.err = io.StringIO(), io.StringIO()
        self.server_mod.LOG = AccessLog(out=self.out, err=self.err)
        self.old_out, self.old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = self.out, self.err
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.server_mod.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        sys.stdout, sys.stderr = self.old_out, self.old_err
        os.environ.pop("DATA_DIR", None)

    def get(self, path, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def raw(self, data):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(data)
        resp = s.recv(4096)
        s.close()
        return resp

    def test_requests_logged_quietly(self):
        self.assertEqual(self.get("/llms.txt"), 200)
        self.assertEqual(self.get("/.env"), 404)
        self.assertEqual(self.get("/wp-login.php"), 404)
        self.assertEqual(self.get("/q/424242"), 404)
        self.assertEqual(self.get("/sky", "HEAD"), 200)
        self.assertIn(b"400", self.raw(b"\x16\x03\x01garbage\r\n\r\n"))  # HTTP/0.9-style on some Pythons
        self.httpd.shutdown()
        out, err = self.out.getvalue(), self.err.getvalue()
        self.assertIn("GET /llms.txt 200\n", out)
        self.assertIn("GET /q/424242 404\n", out)
        self.assertIn("GET /sky 200\n", out)
        self.assertNotIn(".env", out)
        self.assertNotIn("wp-login", out)
        self.assertNotIn("127.0.0.1", out)
        self.assertNotIn("code 400", out)
        self.assertEqual(err, "")
        self.server_mod.LOG.flush(force=True)
        self.assertIn("3 scanner requests", self.out.getvalue())

    def test_413_is_not_an_error(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest("POST", "/login")
        c.putheader("Content-Length", str(10 ** 6))
        c.endheaders()
        r = c.getresponse()
        self.assertEqual(r.status, 413)
        c.close()
        self.httpd.shutdown()
        self.assertIn("POST /login 413\n", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

    def test_crash_still_shows_on_stderr(self):
        def boom(*a, **k):
            raise RuntimeError("test crash")
        self.server_mod.APP.handle = boom
        try:
            self.get("/sky")
        except Exception:
            pass  # the connection drops, as before this change
        self.httpd.shutdown()
        self.assertIn("RuntimeError: test crash", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()
