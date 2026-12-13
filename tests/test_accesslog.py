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
from compass.accesslog import MAX_KEYS, OTHER, AccessLog, clean_method, clean_path, is_probe  # noqa: E402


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

    def test_method_control_bytes_escaped(self):
        self.assertEqual(clean_method("G\x1b]0;evil\x07ET"), "G\\x1b]0;evil\\x07ET")
        self.assertEqual(clean_method("GET\x7f"), "GET\\x7f")
        self.assertEqual(clean_method("\x9b2J"), "\\x9b2J")
        self.assertEqual(len(clean_method("A" * 1000)), 40)
        log, out, err, _ = make_log()
        log.request("G\x1b]0;evil\x07ET", "/sky", 501)
        self.assertEqual(out.getvalue(), "G\\x1b]0;evil\\x07ET /sky 501\n")
        self.assertEqual(err.getvalue(), "")
        log.request("\x9b2J", "/sky", 200)
        self.assertEqual(out.getvalue().splitlines()[-1], "\\x9b2J /sky 200")

    def test_distinct_probe_paths_are_capped(self):
        log, out, err, _ = make_log()
        n = MAX_KEYS * 20
        for i in range(n):
            log.request("GET", f"/random{i}.php", 404)
        self.assertEqual(len(log.probes), MAX_KEYS + 1)
        self.assertEqual(log.probes[OTHER], n - MAX_KEYS)
        self.assertEqual(sum(log.probes.values()), n)
        log.request("GET", "/random0.php", 404)  # a path already kept still counts under its own name
        self.assertEqual(log.probes["/random0.php"], 2)
        log.flush(force=True)
        self.assertIn(f"{n + 1} scanner requests", out.getvalue())
        self.assertIn(f"{OTHER} x{n - MAX_KEYS}", out.getvalue())
        self.assertEqual(len(log.probes), 0)

    def test_summary_names_only_top_three(self):
        log, out, err, _ = make_log()
        for i, p in enumerate(["/a.php", "/b.php", "/c.php", "/d.php", "/e.php"]):
            for _ in range(10 - i):
                log.request("GET", p, 404)
        log.flush(force=True)
        line = out.getvalue()
        self.assertIn("(most asked: /a.php x10, /b.php x9, /c.php x8)", line)
        self.assertNotIn("/d.php", line)
        self.assertIn("all answered 404", line)

    def test_summary_wording_with_malformed(self):
        log, out, err, _ = make_log()
        log.request("GET", "/.env", 404)
        log.request(None, "", 400)
        log.request(None, "", 400)
        log.flush(force=True)
        line = out.getvalue()
        self.assertIn("3 scanner requests", line)
        self.assertIn("1 for files this site never serves (answered 404) and 2 too malformed", line)
        self.assertNotIn("all answered 404", line)

    def test_people_named_pages_are_never_probes(self):
        for p in ["/star/telescope", "/star/debug", "/star/vendor", "/@solr", "/q/1.php", "/star/x.env"]:
            self.assertFalse(is_probe(p), p)

    def test_malformed_key_survives_the_cap(self):
        log, out, err, _ = make_log()
        for i in range(MAX_KEYS + 5):
            log.request("GET", f"/x{i}.php", 404)
        log.request(None, "", 400)
        log.flush(force=True)
        line = out.getvalue()
        self.assertIn("1 too malformed", line)
        self.assertNotIn("all answered 404", line)

    def test_501_is_info_but_other_5xx_are_errors(self):
        log, out, err, _ = make_log()
        log.request("CONNECT", "example.com:443", 501)
        log.request("GET", "/sky", 500)
        log.request("GET", "/sky", 503)
        self.assertEqual(out.getvalue(), "CONNECT example.com:443 501\n")
        self.assertEqual(err.getvalue(), "GET /sky 500\nGET /sky 503\n")

    def test_malformed_includes_414_and_505(self):
        log, out, err, _ = make_log()
        log.request("", "", 414)    # http.server sets the method to '' for a too-long line
        log.request(None, "", 505)  # bad HTTP version: before the method is known, not a server error
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        self.assertEqual(log.probes["(malformed request)"], 2)

    def test_no_method_but_success_still_prints(self):
        log, out, err, _ = make_log()
        log.request(None, "/x", 200)
        self.assertEqual(out.getvalue(), "- /x 200\n")

    def test_broken_stream_never_raises(self):
        class Broken:
            def write(self, s):
                raise OSError("pipe closed")

            def flush(self):
                raise OSError("pipe closed")
        log = AccessLog(out=Broken(), err=Broken())
        log.request("GET", "/", 200)
        log.request("GET", "/", 500)

    def test_background_thread_flushes_and_is_daemon(self):
        clock = Clock()
        out = io.StringIO()
        log = AccessLog(out=out, err=io.StringIO(), clock=clock, wall=lambda: 0.0, every=600)
        log.request("GET", "/.env", 404)
        clock.t += 600
        ticks, done, never = [], threading.Event(), threading.Event()

        def sleep(seconds):
            ticks.append(seconds)
            if len(ticks) > 1:
                done.set()
                never.wait()  # park the daemon thread for the rest of the test run

        t = log.start(check_every=60, sleep=sleep)
        self.assertTrue(done.wait(5))
        self.assertTrue(t.daemon)
        self.assertEqual(ticks[0], 60)
        self.assertIn("1 scanner requests", out.getvalue())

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

    def raw_all(self, data):
        """Send, then read until the server closes the connection (HTTP/1.0 closes after one answer)."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(data)
        chunks = []
        while True:
            c = s.recv(65536)
            if not c:
                break
            chunks.append(c)
        s.close()
        return b"".join(chunks)

    def test_head_has_headers_but_no_body(self):
        get = self.raw_all(b"GET /sky HTTP/1.1\r\nHost: x\r\n\r\n")
        head = self.raw_all(b"HEAD /sky HTTP/1.1\r\nHost: x\r\n\r\n")
        gh, gb = get.split(b"\r\n\r\n", 1)
        hh, hb = head.split(b"\r\n\r\n", 1)
        self.assertTrue(head.startswith(b"HTTP/1.0 200"))
        self.assertGreater(len(gb), 1000)
        self.assertEqual(hb, b"")  # no body for HEAD
        length = [l for l in hh.split(b"\r\n") if l.lower().startswith(b"content-length:")]
        self.assertEqual(length, [b"Content-Length: %d" % len(gb)])  # same length GET would send
        # Errors and plain-text twins too
        self.assertEqual(self.raw_all(b"HEAD /q/424242 HTTP/1.1\r\nHost: x\r\n\r\n").split(b"\r\n\r\n", 1)[1], b"")
        self.assertEqual(self.raw_all(b"HEAD /llms.txt HTTP/1.1\r\nHost: x\r\n\r\n").split(b"\r\n\r\n", 1)[1], b"")

    def test_head_is_routed_as_get(self):
        seen = []
        real = self.server_mod.APP.handle
        def spy(method, *a, **k):
            seen.append(method)
            return real(method, *a, **k)
        self.server_mod.APP.handle = spy
        self.raw_all(b"HEAD /sky HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertEqual(seen, ["GET"])

    def test_bad_content_length_is_400_not_a_crash(self):
        for cl in [b"abc", b"-5", b"+5", b"5 5", b"0x10", b"\xb2", b"99999999999999999999999"]:
            resp = self.raw_all(b"POST /login HTTP/1.1\r\nHost: x\r\nContent-Length: " + cl + b"\r\n\r\nhandle=a")
            self.assertTrue(resp.startswith(b"HTTP/1.0 400"), (cl, resp[:60]))
        resp = self.raw_all(b"POST /login HTTP/1.1\r\nHost: x\r\nContent-Length: 3\r\nContent-Length: 4\r\n\r\nabcd")
        self.assertTrue(resp.startswith(b"HTTP/1.0 400"), resp[:60])
        self.httpd.shutdown()
        self.assertNotIn("Traceback", self.err.getvalue())
        self.assertEqual(self.err.getvalue(), "")

    def test_good_content_length_still_works(self):
        # Same value twice is fine; spaces around it are fine; a missing header means no body.
        for hdrs in [b"Content-Length: 0\r\n", b"Content-Length:  0 \r\n",
                     b"Content-Length: 0\r\nContent-Length: 0\r\n", b""]:
            resp = self.raw_all(b"POST /logout HTTP/1.1\r\nHost: x\r\n" + hdrs + b"\r\n")
            self.assertFalse(resp.startswith(b"HTTP/1.0 400"), (hdrs, resp[:60]))
        resp = self.raw_all(b"POST /login HTTP/1.1\r\nHost: x\r\nContent-Type: application/x-www-form-urlencoded"
                            b"\r\nContent-Length: 21\r\n\r\nhandle=a&password=bbb")
        self.assertFalse(resp.startswith(b"HTTP/1.0 400"), resp[:60])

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
        self.assertIn("HEAD /sky 200\n", out)
        self.assertNotIn(".env", out)
        self.assertNotIn("wp-login", out)
        self.assertNotIn("127.0.0.1", out)
        self.assertNotIn("code 400", out)
        self.assertEqual(err, "")
        self.server_mod.LOG.flush(force=True)
        self.assertIn("3 scanner requests", self.out.getvalue())

    def test_control_bytes_in_method_never_reach_the_log_raw(self):
        self.raw(b"G\x1b]0;evil\x07ET /sky HTTP/1.1\r\n\r\n")
        self.raw(b"\xc2\x9b2J /sky HTTP/1.1\r\n\r\n")
        self.httpd.shutdown()
        err, out = self.err.getvalue(), self.out.getvalue()
        self.assertEqual(err, "")  # 501 is the client's doing: info, not an error
        self.assertIn("G\\x1b]0;evil\\x07ET /sky 501\n", out)
        self.assertIn("\\xc2\\x9b2J /sky 501\n", out)
        for bad in "\x1b\x07\x7f\x9b\xc2":
            self.assertNotIn(bad, err + self.out.getvalue())

    def test_bad_version_and_long_line_are_counted_not_printed(self):
        self.assertIn(b"400", self.raw(b"GET / HTTP/2.x\r\n\r\n"))
        self.assertIn(b"505", self.raw(b"GET / HTTP/2.0\r\n\r\n"))
        self.assertIn(b"414", self.raw(b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n"))
        self.httpd.shutdown()
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(self.out.getvalue(), "")
        self.assertEqual(self.server_mod.LOG.probes["(malformed request)"], 3)

    def test_other_server_notes_go_to_stdout_escaped(self):
        h = self.server_mod.Handler.__new__(self.server_mod.Handler)
        h.log_message("Request timed out: %s", "a\x1b[2Jb")
        h.log_error("code %d, message %s", 400, "Bad request")  # send_error's note: dropped
        self.assertEqual(self.out.getvalue(), "civil-compass: Request timed out: a\\x1b[2Jb\n")
        self.assertEqual(self.err.getvalue(), "")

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
