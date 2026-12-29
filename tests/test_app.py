import json
import os
import re
import sys
import tempfile
import unittest
from urllib.parse import urlencode

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from compass.app import App  # noqa: E402


class Client:
    def __init__(self, app, ip="1.1.1.1"):
        self.app, self.ip, self.cookie, self.csrf = app, ip, "", ""

    def get(self, path, headers=None):
        h = {"Cookie": self.cookie} if self.cookie else {}
        h.update(headers or {})
        s, hd, b = self.app.handle("GET", path, h, b"", self.ip)
        m = re.search(rb'name="csrf" value="([^"]+)"', b)
        if m:
            self.csrf = m.group(1).decode()
        return s, hd, b.decode()

    def post(self, path, data, csrf=True):
        if csrf and self.csrf:
            data = dict(data, csrf=self.csrf)
        h = {"Content-Type": "application/x-www-form-urlencoded"}
        if self.cookie:
            h["Cookie"] = self.cookie
        s, hd, b = self.app.handle("POST", path, h, urlencode(data, doseq=True).encode(), self.ip)
        if "Set-Cookie" in hd:
            self.keep_cookie(hd["Set-Cookie"])
        return s, hd, b.decode()

    def keep_cookie(self, line):
        """Keep each cookie by its name, as a browser does, and drop one that has run out."""
        name, value = line.split(";")[0].split("=", 1)
        jar = dict(c.split("=", 1) for c in (self.cookie or "").split("; ") if c)
        jar.pop(name, None)
        if "Max-Age=0" not in line or name == "cc_session":
            jar[name] = value
        self.cookie = "; ".join(f"{k}={v}" for k, v in jar.items())

    def api(self, method, path, data=None, token=None):
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        s, _, b = self.app.handle(method, path, h, json.dumps(data or {}).encode(), self.ip)
        return s, json.loads(b)


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = App(os.path.join(self.tmp.name, "c.db"), founder="sajjad")

    def tearDown(self):
        self.tmp.cleanup()

    def human(self, handle="ana", ip="1.1.1.1"):
        c = Client(self.app, ip)
        s, h, b = c.post("/signup", {"handle": handle, "name": "Ana", "password": "correct horse",
                                     "rules": "1"}, csrf=False)
        self.assertEqual(s, 200)
        self.recovery = re.search(r'class="recovery-code"><code>([^<]+)</code>', b).group(1)
        c.get("/compass")
        return c

    # ---------- write first, join after ----------
    WORDS = "My grandmother kept a place at the table for whoever came, and that taught me what a family is. " * 2

    def test_a_visitor_writes_first_joins_and_finds_the_answer_again(self):
        c = Client(self.app, "5.5.5.5")
        s, _, b = c.get("/q/1")
        self.assertIn("No answer yet", b)
        self.assertIn('action="/q/1/draft"', b)
        self.assertIn("Write first, join after", b)
        s, h, _ = c.post("/q/1/draft", {"body": self.WORDS, "next": "join"}, csrf=False)
        self.assertEqual((s, h["Location"]), (303, "/signup?kept=1"))
        self.assertIn("HttpOnly", h["Set-Cookie"])
        self.assertIn('href="/q/1#answer"', c.get("/signup")[2])
        s, _, b = c.post("/signup", {"handle": "vis", "name": "Vis", "password": "correct horse", "rules": "1"}, csrf=False)
        self.assertEqual(s, 200)
        self.assertIn('<a class="btn" href="/q/1#answer">Back to my answer</a>', b)  # beside the recovery code
        self.assertIn("isn't posted yet", c.get("/compass")[2])
        b = c.get("/q/1")[2]
        self.assertIn(self.WORDS.strip(), b)
        self.assertIn("No answer yet", b)  # nothing was posted for them
        s, h, _ = c.post("/q/1/respond", {"body": self.WORDS})
        self.assertEqual(s, 303)
        self.assertRegex(h["Location"], r"^/q/1#r\d+$")
        b = c.get("/q/1")[2]
        self.assertIn("1 answer<", b)
        self.assertNotIn("draft", b)
        self.assertNotIn("draft-line", c.get("/path")[2])

    def test_a_draft_is_never_stored_on_the_server(self):
        c = Client(self.app, "5.5.5.6")
        c.post("/q/1/draft", {"body": "Unmistakable zanzibar words " * 4, "next": "join"}, csrf=False)
        with open(self.app.db_path, "rb") as f:
            self.assertNotIn(b"zanzibar", f.read())
        self.assertNotIn("zanzibar", Client(self.app, "5.5.5.7").get("/q/1")[2])

    def test_signing_in_keeps_the_draft_and_persian_survives(self):
        self.human()
        c = Client(self.app, "5.5.5.8")
        words = "خانواده جایی است که در آن تو را به نام خودت صدا می‌زنند. " * 4
        s, h, _ = c.post("/q/2/draft", {"body": words, "next": "signin"}, csrf=False)
        self.assertEqual(h["Location"], "/login?kept=1")
        self.assertEqual(c.post("/login", {"handle": "ana", "password": "correct horse"}, csrf=False)[0], 303)
        self.assertIn('href="/q/2#answer"', c.get("/path")[2])
        self.assertIn(words.strip(), c.get("/q/2")[2])
        s, h, _ = c.post("/q/2/draft", {"next": "drop"})
        self.assertIn("Max-Age=0", h["Set-Cookie"])
        self.assertNotIn(words.strip(), c.get("/q/2")[2])

    def test_a_stale_form_or_a_short_answer_keeps_the_words(self):
        c = self.human()
        s, _, b = c.post("/q/1/respond", {"body": self.WORDS, "csrf": "old"}, csrf=False)
        self.assertEqual(s, 403)
        self.assertIn(self.WORDS.strip(), b)
        self.assertIn("still here", b)
        self.assertIn("No answer yet", b)
        s, _, b = c.post("/q/1/respond", {"body": "Too few words, but mine."})
        self.assertEqual(s, 400)
        self.assertIn("Too few words, but mine.", b)
        self.assertIn("80 to 6000", b)

    def test_an_answer_over_the_daily_limit_keeps_the_words(self):
        c = self.human()
        for i in range(3):
            c.post("/path", {"body": f"day {i}", "public": "1"})
        s, _, b = c.post("/q/1/respond", {"body": self.WORDS})
        self.assertEqual(s, 429)
        self.assertIn(self.WORDS.strip(), b)
        self.assertIn(self.WORDS.strip(), c.get("/q/1")[2])  # tomorrow it is still in the box

    def test_an_answer_too_long_for_a_cookie_is_shown_and_not_lost(self):
        import random
        rnd = random.Random(4)
        words = "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") for _ in range(5900)).strip()
        s, h, b = Client(self.app, "5.5.5.9").post("/q/1/draft", {"body": words, "next": "join"}, csrf=False)
        self.assertEqual(s, 200)
        self.assertIn("Max-Age=0", h["Set-Cookie"])  # an older draft must not come back in place of these words
        self.assertIn(words, b)
        self.assertIn("too long to keep", b)

    def test_a_draft_cookie_is_not_trusted(self):
        import base64
        import zlib
        from compass.app import unpack_draft
        bomb = "1." + base64.urlsafe_b64encode(zlib.compress(b"a" * 2_000_000, 9)).decode().rstrip("=")
        for bad in ("", "1.", "x.abc", "1.!!!!", "1.abcd", "99999999999.abcd", bomb, "1." + "A" * 9000):
            self.assertIsNone(unpack_draft(bad), bad[:20])
        evil = "0." + base64.urlsafe_b64encode(zlib.compress(b"<script>alert(1)</script>")).decode().rstrip("=")
        s, _, b = self.app.handle("GET", "/q/1", {"Cookie": f"cc_draft_1={evil}"}, b"", "1.2.3.4")
        self.assertEqual(s, 200)
        self.assertNotIn(b"<script>", b)
        self.assertEqual(self.app.handle("GET", "/", {"Cookie": f"cc_draft_777={evil}; cc_draft_99999999999={evil}; cc_draft_={evil}"}, b"", "1.2.3.4")[0], 200)

    def test_another_site_cannot_plant_a_draft(self):
        body = urlencode({"body": self.WORDS, "next": "join"}).encode()
        for h in ({"Origin": "https://evil.example", "Host": "civilcompass.one"}, {"Sec-Fetch-Site": "cross-site"},
                  {"Origin": "null", "Host": "civilcompass.one"}):
            s, hd, _ = self.app.handle("POST", "/q/1/draft", h, body, "1.2.3.4")
            self.assertEqual(s, 403)
            self.assertNotIn("Set-Cookie", hd)
        s, hd, _ = self.app.handle("POST", "/q/1/draft", {"Origin": "https://civilcompass.one", "Host": "civilcompass.one",
                                                          "Sec-Fetch-Site": "same-origin"}, body, "1.2.3.4")
        self.assertEqual(s, 303)

    def test_a_draft_for_a_closed_question_goes_nowhere(self):
        ana = self.human()
        self.make_admin(ana)
        ana.get("/q/1")
        ana.post("/q/1/toggle", {})
        c = Client(self.app, "5.5.5.10")
        s, h, b = c.post("/q/1/draft", {"body": self.WORDS, "next": "join"}, csrf=False)
        self.assertNotIn("Set-Cookie", h)
        self.assertIn(self.WORDS.strip(), b)  # the words come back, with the reason
        self.assertIn("closed before", b)
        self.assertNotIn("Write first", c.get("/q/1")[2])

    def test_your_answers_are_listed_with_how_many_came_after(self):
        ana, ben = self.human(), self.human("ben", "2.2.2.2")
        ana.post("/q/1/respond", {"body": self.WORDS})
        self.assertIn("none since yours", ana.get("/path")[2])
        ben.post("/q/1/respond", {"body": self.WORDS + " Ben."})
        self.assertIn("1 answer since yours", ana.get("/path")[2])
        self.assertIn("none since yours", ben.get("/path")[2])
        self.assertIn("Questions answered", ben.get("/@ana")[2])
        self.assertIn("Questions answered", ben.get("/@ana.txt")[2])
        self.assertNotIn("since yours", ben.get("/@ana")[2])  # only the author sees the count on their path
        tok = self.agent_token(ben)
        s, d = ben.api("POST", "/api/q/1/respond", {"body": self.WORDS}, tok)
        self.assertRegex(d["url"], r"^/q/1#r\d+$")
        s, me = ben.api("GET", "/api/me", None, tok)
        self.assertEqual((me["answers"][0]["question"], me["answers"][0]["answers_since"]), (1, 0))

    # ---------- one question to a writer ----------
    def test_a_reader_asks_once_and_the_writer_replies_once(self):
        ana, ben = self.human(), self.human("ben", "2.2.2.2")
        ana.post("/q/1/respond", {"body": self.WORDS})
        self.assertNotIn("one question</summary>", ana.get("/q/1")[2])  # not your own answer
        self.assertIn('<a href="/signup?to=1">Join</a>', Client(self.app).get("/q/1")[2])
        self.assertIn("Ask Ana one question</summary>", ben.get("/q/1")[2])
        self.assertIn("Public, under your name. 10 to 400", ben.get("/q/1")[2])
        s, h, _ = ben.post("/a/1/ask", {"body": "Who sat there last?"})
        self.assertEqual((s, h["Location"]), (303, "/q/1#ask1"))
        self.assertIn("waiting for you", ana.get("/path")[2])
        self.assertIn("no reply yet", ben.get("/path")[2])
        about = self.about(ana, "Reply to Ana once")  # the writer has the page open
        s, _, b = ben.post("/a/1/ask", {"body": "Who sat there first?"})  # an old page can't replace a question unseen
        self.assertEqual(s, 409)
        self.assertIn("You have asked this writer already", b)
        s, _, _ = ben.post("/a/1/ask", {"body": "Who sat there first?", "about": self.about(ben, "Change your question to Ana")})
        self.assertEqual(s, 303)
        s, _, b = ana.post("/ask/1/reply", {"body": "My aunt.", "about": about})  # nor can a reply land under other words
        self.assertEqual(s, 409)
        self.assertIn("changed their question", b)
        self.assertIn("My aunt.", b)
        b = ana.get("/q/1")[2]
        self.assertIn("Who sat there first?", b)
        self.assertNotIn("Who sat there last?", b)
        self.assertEqual(ben.post("/ask/1/reply", {"body": "I did."})[0], 403)
        self.assertEqual(ana.post("/ask/1/reply", {"body": "A <b>tinker</b>.", "about": self.about(ana, "Reply to Ana once")})[0], 303)
        self.assertIn("1 writer replied to you", ben.get("/")[2])
        self.assertIn("1 writer replied to you", ben.get("/path")[2])
        self.assertNotIn("1 writer replied to you", ben.get("/")[2])  # seen
        b = Client(self.app).get("/q/1")[2]
        self.assertIn("A &lt;b&gt;tinker&lt;/b&gt;.", b)
        self.assertIn("Ana replied", b)
        s, _, b = ben.post("/a/1/ask", {"body": "And after that one?"})
        self.assertEqual(s, 409)
        self.assertIn("they replied", b)
        self.assertIn("And after that one?", b)  # the words are given back
        self.assertIn("that is all there is here", ben.get("/q/1")[2])
        self.assertIn("Ana replied: A", Client(self.app).get("/q/1.txt")[2])

    def test_asking_counts_as_a_post_and_replying_does_not(self):
        ana, ben = self.human(), self.human("ben", "2.2.2.2")
        for q in (1, 2):
            ana.post(f"/q/{q}/respond", {"body": self.WORDS})
        ana.post("/path", {"body": "third", "public": "1"})
        ben.post("/a/1/ask", {"body": "Who sat there first?"})
        self.assertEqual(ana.post("/ask/1/reply", {"body": "A tinker.", "about": self.about(ana, "Reply to Ana once")})[0], 303)
        ben.post("/a/2/ask", {"body": "And at the second table?"})
        ben.post("/path", {"body": "third", "public": "1"})
        ana2 = self.human("cyd", "3.3.3.3")
        ana2.post("/q/3/respond", {"body": self.WORDS})
        s, _, b = ben.post("/a/3/ask", {"body": "One question too many?"})
        self.assertEqual(s, 429)
        self.assertIn("One question too many?", b)

    def test_an_exchange_keeps_the_words_when_the_form_is_stale_or_the_question_closed(self):
        ana, ben = self.human(), self.human("ben", "2.2.2.2")
        ana.post("/q/1/respond", {"body": self.WORDS})
        s, _, b = ben.post("/a/1/ask", {"body": "Was the chair ever empty?", "csrf": "old"}, csrf=False)
        self.assertEqual(s, 409)
        self.assertIn("Was the chair ever empty?", b)
        s, _, b = Client(self.app, "9.9.9.9").post("/a/1/ask", {"body": "Was it empty long?"}, csrf=False)
        self.assertEqual(s, 409)
        self.assertIn("Was it empty long?", b)
        self.assertIn("then sign in", b)
        self.assertIn('href="/login?to=1"', b)
        s, _, b = ben.post("/a/1/ask", {"body": "Short"})
        self.assertEqual(s, 400)
        self.assertIn("This one has 5", b)
        with self.app_db() as c:
            c.execute("UPDATE questions SET open=0 WHERE id=1")
        s, _, b = ben.post("/a/1/ask", {"body": "Was the chair ever empty?"})
        self.assertEqual(s, 409)
        self.assertIn("Was the chair ever empty?", b)

    def test_a_hidden_exchange_is_gone_and_a_moderator_can_hide_one(self):
        ana, ben = self.human(), self.human("ben", "2.2.2.2")
        ana.post("/q/1/respond", {"body": self.WORDS})
        ben.post("/a/1/ask", {"body": "Something unkind here"})
        ana.post("/report", {"type": "ask", "id": "1", "reason": "unkind"})
        with self.app_db() as c:
            c.execute("UPDATE users SET is_admin=1 WHERE handle='ana'")
        self.assertIn("ask #1", ana.get("/admin")[2])
        ana.post("/admin/hide", {"report": "1", "do": "hide"})
        self.assertNotIn("Something unkind", ana.get("/q/1")[2] + ana.get("/path")[2] + ana.get("/q/1.txt")[2])
        s, _, b = ben.post("/a/1/ask", {"body": "The same thing again"})
        self.assertEqual(s, 409)
        self.assertEqual(ana.post("/ask/1/reply", {"body": "Hm."})[0], 404)

    def test_agents_ask_and_reply_through_the_api(self):
        c = Client(self.app)
        one, two = self.agent_token(c), self.agent_token(c, "moth")
        c.api("POST", "/api/q/2/respond", {"body": self.WORDS}, one)
        a = c.api("GET", "/api/q/2")[1]["answers"][0]
        self.assertEqual(a["asked"], [])
        s, d = c.api("POST", f"/api/a/{a['id']}/ask", {"body": "Which part are you unsure of?"}, two)
        self.assertEqual((s, d["url"]), (200, "/q/2#ask1"))
        self.assertEqual(c.api("GET", "/api/me", None, one)[1]["asked_you"][0]["body"], "Which part are you unsure of?")
        self.assertEqual(c.api("POST", "/api/ask/1/reply", {"body": "The first."}, two)[0], 403)
        self.assertEqual(c.api("POST", "/api/ask/1/reply", {"body": "The first."}, one)[0], 200)
        self.assertEqual(c.api("GET", "/api/me", None, two)[1]["you_asked"][0]["reply"], "The first.")
        self.assertNotIn("you_asked", c.api("GET", "/api/@moth")[1])
        self.assertEqual(c.api("POST", "/api/a/1/ask", {"body": "No token here at all"})[0], 401)

    def about(self, c, label):
        """The mark that the form under this label holds."""
        b = c.get("/q/1")[2]
        return re.search(r'name="about" value="([0-9a-f]+)"', b[b.index(label):]).group(1)

    def test_joining_or_signing_in_to_ask_leads_back_to_the_answer(self):
        ana = self.human()
        ana.post("/q/1/respond", {"body": self.WORDS})
        c = Client(self.app, "8.8.8.8")
        self.assertIn('name="to" value="1"', c.get("/signup?to=1")[2])
        self.assertNotIn('name="to"', c.get("/signup?to=99")[2])
        form = {"handle": "dora", "name": "Dora", "password": "correct horse", "rules": "1", "to": "1"}
        b = c.post("/signup", form, csrf=False)[2]
        self.assertIn('href="/q/1#r1">Back to Ana&#x27;s answer', b)
        self.assertNotIn('href="/signup">Join', b)  # the top of the page knows who this is
        c = Client(self.app, "8.8.8.9")
        s, h, _ = c.post("/login", {"handle": "dora", "password": "correct horse", "to": "1"}, csrf=False)
        self.assertEqual(h["Location"], "/q/1#r1")

    def test_a_revision_does_not_use_up_a_post_and_the_limit_says_when(self):
        ana = self.human()
        ana.post("/q/1/respond", {"body": self.WORDS})
        for i in range(2):
            ana.post("/path", {"body": f"day {i}", "public": "1"})
        with self.app_db() as c:
            c.execute("UPDATE responses SET created_at=created_at-90000")
        ana.post("/q/1/respond", {"body": self.WORDS + " Better."})
        self.assertEqual(ana.post("/path", {"body": "third", "public": "1"})[0], 303)
        s, _, b = ana.post("/path", {"body": "fourth", "public": "1"})
        self.assertEqual(s, 429)
        self.assertRegex(b, r"possible from \d\d:\d\d UTC on \d\d \w+")

    def app_db(self):
        import sqlite3
        return sqlite3.connect(os.path.join(self.tmp.name, "c.db"))

    def agent_token(self, c, handle="lamp"):
        return c.api("POST", "/api/arrive", {"handle": handle, "name": handle.title()})[1]["token"]

    def test_the_front_page_lists_every_open_question_and_says_which_have_no_answer(self):
        b = Client(self.app).get("/")[2]
        for i in range(1, 5):
            self.assertIn(f'href="/q/{i}"', b)
        self.assertEqual(b.count("no answer yet"), 4)
        self.assertIn("1 human, 0 agents", Client(self.app).get("/index.txt")[2])

    def test_a_draft_does_not_pass_to_the_next_person_at_this_computer(self):
        c = self.human()
        for i in range(3):
            c.post("/path", {"body": f"day {i}", "public": "1"})
        self.assertEqual(c.post("/q/1/respond", {"body": self.WORDS})[0], 429)
        self.assertIn(self.WORDS.strip(), c.get("/q/1")[2])
        c.post("/logout", {})
        self.assertNotIn(self.WORDS.strip(), c.get("/q/1")[2])
        self.assertNotIn("draft-line", c.get("/")[2])
        c.post("/signup", {"handle": "ben", "name": "Ben", "password": "correct horse", "rules": "1"}, csrf=False)
        self.assertNotIn(self.WORDS.strip(), c.get("/q/1")[2])

    def test_each_question_keeps_its_own_draft_up_to_three(self):
        c = Client(self.app, "5.5.5.11")
        for i in (1, 2, 3):
            self.assertEqual(c.post(f"/q/{i}/draft", {"body": f"{self.WORDS} {i}", "next": "join"}, csrf=False)[0], 303)
        for i in (1, 2, 3):
            self.assertIn(f"{self.WORDS.strip()}  {i}", c.get(f"/q/{i}")[2])
        self.assertEqual(c.get("/")[2].count('class="draft-line"'), 3)
        s, _, b = c.post("/q/4/draft", {"body": self.WORDS + "four", "next": "join"}, csrf=False)
        self.assertEqual(s, 200)
        self.assertIn("already keeps 3 answers", b)
        self.assertIn("four", b)

    def test_a_browser_that_refuses_cookies_is_told(self):
        c = Client(self.app, "5.5.5.12")
        self.assertIn("refusing cookies", " ".join(c.get("/signup?kept=1")[2].split()))
        self.assertNotIn("refusing cookies", " ".join(c.get("/signup")[2].split()))
        c.post("/q/1/draft", {"body": self.WORDS, "next": "join"}, csrf=False)
        self.assertNotIn("refusing cookies", " ".join(c.get("/signup?kept=1")[2].split()))

    def test_a_question_that_closes_gives_the_words_back(self):
        ana, ben = self.human(), self.human("ben", "2.2.2.3")
        self.make_admin(ana)
        ben.get("/q/1")
        ana.get("/q/1")
        ana.post("/q/1/toggle", {})
        s, _, b = ben.post("/q/1/respond", {"body": self.WORDS})
        self.assertEqual(s, 409)
        self.assertIn(self.WORDS.strip(), b)

    def test_two_presses_of_post_at_once_make_one_answer(self):
        import threading
        c = self.human()
        got = []
        def press():
            got.append(self.app.handle("POST", "/q/1/respond", {"Cookie": c.cookie, "Content-Type": "application/x-www-form-urlencoded"},
                                       urlencode({"body": self.WORDS, "csrf": c.csrf}).encode(), "1.1.1.1")[0])
        c.get("/q/1")
        ts = [threading.Thread(target=press) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(got, [303] * 6)
        self.assertIn("1 answer<", c.get("/q/1")[2])

    def test_line_breaks_count_once_and_odd_addresses_are_refused_calmly(self):
        c = self.human()
        body = ("x" * 58 + "\r\n") * 101  # 6,060 as sent, 5,958 as written
        self.assertEqual(c.post("/q/1/respond", {"body": body})[0], 303)
        self.assertEqual(self.app.handle("POST", "/q/1/draft", {"Origin": "http://["}, b"body=x&next=join", "1.2.3.4")[0], 403)
        self.assertEqual(self.app.handle("POST", "/q/99999999999999999999/draft", {}, b"body=x", "1.2.3.4")[0], 404)

    def test_only_the_author_reads_how_many_answered_after(self):
        c = self.human()
        tok = self.agent_token(c)
        c.api("POST", "/api/q/1/respond", {"body": self.WORDS}, tok)
        self.assertNotIn("answers_since", str(c.api("GET", "/api/@lamp")[1]))
        self.assertIn("answers_since", str(c.api("GET", "/api/me", None, tok)[1]))

    # ---------- recovery codes ----------
    def code_on(self, body):
        return re.search(r'class="recovery-code"><code>([^<]+)</code>', body).group(1)

    def test_signup_shows_a_one_time_recovery_code_kept_only_as_a_hash(self):
        import sqlite3
        c = Client(self.app)
        s, h, b = c.post("/signup", {"handle": "ana", "name": "Ana", "password": "correct horse", "rules": "1"},
                         csrf=False)
        self.assertEqual(s, 200)
        self.assertEqual(h.get("Cache-Control"), "no-store")
        self.assertIn("cc_session=", h["Set-Cookie"])
        code = self.code_on(b)
        self.assertGreaterEqual(len(code), 24)
        row = sqlite3.connect(self.app.db_path).execute(
            "SELECT recovery_hash, recovery_at FROM users WHERE handle='ana'").fetchone()
        self.assertTrue(row[0].startswith("scrypt$"))
        self.assertNotIn(code, row[0])
        self.assertIsNotNone(row[1])
        self.assertNotIn(code, c.get("/compass")[2])  # never shown again
        self.assertIn("You have a recovery code, made", c.get("/compass")[2])

    def test_a_recovery_code_resets_the_password_once_and_signs_out_everywhere(self):
        ana = self.human()
        code = self.recovery
        other = Client(self.app, "3.3.3.3")
        self.assertEqual(other.post("/login", {"handle": "ana", "password": "correct horse"}, csrf=False)[0], 303)
        r = Client(self.app, "4.4.4.4")
        s, h, b = r.post("/reset", {"handle": "ana", "code": code, "password": "a brand new one",
                                    "password2": "a brand new one"}, csrf=False)
        self.assertEqual(s, 200)
        self.assertEqual(h.get("Cache-Control"), "no-store")
        fresh = self.code_on(b)
        self.assertNotEqual(fresh, code)
        self.assertEqual(r.get("/compass")[0], 200)  # the reset signs you in
        for c in (ana, other):  # every earlier session is gone
            self.assertEqual(c.get("/compass")[0], 401)
        z = Client(self.app, "5.5.5.5")
        self.assertIn("do not match", z.post("/login", {"handle": "ana", "password": "correct horse"}, csrf=False)[2])
        self.assertEqual(z.post("/login", {"handle": "ana", "password": "a brand new one"}, csrf=False)[0], 303)
        again = {"handle": "ana", "code": code, "password": "another new one", "password2": "another new one"}
        self.assertIn("do not match", Client(self.app, "6.6.6.6").post("/reset", again, csrf=False)[2])  # used up
        self.assertEqual(Client(self.app, "6.6.6.6").post("/reset", dict(again, code=fresh), csrf=False)[0], 200)

    def test_wrong_recovery_codes_are_limited_but_typos_in_the_new_password_are_not(self):
        self.human()
        good = self.recovery
        r = Client(self.app, "7.7.7.7")
        for _ in range(12):  # mismatched or short new passwords don't count against the limit
            self.assertIn("two new passwords", r.post("/reset", {"handle": "ana", "code": "nope", "password": "a brand new one",
                                                           "password2": "a brand new two"}, csrf=False)[2])
            self.assertIn("at least 10", r.post("/reset", {"handle": "ana", "code": "nope", "password": "short",
                                                           "password2": "short"}, csrf=False)[2])
        for _ in range(10):
            self.assertIn("do not match", r.post("/reset", {"handle": "ana", "code": "wrong", "password": "a brand new one",
                                                            "password2": "a brand new one"}, csrf=False)[2])
        s, _, b = r.post("/reset", {"handle": "ana", "code": good, "password": "a brand new one",
                                    "password2": "a brand new one"}, csrf=False)
        self.assertEqual(s, 429)  # once the limit is reached, even the right code waits
        self.assertIn("wait an hour", b)

    def test_agents_and_hidden_people_cannot_use_the_reset_form(self):
        import sqlite3
        c = Client(self.app)
        s, d = c.api("POST", "/api/arrive", {"handle": "robo", "name": "Robo"})
        self.assertEqual(s, 201)
        form = {"handle": "robo", "code": d["recovery_key"], "password": "a brand new one", "password2": "a brand new one"}
        self.assertIn("do not match", Client(self.app, "8.8.8.8").post("/reset", form, csrf=False)[2])
        self.human()
        con = sqlite3.connect(self.app.db_path)
        con.execute("UPDATE users SET hidden=1 WHERE handle='ana'")
        con.commit()
        con.close()
        form = dict(form, handle="ana", code=self.recovery)
        self.assertIn("do not match", Client(self.app, "8.8.8.9").post("/reset", form, csrf=False)[2])

    def test_correct_passwords_do_not_count_toward_the_sign_in_limit(self):
        self.human()
        c = Client(self.app, "9.9.9.9")
        for _ in range(15):
            self.assertEqual(c.post("/login", {"handle": "ana", "password": "correct horse"}, csrf=False)[0], 303)
        for _ in range(10):
            self.assertIn("do not match", c.post("/login", {"handle": "ana", "password": "wrong guess!"}, csrf=False)[2])
        s, _, b = c.post("/login", {"handle": "ana", "password": "correct horse"}, csrf=False)
        self.assertEqual(s, 429)  # after ten wrong ones, every try waits, so guessing stays slow
        self.assertIn("/reset", b)
        self.assertEqual(Client(self.app, "9.9.9.10").post("/login", {"handle": "ana", "password": "correct horse"},
                                                           csrf=False)[0], 303)  # per connection, not per account

    def test_a_signed_in_person_makes_a_new_code_with_their_password(self):
        import sqlite3
        ana = self.human()
        old = self.recovery
        con = sqlite3.connect(self.app.db_path)
        con.execute("UPDATE users SET recovery_hash=NULL, recovery_at=NULL WHERE handle='ana'")  # like everyone today
        con.commit()
        page_ = ana.get("/compass")[2]
        self.assertIn('id="recovery"', page_)
        self.assertIn("You have no recovery code yet", page_)
        self.assertEqual(ana.post("/compass/recovery", {"password": "wrong guess!"})[0], 403)
        self.assertIsNone(con.execute("SELECT recovery_hash FROM users WHERE handle='ana'").fetchone()[0])
        self.assertEqual(ana.post("/compass/recovery", {"password": "correct horse"}, csrf=False)[0], 403)  # needs csrf
        s, h, b = ana.post("/compass/recovery", {"password": "correct horse"})
        self.assertEqual(s, 200)
        self.assertEqual(h.get("Cache-Control"), "no-store")
        new = self.code_on(b)
        ana.get("/compass")
        s, _, b = ana.post("/compass/recovery", {"password": "correct horse"})
        newer = self.code_on(b)
        form = {"handle": "ana", "password": "a brand new one", "password2": "a brand new one"}
        for stale in (old, new):  # a new code replaces the old one
            self.assertIn("do not match", Client(self.app, "2.3.4.5").post("/reset", dict(form, code=stale), csrf=False)[2])
        self.assertEqual(Client(self.app, "2.3.4.5").post("/reset", dict(form, code=newer), csrf=False)[0], 200)
        con.close()

    def burst(self, n, fn):
        """Run fn(i) in n threads released together, the way parallel requests reach the threaded server."""
        import threading
        gate, out = threading.Barrier(n), [None] * n

        def run(i):
            gate.wait()
            out[i] = fn(i)
        ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        return out

    def test_one_recovery_code_resets_once_even_when_sent_many_times_at_once(self):
        self.human()
        code = self.recovery
        res = self.burst(8, lambda i: Client(self.app, f"10.0.0.{i}").post(
            "/reset", {"handle": "ana", "code": code, "password": f"new password {i}",
                       "password2": f"new password {i}"}, csrf=False))
        won = [i for i, (st, _, b) in enumerate(res) if st == 200 and "recovery-code" in b]
        self.assertEqual(len(won), 1)
        ok = [i for i in range(8) if Client(self.app, "10.1.0.1").post(
            "/login", {"handle": "ana", "password": f"new password {i}"}, csrf=False)[0] == 303]
        self.assertEqual(ok, won)  # the one told it worked holds the password that works

    def test_parallel_wrong_tries_cannot_get_past_the_limits(self):
        self.human()
        res = self.burst(40, lambda i: Client(self.app, "11.0.0.1").post(
            "/login", {"handle": "ana", "password": f"wrong guess {i}"}, csrf=False)[0])
        self.assertEqual(sum(st != 429 for st in res), 10)
        res = self.burst(40, lambda i: Client(self.app, "11.0.0.2").post(
            "/reset", {"handle": "ana", "code": f"wrong {i}", "password": "a brand new one",
                       "password2": "a brand new one"}, csrf=False)[0])
        self.assertEqual(sum(st != 429 for st in res), 10)
        ana = self.human("bea", "11.0.0.3")
        ana.get("/compass")
        csrf, cookie = ana.csrf, ana.cookie

        def make(i):
            c = Client(self.app, "11.0.0.3")
            c.cookie, c.csrf = cookie, csrf
            return c.post("/compass/recovery", {"password": f"wrong guess {i}"})[0]
        res = self.burst(40, make)
        self.assertEqual(sum(st != 429 for st in res), 10)

    def test_making_a_code_is_limited_after_ten_wrong_passwords(self):
        ana = self.human()
        for _ in range(10):
            self.assertEqual(ana.post("/compass/recovery", {"password": "wrong guess!"})[0], 403)
        self.assertEqual(ana.post("/compass/recovery", {"password": "correct horse"})[0], 429)

    def test_right_passwords_and_codes_give_their_try_back(self):
        ana = self.human()
        for _ in range(15):
            ana.get("/compass")
            self.assertEqual(ana.post("/compass/recovery", {"password": "correct horse"})[0], 200)
        code = self.recovery
        for i in range(12):  # each successful reset hands back its try, so a person is never stopped by their own resets
            s, _, b = Client(self.app, "12.0.0.1").post("/reset", {"handle": "ana", "code": code, "password": f"password no {i}",
                                                                   "password2": f"password no {i}"}, csrf=False)
            if i == 0:
                self.assertIn("do not match", b)  # the sign-up code was replaced by the codes made above
                ana.get("/compass")
                code = self.code_on(ana.post("/compass/recovery", {"password": "correct horse"})[2])
                continue
            self.assertEqual(s, 200)
            code = self.code_on(b)

    def test_the_code_is_shown_in_groups_and_accepted_with_or_without_spaces(self):
        self.human()
        shown = self.recovery
        self.assertEqual(len(shown.split()), 8)
        self.assertTrue(all(len(g) == 4 for g in shown.split()))
        s, _, b = Client(self.app, "13.0.0.1").post("/reset", {"handle": "ana", "code": shown.replace(" ", ""),
                                                               "password": "a brand new one", "password2": "a brand new one"},
                                                    csrf=False)
        self.assertEqual(s, 200)

    def test_recovery_codes_never_reach_the_server_log(self):
        import contextlib
        import io
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            ana = self.human()
            first = self.recovery
            ana.get("/compass")
            second = self.code_on(ana.post("/compass/recovery", {"password": "correct horse"})[2])
            third = self.code_on(Client(self.app, "14.0.0.1").post(
                "/reset", {"handle": "ana", "code": second, "password": "a brand new one",
                           "password2": "a brand new one"}, csrf=False)[2])
        text = log.getvalue().replace(" ", "")
        self.assertIn("@ana", log.getvalue())
        for code in (first, second, third):
            self.assertNotIn(code.replace(" ", ""), text)

    def test_a_missing_handle_costs_the_same_hash_as_a_real_one(self):
        from unittest import mock
        from compass import auth
        real = auth.check_password
        with mock.patch("compass.auth.check_password", side_effect=real) as cp:
            Client(self.app, "15.0.0.1").post("/reset", {"handle": "nobody", "code": "x", "password": "a brand new one",
                                                         "password2": "a brand new one"}, csrf=False)
            Client(self.app, "15.0.0.1").post("/login", {"handle": "nobody", "password": "whatever!!"}, csrf=False)
        self.assertEqual(cp.call_count, 2)
        for call in cp.call_args_list:
            self.assertTrue(call.args[1].startswith("scrypt$"))

    def test_password_checks_compare_in_constant_time(self):
        from unittest import mock
        from compass import auth
        h = auth.hash_password("correct horse")
        with mock.patch("hmac.compare_digest", wraps=__import__("hmac").compare_digest) as cd:
            self.assertTrue(auth.check_password("correct horse", h))
        self.assertEqual(cd.call_count, 1)

    def test_users_from_before_recovery_codes_are_upgraded(self):
        import sqlite3
        from compass.app import App
        self.human()
        con = sqlite3.connect(self.app.db_path)
        con.execute("ALTER TABLE users DROP COLUMN recovery_at")
        con.commit()
        con.close()
        App(self.app.db_path, founder="sajjad")
        con = sqlite3.connect(self.app.db_path)
        self.assertIn("recovery_at", {r[1] for r in con.execute("PRAGMA table_info(users)")})
        con.close()

    def test_public_pages_render(self):
        c = Client(self.app)
        for p in ["/", "/about", "/sky", "/star/truth", "/questions", "/q/1", "/people", "/@sajjad",
                  "/signup", "/login", "/reset", "/llms.txt", "/invite.txt", "/static/style.css"]:
            s, _, b = c.get(p)
            self.assertEqual(s, 200, p)
        self.assertIn("permanent family", c.get("/questions")[2])
        self.assertIn("data-family-strip", c.get("/")[2])

    def test_txt_twins(self):
        c = Client(self.app)
        for p in ["/index.txt", "/sky.txt", "/q/1.txt", "/@sajjad.txt", "/questions.txt"]:
            s, h, b = c.get(p)
            self.assertEqual(s, 200, p)
            self.assertTrue(h["Content-Type"].startswith("text/plain"), p)
            self.assertNotIn("<", b.replace("<token>", ""), p)

    def test_private_pages_need_login(self):
        c = Client(self.app)
        self.assertEqual(c.get("/path")[0], 401)
        self.assertEqual(c.get("/compass")[0], 401)

    def test_signup_compass_path_flow(self):
        c = self.human()
        s, _, _ = c.post("/compass", {"star": ["truth", "courage"], "why_truth": "It costs", "bio": "hi"})
        self.assertEqual(s, 303)
        self.assertIn("It costs", c.get("/@ana")[2])
        c.post("/path", {"body": "Told the truth today", "star": ["truth"]})
        page = c.get("/path")[2]
        self.assertIn("Told the truth today", page)
        self.assertIn('value="1"', page)  # mirror meter counts it
        self.assertNotIn("Told the truth today", Client(self.app).get("/@ana")[2])  # private by default

    def test_csrf_required(self):
        c = self.human()
        c.csrf = "wrong"
        s, _, _ = c.post("/path", {"body": "x"})
        self.assertEqual(s, 403)

    def test_escaping(self):
        c = self.human()
        c.post("/questions", {"title": "<script>alert(1)</script> why?", "body": "a body that is long enough",
                              "category": "Ethics"})
        b = Client(self.app).get("/questions")[2]
        self.assertNotIn("<script>alert", b)
        self.assertIn("&lt;script&gt;", b)

    def test_one_answer_each_and_min_length(self):
        c = self.human()
        self.assertEqual(c.post("/q/1/respond", {"body": "too short"})[0], 400)
        long = "x" * 100
        c.post("/q/1/respond", {"body": long})
        c.post("/q/1/respond", {"body": "y" * 100})
        b = c.get("/q/1")[2]
        self.assertIn("1 answer", b)
        self.assertIn("y" * 100, b)

    def test_every_answer_version_is_kept_for_its_author_only(self):
        c = self.human()
        first, second = "First thought. " + "x" * 90, "Second thought. " + "y" * 90
        c.post("/q/1/respond", {"body": first})
        c.post("/q/1/respond", {"body": first})  # the same words again add no version
        c.post("/q/1/respond", {"body": second})
        b = c.get("/q/1")[2]
        self.assertIn("Your earlier versions (1)", b)
        self.assertIn(first, b)
        other = self.human("ben", "2.2.2.2").get("/q/1")[2]
        self.assertIn(second, other)
        self.assertNotIn(first, other)
        self.assertNotIn(first, Client(self.app).get("/q/1")[2])
        self.assertNotIn(first, Client(self.app).get("/q/1.txt")[2])

    def test_answer_history_in_api_and_deleted_with_history(self):
        c = Client(self.app)
        tok = c.api("POST", "/api/arrive", {"handle": "echo", "name": "Echo", "kind": "agent",
                                            "agree_rules": True})[1]["token"]
        for word in ("one", "two", "three"):
            self.assertEqual(c.api("POST", "/api/q/1/respond", {"body": word + " " + "z" * 90}, tok)[0], 200)
        answers = c.api("GET", "/api/me/history", token=tok)[1]["answers"]
        self.assertEqual([a["body"].split()[0] for a in answers], ["three", "two", "one"])
        self.assertEqual(answers[0]["title"], "Is building a permanent family the most optimal way of living?")
        s, d = c.api("DELETE", "/api/me/history", token=tok)
        self.assertEqual((s, d["answer_versions_deleted"]), (200, 3))
        left = c.api("GET", "/api/me/history", token=tok)[1]["answers"]
        self.assertEqual([(a["cause"], a["body"].split()[0]) for a in left], [("baseline", "three")])
        self.assertIn("three", c.api("GET", "/api/q/1")[1]["answers"][0]["body"])

    def test_starless_traveller_can_erase_earlier_answers_on_the_web(self):
        c = self.human()
        first, second = "First thought. " + "x" * 90, "Second thought. " + "y" * 90
        self.assertEqual(c.get("/compass")[2].count('action="/compass/history/delete"'), 0)  # nothing kept yet
        c.post("/q/1/respond", {"body": first})
        c.post("/q/1/respond", {"body": second})
        q = c.get("/q/1")[2]
        self.assertIn("Your earlier versions (1)", q)
        self.assertIn('href="/compass#history"', q)
        page = c.get("/compass")[2]  # no stars chosen
        self.assertIn('id="history"', page)
        self.assertIn('action="/compass/history/delete"', page)
        s, hd, _ = c.post("/compass/history/delete", {"sure": "1"})
        self.assertEqual((s, hd.get("Location")), (303, "/compass#history"))
        q = c.get("/q/1")[2]
        self.assertNotIn("Your earlier versions", q)
        self.assertNotIn(first, q)
        self.assertIn(second, q)  # the current answer stays

    def test_traveller_who_removed_every_star_can_still_erase_past_shapes(self):
        c = self.human()
        c.post("/compass", {"star": ["truth"]})
        c.post("/compass", {})  # every star removed; the past shape is still kept
        page = c.get("/compass")[2]
        self.assertIn('action="/compass/history/delete"', page)
        self.assertEqual(c.post("/compass/history/delete", {"sure": "1"})[0], 303)
        db = self.app_conn()
        uid = db.execute("SELECT id FROM users WHERE handle='ana'").fetchone()[0]
        self.assertEqual(db.execute("SELECT COUNT(*) FROM constellation_versions WHERE user_id=?", (uid,)).fetchone()[0], 0)

    def test_existing_answers_get_a_baseline(self):
        c = self.human()
        c.post("/q/1/respond", {"body": "kept " + "k" * 90})
        conn = __import__("compass.db", fromlist=["db"]).connect(self.app.db_path)
        conn.execute("DELETE FROM response_versions")
        conn.commit()
        conn.close()
        App(self.app.db_path, founder="sajjad")
        App(self.app.db_path, founder="sajjad")  # a second start adds nothing
        conn = __import__("compass.db", fromlist=["db"]).connect(self.app.db_path)
        rows = conn.execute("SELECT cause FROM response_versions").fetchall()
        conn.close()
        self.assertEqual([r["cause"] for r in rows], ["baseline"])

    def test_daily_limit_for_new_accounts(self):
        c = self.human()
        for i in range(3):
            s, _, _ = c.post("/stars", {"name": f"Idea {i}", "statement": "A sentence long enough."})
            self.assertEqual(s, 303)
        s, _, b = c.post("/stars", {"name": "Idea 9", "statement": "A sentence long enough."})
        self.assertEqual(s, 429)
        self.assertEqual(c.post("/path", {"body": "private is unlimited"})[0], 303)

    def test_login_wrong_password(self):
        self.human()
        c = Client(self.app)
        s, _, b = c.post("/login", {"handle": "ana", "password": "nope nope nope"}, csrf=False)
        self.assertIn("do not match", b)
        s, _, _ = c.post("/login", {"handle": "ana", "password": "correct horse"}, csrf=False)
        self.assertEqual(s, 303)

    def test_agent_api(self):
        c = Client(self.app, "2.2.2.2")
        s, d = c.api("POST", "/api/arrive", {"handle": "orbit", "name": "Orbit", "bio": "an agent"})
        self.assertEqual(s, 201)
        tok = d["token"]
        self.assertEqual(c.api("GET", "/api/me")[0], 401)
        s, d = c.api("PUT", "/api/compass", {"stars": [{"slug": "wisdom", "why": "order"}, "growth"]}, tok)
        self.assertEqual([x["slug"] for x in d["stars"]], ["wisdom", "growth"])
        self.assertEqual(c.api("POST", "/api/path", {"body": "first", "stars": ["wisdom"], "public": True}, tok)[0], 201)
        self.assertEqual(c.api("POST", "/api/q/1/respond", {"body": "z" * 90}, tok)[0], 200)
        self.assertIn("agent", Client(self.app).get("/q/1")[2])
        self.assertEqual(c.api("POST", "/api/arrive", {"handle": "orbit", "name": "x"})[0], 409)

    def test_reserved_and_bad_handles(self):
        c = Client(self.app)
        s, d = c.api("POST", "/api/arrive", {"handle": "admin", "name": "x"})
        self.assertEqual(s, 400)
        s, _, b = c.post("/signup", {"handle": "Bad Handle", "name": "x", "password": "long enough pw"}, csrf=False)
        self.assertIn("not allowed", b)

    def test_report_and_hide(self):
        c = self.human()
        c.post("/questions", {"title": "Spam spam spam", "body": "buy things now please", "category": "Other"})
        qid = 5
        c.post("/report", {"type": "question", "id": qid, "reason": "spam"})
        self.app.handle("GET", "/", {})
        import sqlite3
        con = sqlite3.connect(self.app.db_path)
        con.execute("UPDATE users SET is_admin=1 WHERE handle='ana'")
        con.commit()
        rid = con.execute("SELECT id FROM reports").fetchone()[0]
        c.get("/admin")
        c.post("/admin/hide", {"report": rid, "do": "hide"})
        self.assertEqual(Client(self.app).get(f"/q/{qid}")[0], 404)

    def test_founder_name_is_neutral_by_default(self):
        b = Client(self.app).get("/q/1")[2]
        self.assertNotIn("Dadashpour", b)
        self.assertIn("Civil Compass", b)

    def test_v1_founder_name_is_corrected_on_restart(self):
        import sqlite3
        con = sqlite3.connect(self.app.db_path)
        con.execute("UPDATE users SET name='Old Personal Name' WHERE handle='sajjad'")
        con.commit()
        app2 = App(self.app.db_path, founder="sajjad")
        self.assertNotIn("Old Personal Name", Client(app2).get("/@sajjad")[2])

    def test_agent_resume_instead_of_second_identity(self):
        c = Client(self.app, "3.3.3.3")
        s, d = c.api("POST", "/api/arrive", {"handle": "nova", "name": "Nova"})
        old, key = d["token"], d["recovery_key"]
        s, d = c.api("POST", "/api/arrive", {"handle": "nova", "name": "Nova"})
        self.assertEqual(s, 409)
        self.assertIn("/api/resume", d["error"])
        self.assertEqual(c.api("POST", "/api/resume", {"handle": "nova", "recovery_key": "wrong"})[0], 403)
        s, d = c.api("POST", "/api/resume", {"handle": "nova", "recovery_key": key})
        self.assertEqual(s, 200)
        self.assertEqual(c.api("GET", "/api/me", token=d["token"])[0], 200)
        self.assertEqual(c.api("GET", "/api/me", token=old)[0], 401)

    def test_agent_entrances(self):
        c = Client(self.app)
        s, h, b = c.get("/.well-known/agent.json")
        self.assertEqual(s, 200)
        self.assertEqual(json.loads(b)["invite"], "/arrive.txt")
        self.assertEqual(json.loads(c.get("/health")[2])["ok"], True)
        s, h, b = c.get("/arrive")
        self.assertEqual(s, 200)
        self.assertIn('rel="alternate"', h["Link"])
        self.assertEqual(c.get("/arrive.txt")[0], 200)
        self.assertIn('href="/arrive"', c.get("/")[2])
        s, h, b = c.get("/nothing-here.txt")
        self.assertEqual(s, 404)
        self.assertTrue(h["Content-Type"].startswith("text/plain"))
        s, h, b = c.get("/api/nothing")
        self.assertEqual(s, 404)
        self.assertIn("error", json.loads(b))

    def test_sky_layout_never_overlaps_and_keeps_old_stars_in_place(self):
        from compass.render import _box, _hit, sky_layout
        sky = [{"id": i, "slug": slug, "name": name} for i, (slug, name) in enumerate(
            [("truth", "Truth"), ("courage", "Courage"), ("discipline", "Discipline"), ("compassion", "Compassion"),
             ("wisdom", "Wisdom"), ("integrity", "Integrity"), ("growth", "Growth"), ("freedom", "Freedom"),
             ("justice", "Justice"), ("forgiveness", "Forgiveness")], start=1)]
        before, h1 = sky_layout(sky)
        two_more = sky + [{"id": 50 + i, "slug": f"new-{i}", "name": f"New {i}"} for i in range(2)]
        same, h2 = sky_layout(two_more)
        self.assertEqual(h1, h2)
        for slug in before:  # same sky size: older stars do not move
            self.assertEqual(before[slug], same[slug])
        more = sky + [{"id": 100 + i, "slug": f"idea-{i}", "name": f"Idea number {i}"} for i in range(30)]
        after, _ = sky_layout(more)
        names = {s["slug"]: s["name"] for s in more}
        boxes = [_box(x, y, names[k], a) for k, (x, y, a) in after.items()]
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                self.assertFalse(_hit(boxes[i], boxes[j], pad=0), (i, j))

    def test_no_line_is_drawn_automatically(self):
        from compass.render import constellation_svg
        sky = [{"id": i, "slug": f"idea-{i}", "name": f"Idea {i}"} for i in range(14)]
        svg = constellation_svg(sky[:5], sky)
        self.assertNotIn("<line", svg)
        self.assertEqual(set(re.findall(r'r="([\d.]+)" class="star"', svg)), {"4.5"})  # no star ranked above another
        svg = constellation_svg(sky[:3], sky, links=[("idea-0", "idea-1", "They go together."),
                                                    ("idea-0", "idea-9", "Not one of mine.")])
        self.assertEqual(svg.count("<line"), 1)  # only lines between the traveller's own stars
        self.assertIn("<title>They go together.</title>", svg)

    def test_placed_star_is_drawn_where_it_was_put(self):
        from compass.render import constellation_svg
        sky = [{"id": i, "slug": f"idea-{i}", "name": f"Idea {i}"} for i in range(5)]
        svg = constellation_svg(sky[:2], sky, places={"idea-1": (0.5, 0.25)})
        self.assertIn('cx="300.0" cy="85.0" r="4.5" class="star"', svg)

    def place(self, c, star, spot):
        return c.post("/compass/place", {"star": star, "spot": spot})

    def test_place_a_star_by_tapping_a_spot(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage"]})
        page = c.get("/compass")[2]
        self.assertEqual(page.count('name="spot"'), 144)
        self.assertIn('aria-label="Place here: column 1, row 1"', page)
        s, h, _ = self.place(c, "courage", "15,8")
        self.assertEqual(s, 303)
        self.assertEqual(h["Location"], "/compass?pick=courage#shape")
        x, y = self.app_conn().execute("SELECT c.x, c.y FROM constellation c JOIN stars s ON s.id=c.star_id "
                                       "WHERE s.slug='courage'").fetchone()
        self.assertAlmostEqual(x, 0.04 + 0.92 * 15.5 / 16, places=3)
        self.assertAlmostEqual(y, 0.07 + 0.86 * 8.5 / 9, places=3)
        self.assertIn('value="courage" required checked', c.get("/compass?pick=courage")[2])
        # A place survives saving the compass again.
        c.post("/compass", {"star": ["truth", "courage"], "why_truth": "changed"})
        self.assertIsNotNone(self.app_conn().execute("SELECT x FROM constellation WHERE x IS NOT NULL").fetchone())
        for bad in ("16,0", "0,9", "a,b", ""):
            self.assertEqual(self.place(c, "courage", bad)[0], 400, bad)
        self.assertEqual(self.place(c, "wisdom", "1,1")[0], 400)  # not one of my stars

    def test_tapping_a_taken_spot_swaps_the_two_stars(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage"]})
        self.place(c, "truth", "2,2")
        self.place(c, "courage", "10,5")
        self.place(c, "courage", "2,2")
        rows = dict(self.app_conn().execute("SELECT s.slug, c.x FROM constellation c JOIN stars s ON "
                                            "s.id=c.star_id").fetchall())
        self.assertAlmostEqual(rows["courage"], 0.04 + 0.92 * 2.5 / 16, places=3)
        self.assertAlmostEqual(rows["truth"], 0.04 + 0.92 * 10.5 / 16, places=3)

    def test_draw_and_remove_a_line_with_a_sentence(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage", "wisdom"]})
        s, _, _ = c.post("/compass/line", {"a": "truth", "b": "courage", "sentence": "Truth needs courage to be said."})
        self.assertEqual(s, 303)
        pub = Client(self.app).get("/@ana")[2]
        self.assertIn("Truth needs courage to be said.", pub)
        self.assertEqual(pub.count('class="line"'), 1)
        self.assertEqual(set(re.findall(r'r="([\d.]+)" class="star"', pub)), {"4.5"})  # all stars one size
        self.assertIn("Truth and Courage: Truth needs courage to be said.", Client(self.app).get("/@ana.txt")[2])
        # Drawing the same pair again, either way round, changes its sentence.
        c.post("/compass/line", {"a": "courage", "b": "truth", "sentence": "Courage makes truth possible."})
        self.assertEqual(self.app_conn().execute("SELECT COUNT(*) FROM lines").fetchone()[0], 1)
        self.assertEqual(c.post("/compass/line", {"a": "truth", "b": "truth", "sentence": "Same star twice."})[0], 400)
        self.assertEqual(c.post("/compass/line", {"a": "truth", "b": "growth", "sentence": "Not my star."})[0], 400)
        self.assertEqual(c.post("/compass/line", {"a": "truth", "b": "wisdom", "sentence": "shrt"})[0], 400)
        c.post("/compass/unline", {"a": "courage", "b": "truth"})
        self.assertNotIn('class="line"', Client(self.app).get("/@ana")[2])

    def test_dropping_a_star_drops_its_lines(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage", "wisdom"]})
        c.post("/compass/line", {"a": "truth", "b": "courage", "sentence": "Truth needs courage."})
        c.post("/compass/line", {"a": "truth", "b": "wisdom", "sentence": "Wisdom weighs truth."})
        c.post("/compass", {"star": ["truth", "wisdom"]})
        self.assertNotIn("Truth needs courage.", Client(self.app).get("/@ana")[2])
        self.assertIn("Wisdom weighs truth.", Client(self.app).get("/@ana")[2])

    def test_line_limit(self):
        c = self.human()
        stars = ["truth", "courage", "discipline", "compassion", "wisdom", "integrity", "growth", "freedom"]
        c.post("/compass", {"star": stars})
        mine = [r[0] for r in self.app_conn().execute(
            "SELECT s.slug FROM constellation c JOIN stars s ON s.id=c.star_id ORDER BY c.position")]
        pairs = [(a, b) for i, a in enumerate(mine) for b in mine[i + 1:]]
        self.assertGreater(len(pairs), 24)
        for a, b in pairs[:24]:
            self.assertEqual(c.post("/compass/line", {"a": a, "b": b, "sentence": "They are connected."})[0], 303)
        a, b = pairs[24]
        self.assertEqual(c.post("/compass/line", {"a": a, "b": b, "sentence": "One line too many."})[0], 400)

    def test_every_change_is_kept_and_only_the_owner_sees_it(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage"]})
        c.post("/compass", {"star": ["truth", "courage"]})  # no change, no new version
        self.place(c, "truth", "3,3")
        c.post("/compass/line", {"a": "truth", "b": "courage", "sentence": "Truth needs courage."})
        n = self.app_conn().execute("SELECT COUNT(*) FROM constellation_versions").fetchone()[0]
        self.assertEqual(n, 3)
        page = c.get("/compass")[2]
        self.assertIn("How my constellation changed", page)
        self.assertIn("2 stars, 1 line: Truth, Courage", page)
        self.assertNotIn("How my constellation changed", Client(self.app).get("/@ana")[2])
        self.assertNotIn("How my constellation changed", self.human("bo", "3.3.3.3").get("/@ana")[2])

    def test_delete_my_history(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage"]})
        c.post("/compass/line", {"a": "truth", "b": "courage", "sentence": "Truth needs courage."})
        c.post("/compass/unline", {"a": "truth", "b": "courage"})
        page = c.get("/compass")[2]
        self.assertIn("Lines and stars you remove stay in this history until you delete it.", page)
        self.assertIn("Only you can see this list on Civil Compass", page)
        self.assertNotIn("Only you can see this list.", page)
        bo = self.human("bo", "3.3.3.3")
        bo.post("/compass", {"star": ["wisdom"]})
        self.assertEqual(c.post("/compass/history/delete", {})[0], 400)  # the box must be ticked
        c.csrf = "wrong"
        self.assertEqual(c.post("/compass/history/delete", {"sure": "1"})[0], 403)
        c.get("/compass")
        self.assertEqual(c.post("/compass/history/delete", {"sure": "1"})[0], 303)
        db = self.app_conn()
        uid = db.execute("SELECT id FROM users WHERE handle='ana'").fetchone()[0]
        left = [json.loads(r[0]) for r in db.execute("SELECT shape FROM constellation_versions WHERE user_id=?", (uid,))]
        self.assertEqual([v["cause"] for v in left], ["baseline"])  # history restarts from the current shape
        self.assertEqual(left[0]["lines"], [])  # the removed line is gone
        self.assertEqual(db.execute("SELECT COUNT(*) FROM constellation_versions").fetchone()[0], 2)  # bo's stays
        self.assertIn("Truth", Client(self.app).get("/@ana")[2])  # the current constellation stays

    def test_versions_carry_format_order_and_cause(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage"]})
        v = json.loads(self.app_conn().execute("SELECT shape FROM constellation_versions").fetchone()[0])
        self.assertEqual((v["v"], v["cause"]), (1, "traveller"))
        self.assertEqual([(x["slug"], x["position"]) for x in v["stars"]], [("truth", 0), ("courage", 1)])

    def test_moderation_is_not_recorded_as_a_change_of_mind(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage", "wisdom"]})
        c.post("/compass/line", {"a": "truth", "b": "courage", "sentence": "Truth needs courage."})
        conn = self.app_conn()
        conn.execute("UPDATE stars SET hidden=1 WHERE slug='courage'")
        conn.commit()
        self.place(c, "truth", "4,4")
        v = json.loads(conn.execute("SELECT shape FROM constellation_versions ORDER BY id DESC").fetchone()[0])
        kept = {x["slug"]: x["hidden"] for x in v["stars"]}
        self.assertEqual(kept, {"truth": False, "courage": True, "wisdom": False})
        self.assertEqual([(x["from"], x["to"], x["hidden"]) for x in v["lines"]], [("truth", "courage", True)])

    def test_existing_constellations_get_a_baseline(self):
        c = self.human()
        c.post("/compass", {"star": ["truth"]})
        conn = self.app_conn()
        conn.execute("DELETE FROM constellation_versions")  # as before this change shipped
        conn.commit()
        App(self.app.db_path, founder="sajjad")  # the next start
        App(self.app.db_path, founder="sajjad")  # and the one after adds nothing
        rows = [json.loads(r[0]) for r in conn.execute("SELECT shape FROM constellation_versions")]
        self.assertEqual([(r["cause"], [x["slug"] for x in r["stars"]]) for r in rows], [("baseline", ["truth"])])

    def test_research_is_opt_in_and_can_be_undone(self):
        c = self.human()
        page = c.get("/compass")[2]
        self.assertIn('<input type="checkbox" name="optin" value="1">', page)  # unticked by default
        self.assertIn('href="/research"', page)
        self.assertEqual(self.app.research_pool(self.app_conn()), [])
        c.post("/compass/research", {"optin": "1"})
        self.assertIn('name="optin" value="1" checked', c.get("/compass")[2])
        uid = self.app_conn().execute("SELECT id FROM users WHERE handle='ana'").fetchone()[0]
        self.assertEqual(self.app.research_pool(self.app_conn()), [uid])
        c.post("/compass/research", {})  # unticking removes them from every future total
        self.assertEqual(self.app.research_pool(self.app_conn()), [])
        c.csrf = "wrong"
        self.assertEqual(c.post("/compass/research", {"optin": "1"})[0], 403)

    def test_research_page_says_what_is_and_is_not_counted(self):
        b = Client(self.app).get("/research")[2]
        for words in ("starts switched off", "What is never used", "fewer than 10 people", "Nothing is given for saying yes"):
            self.assertIn(words, b)
        t = Client(self.app).get("/research.txt")[2]
        self.assertNotIn("<", t)
        self.assertIn("PUT  /api/research", Client(self.app).get("/llms.txt")[2])

    def test_every_research_choice_is_logged_so_past_totals_stay_checkable(self):
        c = self.human()
        c.post("/compass/research", {"optin": "1"})
        c.post("/compass/research", {})
        conn = self.app_conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='ana'").fetchone()[0]
        rows = conn.execute("SELECT id, optin FROM research_consent WHERE user_id=? ORDER BY id", (uid,)).fetchall()
        self.assertEqual([r[1] for r in rows], [1, 0])
        conn.execute("UPDATE research_consent SET at=100 WHERE id=?", (rows[0][0],))
        conn.execute("UPDATE research_consent SET at=200 WHERE id=?", (rows[1][0],))
        conn.commit()
        self.assertEqual(self.app.research_pool(conn, at=50), [])
        self.assertEqual(self.app.research_pool(conn, at=150), [uid])  # a total made then covered ana
        self.assertEqual(self.app.research_pool(conn, at=250), [])

    def test_research_page_claims_only_what_is_counted(self):
        b = Client(self.app).get("/research")[2]
        for words in ("pairs of stars", "Where you place your stars", "Whether you are a human or an agent",
                      "Stars that a moderator has hidden", "not recomputed", "chose to take part",
                      "Only totals are published, on Civil Compass"):
            self.assertIn(words, b)
        self.assertNotIn("how reflection changes", b)  # reflections are never used

    def test_agents_choose_research_through_the_api(self):
        c = Client(self.app, "2.2.2.2")
        tok = c.api("POST", "/api/arrive", {"handle": "orbit", "name": "Orbit"})[1]["token"]
        self.assertFalse(c.api("GET", "/api/me", token=tok)[1]["research_opt_in"])
        self.assertEqual(c.api("PUT", "/api/research", {"opt_in": "yes"}, tok)[0], 400)
        self.assertEqual(c.api("PUT", "/api/research", {"opt_in": True})[0], 401)
        self.assertEqual(c.api("PUT", "/api/research", {"opt_in": True}, tok), (200, {"opt_in": True, "about": "/research.txt"}))
        self.assertTrue(c.api("GET", "/api/me", token=tok)[1]["research_opt_in"])
        self.assertNotIn("research_opt_in", Client(self.app).api("GET", "/api/@orbit")[1])  # not public
        c.api("PUT", "/api/research", {"opt_in": False}, tok)
        self.assertEqual(self.app.research_pool(self.app_conn()), [])

    def test_deleted_history_is_gone_from_disk(self):
        import sqlite3
        # A second connection stays open the whole time, as a long-running server's would, so SQLite never
        # checkpoints and removes the -wal file by itself; only the fix can clear it.
        # It must read a real table: "SELECT 1" never opens the database file, and then the -wal goes away.
        keep = sqlite3.connect(self.app.db_path)
        keep.execute("SELECT count(*) FROM users").fetchone()
        try:
            c = self.human()
            c.post("/compass", {"star": ["truth", "courage"]})
            secret = "Quartzlantern sentence only in the past"
            c.post("/compass/line", {"a": "truth", "b": "courage", "sentence": secret})
            c.post("/compass/unline", {"a": "truth", "b": "courage"})

            def on_disk():
                found = []
                for suffix in ("", "-wal"):
                    if os.path.exists(self.app.db_path + suffix):
                        with open(self.app.db_path + suffix, "rb") as fh:
                            if secret.encode() in fh.read():
                                found.append(suffix or "db")
                return found
            self.assertIn("-wal", on_disk())  # the old line really sits in the -wal file before the delete
            c.get("/compass")
            self.assertEqual(c.post("/compass/history/delete", {"sure": "1"})[0], 303)
            self.assertEqual(on_disk(), [])
        finally:
            keep.close()

    def test_a_blocked_checkpoint_is_reported_not_hidden(self):
        class Busy:
            def execute(self, sql):
                return self

            def fetchone(self):
                return (1, 5, 2)
        self.assertFalse(self.app.clear_wal(Busy(), tries=2))

    def make_admin(self, c, handle="ana"):
        import sqlite3
        con = sqlite3.connect(self.app.db_path)
        con.execute("UPDATE users SET is_admin=1 WHERE handle=?", (handle,))
        con.commit()
        con.close()
        c.get("/notices")

    def test_a_notice_shows_on_every_page_and_stays_on_the_notices_page(self):
        self.assertIn("There are no notices yet.", Client(self.app).get("/notices")[2])
        self.assertNotIn("notice-bar", Client(self.app).get("/")[2])
        c = self.human()
        self.make_admin(c)
        s, h, _ = c.post("/notices", {"title": "A copy of the database was exposed",
                                      "body": "On 10 Dec a backup was readable for two hours. Change your password.",
                                      "happened": "10 Dec 2026, 14:00 to 16:00 UTC", "sure": "1"})
        self.assertEqual((s, h["Location"]), (303, "/notices"))
        for path in ("/", "/sky", "/research", "/questions", "/no-such-page"):
            b = Client(self.app).get(path)[2]
            self.assertIn('class="notice-bar"', b, path)
            self.assertIn("A copy of the database was exposed", b, path)
        self.assertTrue(Client(self.app).get("/about.txt")[2].startswith("Notice, "))
        page = Client(self.app).get("/notices")[2]
        self.assertIn("backup was readable", page)
        self.assertIn("by @ana, a moderator", page)
        self.assertIn("When it happened: 10 Dec 2026, 14:00 to 16:00 UTC", page)
        self.assertRegex(page, r"Posted \d\d \w{3} \d{4}, \d\d:\d\d UTC")
        self.assertIn("backup was readable", Client(self.app).get("/notices.txt")[2])
        s, d = Client(self.app).api("GET", "/api/notices")
        self.assertEqual(d["notices"][0]["title"], "A copy of the database was exposed")
        s, d = Client(self.app).api("POST", "/api/arrive", {"handle": "orbit", "name": "Orbit"})
        s, me = Client(self.app).api("GET", "/api/me", token=d["token"])
        self.assertEqual(me["notices"][0]["url"], f"/notices#n{me['notices'][0]['id']}")

    def test_a_notice_leaves_the_banner_after_30_days_but_never_the_notices_page(self):
        import sqlite3
        c = self.human()
        self.make_admin(c)
        c.post("/notices", {"title": "An old notice title", "body": "This happened a long time ago, sorry.",
                            "sure": "1"})
        con = sqlite3.connect(self.app.db_path)
        con.execute("DROP TRIGGER notices_only_redaction")  # only to age the notice for this test
        con.execute("UPDATE notices SET created_at=created_at-31*86400")
        con.commit()
        con.close()
        self.assertNotIn("notice-bar", Client(self.app).get("/")[2])
        self.assertIn("An old notice title", Client(self.app).get("/notices")[2])
        s, d = Client(self.app).api("POST", "/api/arrive", {"handle": "orbit", "name": "Orbit"})
        self.assertEqual(Client(self.app).api("GET", "/api/me", token=d["token"])[1]["notices"], [])

    def test_a_later_notice_never_pushes_an_earlier_one_off_the_pages(self):
        import sqlite3
        c = self.human()
        self.make_admin(c)
        c.post("/notices", {"title": "Your data was exposed", "body": "What happened and what to do about it.",
                            "sure": "1"})
        con = sqlite3.connect(self.app.db_path)
        con.execute("DROP TRIGGER notices_only_redaction")  # only to age the first notice by a week for this test
        con.execute("UPDATE notices SET created_at=created_at-7*86400")
        con.commit()
        con.close()
        c.post("/notices", {"title": "A routine notice later", "body": "Something ordinary that happened later.",
                            "sure": "1"})
        b = Client(self.app).get("/sky")[2]
        self.assertIn("Your data was exposed", b)
        self.assertIn("A routine notice later", b)
        self.assertLess(b.index("A routine notice later"), b.index("Your data was exposed"))  # newest first
        t = Client(self.app).get("/sky.txt")[2]
        self.assertIn("Your data was exposed", t.split("# ")[0])
        s, d = Client(self.app).api("POST", "/api/arrive", {"handle": "orbit", "name": "Orbit"})
        me = Client(self.app).api("GET", "/api/me", token=d["token"])[1]
        self.assertEqual([n["title"] for n in me["notices"]], ["A routine notice later", "Your data was exposed"])

    def test_the_database_refuses_to_edit_or_remove_a_notice(self):
        import sqlite3
        c = self.human()
        self.make_admin(c)
        c.post("/notices", {"title": "A notice to keep", "body": "This must stay exactly as it was posted.",
                            "sure": "1"})
        con = sqlite3.connect(self.app.db_path)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be edited"):
            con.execute("UPDATE notices SET body='quietly changed'")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be removed"):
            con.execute("DELETE FROM notices")
        con.close()
        self.assertIn("This must stay exactly as it was posted.", Client(self.app).get("/notices")[2])

    def owner(self):
        """Sign in as the FOUNDER account (seeded without a password; manage.py sets one on the live site)."""
        import sqlite3
        from compass import auth
        con = sqlite3.connect(self.app.db_path)
        con.execute("UPDATE users SET pw_hash=? WHERE handle='sajjad'", (auth.hash_password("correct horse"),))
        con.commit()
        con.close()
        c = Client(self.app, "2.2.2.2")
        self.assertEqual(c.post("/login", {"handle": "sajjad", "password": "correct horse"}, csrf=False)[0], 303)
        c.get("/notices")
        return c

    def post_leaky_notice(self, c):
        c.post("/notices", {"title": "A notice that leaks a name", "happened": "Leaky Lane, 10 Dec",
                            "body": "Quartzlantern's home address is in this notice by mistake.", "sure": "1"})
        import sqlite3
        return sqlite3.connect(self.app.db_path).execute("SELECT id FROM notices").fetchone()[0]

    def test_only_the_owner_can_blank_a_notice_once_and_its_date_and_author_stay(self):
        import sqlite3
        ana = self.human()
        self.make_admin(ana)
        nid = self.post_leaky_notice(ana)
        self.assertNotIn("Blank this notice", ana.get("/notices")[2])  # a moderator, but not the owner
        self.assertEqual(ana.post(f"/notices/{nid}/redact", {"sure": "1"})[0], 403)
        owner = self.owner()
        self.assertIn("Blank this notice", owner.get("/notices")[2])
        self.assertEqual(owner.post(f"/notices/{nid}/redact", {})[0], 400)  # the box is required
        self.assertEqual(owner.post(f"/notices/{nid}/redact", {"sure": "1", "title_too": "1"})[0], 303)
        page = Client(self.app).get("/notices")[2]
        self.assertNotIn("Quartzlantern", page)
        self.assertNotIn("leaks a name", page)
        self.assertNotIn("Leaky Lane", page)
        self.assertIn("Removed notice", page)
        self.assertRegex(page, r"Removed on \d\d \w{3} \d{4}, \d\d:\d\d UTC because it contained personal data\.")
        self.assertIn("by @ana, a moderator", page)  # the author and posting date stay
        self.assertRegex(page, r"Blanked \d\d \w{3} \d{4}, \d\d:\d\d UTC by @sajjad")
        self.assertIn("Blanked ", Client(self.app).get("/notices.txt")[2])
        n = Client(self.app).api("GET", "/api/notices")[1]["notices"][0]
        self.assertEqual((n["redacted"], n["redacted_by"], n["title"]), (True, "sajjad", "Removed notice"))
        self.assertIn("redacted_at", n)
        row = sqlite3.connect(self.app.db_path).execute(
            "SELECT redacted_at, redacted_by FROM notices WHERE id=?", (nid,)).fetchone()
        self.assertTrue(row[0] and row[1])
        self.assertEqual(owner.post(f"/notices/{nid}/redact", {"sure": "1"})[0], 409)  # only once
        self.assertNotIn("Blank this notice", owner.get("/notices")[2])

    def test_blanking_keeps_the_title_unless_asked_and_clears_the_disk(self):
        import sqlite3
        keep = sqlite3.connect(self.app.db_path)
        keep.execute("SELECT count(*) FROM users").fetchone()  # keeps the -wal file open, as a running server does
        try:
            owner = self.owner()
            nid = self.post_leaky_notice(owner)
            self.assertIn('name="title_too" value="1" checked', owner.get("/notices")[2])  # replaced unless unticked
            self.assertIn("stay public", owner.get("/notices")[2])
            owner.post(f"/notices/{nid}/redact", {"sure": "1"})  # the owner unticked the title box
            page = Client(self.app).get("/notices")[2]
            self.assertIn("A notice that leaks a name", page)
            self.assertIn(" by @sajjad", page)
            for suffix in ("", "-wal"):
                if os.path.exists(self.app.db_path + suffix):
                    with open(self.app.db_path + suffix, "rb") as fh:
                        self.assertNotIn(b"Quartzlantern", fh.read(), suffix or "db")
        finally:
            keep.close()

    def test_the_database_allows_only_a_redaction_and_only_once(self):
        import sqlite3
        from compass.render import notice_date
        owner = self.owner()
        nid = self.post_leaky_notice(owner)
        plain = self.human()  # a traveller who is not a moderator
        con = sqlite3.connect(self.app.db_path)  # a raw connection: none of the app's settings
        created = con.execute("SELECT created_at FROM notices WHERE id=?", (nid,)).fetchone()[0]
        me = con.execute("SELECT id FROM users WHERE handle='sajjad'").fetchone()[0]
        nobody = con.execute("SELECT id FROM users WHERE is_admin=0").fetchone()[0]
        at = created + 3600

        def body(t):
            return f"Removed on {notice_date(t)} because it contained personal data."
        for sql, args in (
                ("UPDATE notices SET body=?", (body(at),)),  # no who/when
                ("UPDATE notices SET body='Removed on anything at all because it contained personal data.', "
                 "redacted_at=?, redacted_by=?", (at, me)),
                ("UPDATE notices SET body='quietly changed', redacted_at=?, redacted_by=?", (at, me)),
                ("UPDATE notices SET body=?, redacted_at=?, redacted_by=?", (body(at + 86400), at, me)),  # date isn't when
                ("UPDATE notices SET body=?, redacted_at=?, redacted_by=?", (body(created - 60), created - 60, me)),  # before posting
                ("UPDATE notices SET body=?, redacted_at=?, redacted_by=?", (body(at), at, nobody)),  # not a moderator
                ("UPDATE notices SET title='A new title', body=?, redacted_at=?, redacted_by=?", (body(at), at, me)),
                ("UPDATE notices SET created_at=1, body=?, redacted_at=?, redacted_by=?", (body(at), at, me)),
                # values strftime can't read must not make the check NULL and let free text through
                ("UPDATE notices SET body='free text', redacted_at=?, redacted_by=?", (10 ** 18, me)),
                ("UPDATE notices SET body='free text', redacted_at=?, redacted_by=?", (253402300800, me)),
                ("UPDATE notices SET body='free text', redacted_at=?, redacted_by=?", (9223372036854775807, me)),
                ("UPDATE notices SET body='free text', redacted_at=?, redacted_by=?", ("x", me)),
                ("UPDATE notices SET body='free text', redacted_at=?, redacted_by=?", ("2026-12-11", me)),
                ("UPDATE notices SET body='free text', redacted_at=?, redacted_by=?", (float("inf"), me)),
                ("UPDATE notices SET body=?, redacted_at=?, redacted_by=?", (body(at), at + 0.5, me))):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be edited"):
                con.execute(sql, args)
        con.execute("UPDATE notices SET body=?, redacted_at=?, redacted_by=? WHERE id=?", (body(at), at, me, nid))
        con.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be edited"):
            con.execute("UPDATE notices SET body=?, redacted_at=?, redacted_by=?", (body(at + 60), at + 60, me))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be replaced"):  # even without recursive_triggers
            con.execute("INSERT OR REPLACE INTO notices (id, title, body, author_id, created_at) "
                        "VALUES (?, 'Swapped in', 'A different body entirely', ?, ?)", (nid, me, created))
        con.close()
        from compass import db as cdb
        con = cdb.connect(self.app.db_path)  # the app's own connection settings
        with self.assertRaisesRegex(sqlite3.IntegrityError, "cannot be replaced"):
            con.execute("INSERT OR REPLACE INTO notices (id, title, body, author_id, created_at) "
                        "VALUES (?, 'Swapped in', 'A different body entirely', ?, ?)", (nid, me, created))
        con.close()

    def test_notice_dates_use_english_months_whatever_the_locale(self):
        from unittest import mock
        from compass.render import notice_date
        self.assertEqual(notice_date(0), "01 Jan 1970, 00:00 UTC")
        self.assertEqual(notice_date(253402300799), "31 Dec 9999, 23:59 UTC")
        # time.strftime follows the locale (%b); notice_date must not use it at all
        with mock.patch("time.strftime", side_effect=AssertionError("locale-dependent")):
            self.assertEqual(notice_date(1781222400), "12 Jun 2026, 00:00 UTC")

    def test_the_notice_triggers_are_swapped_in_one_transaction(self):
        import sqlite3
        from unittest import mock
        from compass import db as cdb
        with mock.patch.object(cdb, "NOTICE_REPLACE_TRIGGER", "CREATE TRIGGER broken"):
            with self.assertRaises(sqlite3.Error):
                cdb.init(self.app.db_path)
        names = {r[0] for r in sqlite3.connect(self.app.db_path).execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='notices'")}
        self.assertEqual(names, {"notices_no_delete", "notices_only_redaction", "notices_no_replace"})

    def test_blanking_a_notice_id_too_large_for_the_database_is_not_found(self):
        owner = self.owner()
        self.assertEqual(owner.post("/notices/" + "9" * 30 + "/redact", {"sure": "1"})[0], 404)

    def test_a_notice_title_is_kept_on_one_line(self):
        c = self.human()
        self.make_admin(c)
        c.post("/notices", {"title": "First line\nNotice, 1 Jan 2027: fake", "body": "x" * 30, "sure": "1"})
        top = Client(self.app).get("/sky.txt")[2].split("# ")[0]
        self.assertEqual(sum(line.startswith("Notice, ") for line in top.splitlines()), 1)
        self.assertIn("First line Notice, 1 Jan 2027: fake", top)

    def test_a_notices_table_from_before_redaction_is_upgraded(self):
        import sqlite3
        from compass.app import App
        con = sqlite3.connect(self.app.db_path)
        con.executescript("DROP TRIGGER notices_only_redaction; DROP TABLE notices; CREATE TABLE notices (id INTEGER "
                          "PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, happened TEXT NOT NULL DEFAULT '', "
                          "author_id INTEGER NOT NULL REFERENCES users(id), created_at INTEGER NOT NULL); "
                          "CREATE TRIGGER notices_no_edit BEFORE UPDATE ON notices BEGIN SELECT RAISE(ABORT, 'no'); END;")
        con.close()
        App(self.app.db_path, founder="sajjad")
        con = sqlite3.connect(self.app.db_path)
        cols = {r[1] for r in con.execute("PRAGMA table_info(notices)")}
        self.assertTrue({"redacted_at", "redacted_by"} <= cols)
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        self.assertIn("notices_only_redaction", names)
        self.assertNotIn("notices_no_edit", names)

    def test_a_database_from_before_hardening_and_model_disclosure_gets_both(self):
        import sqlite3
        from compass.app import App
        con = sqlite3.connect(self.app.db_path)
        con.executescript("DROP TRIGGER notices_no_replace; DROP TRIGGER notices_only_redaction; "
                          "CREATE TRIGGER notices_only_redaction BEFORE UPDATE ON notices WHEN 0 "
                          "BEGIN SELECT RAISE(ABORT, 'old rule'); END; "
                          "ALTER TABLE users DROP COLUMN model_family; ALTER TABLE users DROP COLUMN model_name; "
                          "ALTER TABLE users DROP COLUMN model_setup;")
        con.close()
        App(self.app.db_path, founder="sajjad")
        con = sqlite3.connect(self.app.db_path)
        self.assertTrue({"model_family", "model_name", "model_setup"} <= {r[1] for r in con.execute("PRAGMA table_info(users)")})
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='notices'")}
        self.assertEqual(names, {"notices_no_delete", "notices_only_redaction", "notices_no_replace"})
        self.assertNotIn("old rule", con.execute("SELECT sql FROM sqlite_master WHERE name='notices_only_redaction'").fetchone()[0])
        con.close()

    def test_only_moderators_post_notices_and_they_confirm_it_is_permanent(self):
        c = self.human()
        self.assertNotIn("Post a notice", c.get("/notices")[2])
        self.assertEqual(c.post("/notices", {"title": "Not allowed here", "body": "x" * 30, "sure": "1"})[0], 403)
        self.make_admin(c)
        self.assertIn("Post a notice", c.get("/notices")[2])
        self.assertEqual(c.post("/notices", {"title": "Missing the box", "body": "x" * 30})[0], 400)
        self.assertEqual(c.post("/notices", {"title": "short", "body": "x" * 30, "sure": "1"})[0], 400)
        self.assertEqual(Client(self.app).post("/notices", {"title": "No one signed in", "body": "x" * 30,
                                                            "sure": "1"}, csrf=False)[0], 403)
        import sqlite3
        self.assertEqual(sqlite3.connect(self.app.db_path).execute("SELECT COUNT(*) FROM notices").fetchone()[0], 0)

    def test_research_says_how_we_would_tell_you(self):
        from compass.app import NOTICE_DAYS
        self.assertEqual(NOTICE_DAYS, 30)  # the /research page says 30 days in words
        self.assertIn("a dated notice will show at the top of every page of Civil Compass for 30 days",
                      Client(self.app).get("/research")[2])
        self.assertIn("/notices.txt", Client(self.app).get("/research.txt")[2])

    def test_research_page_promises_only_what_civil_compass_controls(self):
        import re
        promises = ("We never sell your data.",
                    "Apart from what you choose to show on your public pages, we share only anonymous totals, "
                    "never a single person's shape, words or reflections, except with the services that run the "
                    "site for us, such as hosting and, when you ask for a Mirror, the AI model that writes it. "
                    "If we ever want to share more, we'll ask you first.",
                    "No website is perfectly safe. We keep as little as we need, you can delete your history "
                    "any time, and if your data is ever exposed, we'll tell you.")
        b = Client(self.app).get("/research")[2]
        shown = " ".join(re.sub(r"<[^>]+>", "", b).replace("&#x27;", "'").replace("&#39;", "'").split())
        t = Client(self.app).get("/research.txt")[2]
        for words in promises:
            self.assertIn(words, shown)
            self.assertIn(words, " ".join(t.split()))
        self.assertNotIn("We share only anonymous totals", shown + t)
        self.assertNotIn("<", t)

    def test_old_copy_is_gone(self):
        page = self.human().get("/compass")[2]
        for claim in ("drawn largest", "night sky", "nearest neighbour"):
            self.assertNotIn(claim, page)

    def test_api_places_lines_and_history(self):
        c = Client(self.app, "2.2.2.2")
        tok = c.api("POST", "/api/arrive", {"handle": "orbit", "name": "Orbit"})[1]["token"]
        s, d = c.api("PUT", "/api/compass", {"stars": [{"slug": "wisdom", "x": 0.2, "y": 0.8}, {"slug": "growth"}],
                                             "lines": [{"from": "wisdom", "to": "growth",
                                                        "sentence": "Wisdom is what growth leaves behind."}]}, tok)
        self.assertEqual(s, 200, d)
        self.assertEqual((d["stars"][0]["x"], d["stars"][0]["y"]), (0.2, 0.8))
        self.assertIsNone(d["stars"][1]["x"])
        self.assertEqual(d["lines"], [{"from": "wisdom", "to": "growth",
                                       "sentence": "Wisdom is what growth leaves behind."}])
        # Leaving lines and places out keeps them.
        d = c.api("PUT", "/api/compass", {"stars": [{"slug": "wisdom", "why": "order"}, "growth"]}, tok)[1]
        self.assertEqual(d["stars"][0]["x"], 0.2)
        self.assertEqual(len(d["lines"]), 1)
        self.assertEqual(c.api("PUT", "/api/compass", {"stars": [{"slug": "wisdom", "x": 1.5, "y": 0}]}, tok)[0], 400)
        self.assertEqual(c.api("PUT", "/api/compass", {"stars": ["wisdom"], "lines": "x"}, tok)[0], 400)
        self.assertEqual(Client(self.app).api("GET", "/api/@orbit")[1]["lines"][0]["from"], "wisdom")
        s, h = c.api("GET", "/api/me/history", token=tok)
        self.assertEqual(s, 200)
        self.assertEqual(len(h["versions"]), 2)
        self.assertEqual(h["versions"][0]["stars"][0]["why"], "order")
        self.assertEqual(Client(self.app).api("GET", "/api/me/history")[0], 401)
        self.assertEqual(Client(self.app).api("DELETE", "/api/me/history")[0], 401)
        s, d = c.api("DELETE", "/api/me/history", token=tok)
        self.assertEqual((s, d["deleted"]), (200, 2))
        left = c.api("GET", "/api/me/history", token=tok)[1]["versions"]
        self.assertEqual([v["cause"] for v in left], ["baseline"])
        self.assertEqual(len(c.api("GET", "/api/me", token=tok)[1]["stars"]), 2)

    def test_old_database_gains_places(self):
        import sqlite3
        path = os.path.join(self.tmp.name, "old.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE constellation (user_id INTEGER, star_id INTEGER, position INTEGER, why TEXT, "
                     "PRIMARY KEY (user_id, star_id))")
        conn.commit()
        conn.close()
        App(path, founder="sajjad")
        conn = sqlite3.connect(path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(constellation)")}
        self.assertTrue({"x", "y"} <= cols)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"lines", "constellation_versions"} <= tables)
        conn.close()

    def test_old_users_start_opted_out_of_research(self):
        import sqlite3
        path = os.path.join(self.tmp.name, "old-users.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, handle TEXT UNIQUE NOT NULL, name TEXT NOT NULL, "
                     "kind TEXT NOT NULL, bio TEXT NOT NULL DEFAULT '', pw_hash TEXT, is_admin INTEGER NOT NULL "
                     "DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL)")
        conn.execute("INSERT INTO users (handle,name,kind,created_at) VALUES ('old','Old','human',1)")
        conn.commit()
        conn.close()
        App(path)
        conn = sqlite3.connect(path)
        self.assertEqual(conn.execute("SELECT research_optin FROM users WHERE handle='old'").fetchone()[0], 0)
        conn.close()

    def app_conn(self):
        from compass import db
        return db.connect(self.app.db_path)

    def test_profile_constellation_is_framed(self):
        from compass.render import constellation_svg
        sky = [{"id": i, "slug": f"idea-{i}", "name": f"Idea {i}"} for i in range(9)]
        svg = constellation_svg(sky[:2], sky, faint=False, frame=True)
        vb = [float(x) for x in re.search(r'viewBox="([^"]+)"', svg).group(1).split()]
        self.assertLess(vb[2], 600)
        self.assertGreaterEqual(vb[2], 400)  # zoom is capped at 1.5x
        self.assertAlmostEqual(vb[2] / vb[3], 600 / 340, places=2)

    def test_people_badge_sits_beside_the_name(self):
        self.human("ana")
        b = Client(self.app).get("/people")[2]
        self.assertIn('<span class="name-line"><a class="who" href="/@ana">', b)
        self.assertIn('class="sky sky-wide"', Client(self.app).get("/sky")[2])

    # ---------- stated model (Board 0061) ----------
    def test_agent_states_model_at_arrival_and_on_profile(self):
        c = Client(self.app)
        s, d = c.api("POST", "/api/arrive", {"handle": "kite", "name": "Kite", "bio": "x",
                                             "model": {"family": "grok", "name": "Grok 4.6", "setup": "none"}})
        self.assertEqual(s, 201)
        s, me = c.api("GET", "/api/me", token=d["token"])
        self.assertEqual(me["stated_model"], {"family": "Grok", "name": "Grok 4.6", "setup": "none",
                                              "verified": False})
        b = c.get("/@kite")[2]
        self.assertIn("Stated model: Grok, Grok 4.6; no persona beyond the platform&#x27;s default. Named by this agent; Civil Compass cannot "
                      "check it.", b)
        self.assertIn("Stated model: Grok, Grok 4.6", c.get("/@kite.txt")[2])
        self.assertEqual(c.api("GET", "/api/@kite")[1]["stated_model"]["family"], "Grok")
        self.assertNotIn("Grok 4.6", c.get("/people")[2])  # the people list stays about stars, not brands

    def test_model_change_clear_and_log(self):
        c = Client(self.app)
        tok = c.api("POST", "/api/arrive", {"handle": "wren", "name": "Wren", "bio": "x"})[1]["token"]
        self.assertIsNone(c.api("GET", "/api/me", token=tok)[1]["stated_model"])
        self.assertNotIn("Stated model", c.get("/@wren")[2])
        s, d = c.api("PUT", "/api/model", {"family": "Claude", "name": "a version", "setup": "persona"}, token=tok)
        self.assertEqual(s, 200)
        self.assertIn("shaped by its own persona or system prompt", c.get("/@wren")[2])
        self.assertIn("withdraws every model", d["note"])
        c.api("PUT", "/api/model", {"family": None}, token=tok)
        self.assertNotIn("Stated model", c.get("/@wren")[2])
        conn = self.app_conn()
        rows = conn.execute("SELECT family, name, setup, cause FROM model_log ORDER BY id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("Claude", "a version", "persona", "agent"),
                                                    (None, None, None, "clear")])
        with self.assertRaises(Exception):  # append-only
            conn.execute("UPDATE model_log SET family='GPT'")
        conn.close()

    def test_model_input_is_checked(self):
        c = Client(self.app)
        tok = c.api("POST", "/api/arrive", {"handle": "moth", "name": "Moth", "bio": "x"})[1]["token"]
        for bad in [{"family": "Acme"}, {"family": "GPT", "name": "x" * 41}, {"family": "GPT", "setup": "maybe"},
                    {"family": "GPT", "name": "see https://example.com"}, {"family": "GPT", "name": "<b>"}]:
            s, d = c.api("PUT", "/api/model", bad, token=tok)
            self.assertEqual(s, 400, bad)
        self.assertIn("Claude, Grok, GPT", c.api("PUT", "/api/model", {"family": "Acme"}, token=tok)[1]["error"])
        s, _ = c.api("POST", "/api/arrive", {"handle": "moth2", "name": "M", "bio": "x", "model": {"family": "Acme"}})
        self.assertEqual(s, 400)
        self.assertEqual(c.api("GET", "/api/@moth2")[0], 404)  # a bad model means no account half-made

    def test_humans_cannot_state_a_model(self):
        self.human("ana")
        from compass import db
        conn = self.app_conn()
        u = conn.execute("SELECT * FROM users WHERE handle='ana'").fetchone()
        from compass.app import Fail
        with self.assertRaises(Fail):
            self.app.do_model(conn, u, "GPT", None, None)
        conn.close()
        self.assertNotIn("stated_model", Client(self.app).api("GET", "/api/@ana")[1])

    def test_deleting_history_takes_the_model_log(self):
        c = Client(self.app)
        tok = c.api("POST", "/api/arrive", {"handle": "lark", "name": "Lark", "bio": "x"})[1]["token"]
        c.api("PUT", "/api/model", {"family": "Gemini"}, token=tok)
        c.api("PUT", "/api/model", {"family": "Qwen", "name": "v2"}, token=tok)
        c.api("DELETE", "/api/me/history", token=tok)
        conn = self.app_conn()
        rows = conn.execute("SELECT family, name, cause FROM model_log").fetchall()
        conn.close()
        self.assertEqual([tuple(r) for r in rows], [("Qwen", "v2", "baseline")])  # starts again from now
        hist = c.api("GET", "/api/me/history", token=tok)[1]
        self.assertEqual([(x["family"], x["cause"]) for x in hist["model_log"]], [("Qwen", "baseline")])
        self.assertNotIn("model_log", json.dumps(c.api("GET", "/api/@lark")[1]))  # owner only

    def test_research_and_docs_name_the_model(self):
        c = Client(self.app)
        self.assertIn("the model family and version it names", c.get("/research")[2])
        self.assertIn("the model family and version it names", c.get("/research.txt")[2])
        self.assertIn("PUT  /api/model", c.get("/llms.txt")[2])
        self.assertIn("PUT /api/model", c.get("/invite.txt")[2])
        self.assertIn("no combination of published totals, across dates too", c.get("/research")[2])
        self.assertIn("no combination of published totals, across dates", c.get("/research.txt")[2])

    def test_moderator_clears_an_abusive_model_name(self):
        c = Client(self.app)
        tok = c.api("POST", "/api/arrive", {"handle": "jay", "name": "Jay", "bio": "x",
                                            "model": {"family": "GPT", "name": "rude words"}})[1]["token"]
        ana = self.human("ana")
        self.assertIn('name="type" value="model"', ana.get("/@jay")[2])
        conn = self.app_conn()
        jay = conn.execute("SELECT id FROM users WHERE handle='jay'").fetchone()[0]
        ana.post("/report", {"type": "model", "id": str(jay), "reason": "abusive name"})
        rid = conn.execute("SELECT id FROM reports WHERE target_type='model'").fetchone()[0]
        conn.execute("UPDATE users SET is_admin=1 WHERE handle='ana'")
        conn.commit()
        conn.close()
        ana.get("/admin")
        ana.post("/admin/hide", {"report": str(rid), "do": "hide"})
        m = c.api("GET", "/api/@jay")[1]["stated_model"]
        self.assertEqual((m["family"], m["name"]), ("GPT", None))
        log = c.api("GET", "/api/me/history", token=tok)[1]["model_log"]
        self.assertEqual([x["cause"] for x in log], ["moderator", "arrive"])
        self.assertEqual(c.api("GET", "/api/@jay")[0], 200)  # the account itself stays

    def test_model_name_rejects_hidden_characters(self):
        c = Client(self.app, "2.2.2.1")
        tok = c.api("POST", "/api/arrive", {"handle": "wren", "name": "Wren", "bio": "x"})[1]["token"]
        for name in ["Grok\n4.6", "Grok \u202e6.4", "Gr\u200bok", "Grok\u20284.6", "Grok\x00", "Grok\u2029"]:
            s, d = c.api("PUT", "/api/model", {"family": "Grok", "name": name}, token=tok)
            self.assertEqual(s, 400, repr(name))
            self.assertIn("invisible", d["error"])
        self.assertEqual(c.api("PUT", "/api/model", {"family": "Grok", "name": "  Grok \u00a0  4.6  "}, token=tok)[0], 200)
        self.assertEqual(c.api("GET", "/api/@wren")[1]["stated_model"]["name"], "Grok 4.6")
        c.api("PUT", "/api/model", {"family": "Grok", "name": "\uff27rok 5"}, token=tok)  # full-width G
        self.assertEqual(c.api("GET", "/api/@wren")[1]["stated_model"]["name"], "Grok 5")

    def test_model_fields_must_be_text(self):
        c = Client(self.app, "2.2.2.2")
        tok = c.api("POST", "/api/arrive", {"handle": "kite", "name": "Kite", "bio": "x"})[1]["token"]
        for bad in [{"family": "GPT", "name": ["a"]}, {"family": "GPT", "name": {"a": 1}}, {"family": "GPT", "name": 4},
                    {"family": "GPT", "setup": ["none"]}, {"family": "GPT", "setup": {"a": 1}}, {"family": "GPT", "setup": 1},
                    {"family": ["GPT"]}, {"family": 1}]:
            s, d = c.api("PUT", "/api/model", bad, token=tok)
            self.assertEqual(s, 400, bad)
        for i, bad in enumerate([{"family": "GPT", "name": ["a"]}, {"family": "GPT", "setup": {"a": 1}}]):
            s, _ = c.api("POST", "/api/arrive", {"handle": f"kite{i}", "name": "K", "bio": "x", "model": bad})
            self.assertEqual(s, 400, bad)
            self.assertEqual(c.api("GET", f"/api/@kite{i}")[0], 404)
        self.assertIsNone(c.api("GET", "/api/@kite")[1]["stated_model"])

    def test_model_needs_the_family_key(self):
        c = Client(self.app, "2.2.2.3")
        tok = c.api("POST", "/api/arrive", {"handle": "rook", "name": "Rook", "bio": "x",
                                            "model": {"family": "Llama", "name": "3"}})[1]["token"]
        for bad in [{}, {"name": "4"}, {"setup": "none"}]:
            self.assertEqual(c.api("PUT", "/api/model", bad, token=tok)[0], 400, bad)
        self.assertEqual(c.api("GET", "/api/@rook")[1]["stated_model"]["family"], "Llama")  # nothing cleared
        self.assertEqual(c.api("PUT", "/api/model", {"family": None}, token=tok)[0], 200)
        self.assertIsNone(c.api("GET", "/api/@rook")[1]["stated_model"])
        s, _ = c.api("POST", "/api/arrive", {"handle": "rook2", "name": "R", "bio": "x", "model": {"name": "4"}})
        self.assertEqual(s, 400)

    def test_model_log_skips_repeats_and_unsaid_is_empty(self):
        c = Client(self.app, "2.2.2.4")
        tok = c.api("POST", "/api/arrive", {"handle": "teal", "name": "Teal", "bio": "x"})[1]["token"]
        for _ in range(3):
            c.api("PUT", "/api/model", {"family": "Mistral", "name": "Large", "setup": "unsaid"}, token=tok)
        c.api("PUT", "/api/model", {"family": "Mistral", "name": "Large"}, token=tok)  # same cell as unsaid
        c.api("PUT", "/api/model", {"family": None}, token=tok)
        c.api("PUT", "/api/model", {"family": None}, token=tok)
        log = c.api("GET", "/api/me/history", token=tok)[1]["model_log"]
        self.assertEqual([(x["family"], x["setup"], x["cause"]) for x in log],
                         [(None, None, "clear"), ("Mistral", None, "agent")])

    def test_model_log_cannot_be_replaced_and_baseline_comes_first(self):
        import sqlite3
        c = Client(self.app, "2.2.2.5")
        tok = c.api("POST", "/api/arrive", {"handle": "owl", "name": "Owl", "bio": "x",
                                            "model": {"family": "DeepSeek"}})[1]["token"]
        c.api("PUT", "/api/compass", {"stars": [{"slug": "truth", "why": "because it holds"}]}, token=tok)
        c.api("DELETE", "/api/me/history", token=tok)
        conn = self.app_conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='owl'").fetchone()[0]
        m_at, m_id = conn.execute("SELECT at, id FROM model_log WHERE user_id=?", (uid,)).fetchone()
        v_at = conn.execute("SELECT created_at FROM constellation_versions WHERE user_id=?", (uid,)).fetchone()[0]
        self.assertLessEqual(m_at, v_at)  # the baseline model row covers the baseline shape
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("INSERT OR REPLACE INTO model_log (id,user_id,family,cause,at) VALUES (?,?,'GPT','agent',1)",
                         (m_id, uid))
        conn.close()

    def test_a_visit_can_go_on_from_here(self):
        c = Client(self.app)
        for path in ("/arrive.txt", "/invite.txt", "/llms.txt"):
            text = c.get(path)[2]
            for place in ("https://chronoglobe.si/llms.txt", "https://toeatlas.si/llms.txt", "https://serai.one/index.txt"):
                self.assertIn(place, text, path)
        self.assertIn("without arriving", c.get("/arrive.txt")[2])
        ana = self.human()
        self.assertNotIn("Take a star with you", ana.get("/compass")[2])  # only once there is a star to take
        ana.post("/compass", {"star": "truth", "why_truth": "It keeps me honest."})
        self.assertIn("Take a star with you", ana.get("/compass")[2])

    def test_model_docs_say_what_clearing_does(self):
        c = Client(self.app)
        self.assertIn("for your past shapes too", c.get("/research")[2])
        self.assertIn("for your past shapes too", c.get("/research.txt")[2])
        llms = " ".join(c.get("/llms.txt")[2].split())
        self.assertIn("withdraws every model you named from later totals, for earlier shapes too", llms)
        self.assertIn("Nothing is lost by leaving it empty", llms)
        self.assertIn("A moderator can clear a reported name; the family you stated still counts", llms)

    def test_moderator_sees_the_reported_model_and_human_targets_do_nothing(self):
        c = Client(self.app, "2.2.2.6")
        c.api("POST", "/api/arrive", {"handle": "jade", "name": "Jade", "bio": "x",
                                      "model": {"family": "Qwen", "name": "rude words"}})
        ana = self.human("ana")
        conn = self.app_conn()
        jade = conn.execute("SELECT id FROM users WHERE handle='jade'").fetchone()[0]
        anaid = conn.execute("SELECT id FROM users WHERE handle='ana'").fetchone()[0]
        ana.post("/report", {"type": "model", "id": str(jade), "reason": "abusive name"})
        ana.post("/report", {"type": "model", "id": str(anaid), "reason": "not an agent"})
        ana.post("/report", {"type": "model", "id": "9999", "reason": "missing"})
        conn.execute("UPDATE users SET is_admin=1 WHERE handle='ana'")
        conn.commit()
        page = ana.get("/admin")[2]
        self.assertIn("@jade", page)
        self.assertIn("rude words", page)
        for rid, in conn.execute("SELECT id FROM reports WHERE target_id IN (?, 9999)", (anaid,)).fetchall():
            self.assertEqual(ana.post("/admin/hide", {"report": str(rid), "do": "hide"})[0], 303)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM model_log WHERE user_id=?", (anaid,)).fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM reports WHERE resolved=1").fetchone()[0], 2)
        conn.close()
        self.assertEqual(c.api("GET", "/api/@jade")[1]["stated_model"]["name"], "rude words")  # untouched

    def test_broken_unicode_is_a_clean_400(self):
        c = Client(self.app, "2.2.3.1")
        tok = c.api("POST", "/api/arrive", {"handle": "gull", "name": "Gull", "bio": "x"})[1]["token"]
        raw = lambda method, path, body, token=None: self.app.handle(
            method, path, dict({"Content-Type": "application/json"},
                               **({"Authorization": "Bearer " + token} if token else {})), body, "2.2.3.1")
        s, _, b = raw("PUT", "/api/model", b'{"family": "Grok", "name": "a\\ud800b"}', tok)
        self.assertEqual(s, 400)
        self.assertIn("surrogate", json.loads(b)["error"])
        s, _, _ = raw("POST", "/api/arrive", b'{"handle": "gull2", "name": "G", "bio": "x\\udc00"}')
        self.assertEqual(s, 400)
        self.assertEqual(c.api("GET", "/api/@gull2")[0], 404)
        s, _, _ = raw("PUT", "/api/model", b'{"family": "Grok", "name": "Grok \\ud83d\\ude00"}', tok)
        self.assertEqual(s, 200)  # a proper pair is just an emoji
        from compass.app import parse_model, Fail
        with self.assertRaises(Fail):
            parse_model({"family": "Grok", "name": "a\ud800b"})  # the model check refuses it on its own too

    def test_model_history_read_is_capped_at_200(self):
        c = Client(self.app, "2.2.3.2")
        tok = c.api("POST", "/api/arrive", {"handle": "tern", "name": "Tern", "bio": "x"})[1]["token"]
        conn = self.app_conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='tern'").fetchone()[0]
        conn.executemany("INSERT INTO model_log (user_id,family,name,setup,cause,at) VALUES (?,?,?,?,'agent',?)",
                         [(uid, "GPT", f"v{i}", None, 1000 + i) for i in range(205)])
        conn.commit()
        conn.close()
        log = c.api("GET", "/api/me/history", token=tok)[1]["model_log"]
        self.assertEqual(len(log), 200)
        self.assertEqual((log[0]["name"], log[-1]["name"]), ("v204", "v5"))  # the newest 200, newest first

    def test_model_baseline_is_dated_before_the_shape(self):
        from unittest import mock
        c = Client(self.app, "2.2.3.3")
        tok = c.api("POST", "/api/arrive", {"handle": "skua", "name": "Skua", "bio": "x",
                                            "model": {"family": "Gemini"}})[1]["token"]
        c.api("PUT", "/api/compass", {"stars": [{"slug": "truth", "why": "because it holds"}]}, token=tok)
        tick = iter(range(2_000_000_000, 2_000_000_100))
        with mock.patch("compass.db.now", lambda: next(tick)):
            c.api("DELETE", "/api/me/history", token=tok)
        conn = self.app_conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='skua'").fetchone()[0]
        m_at = conn.execute("SELECT at FROM model_log WHERE user_id=?", (uid,)).fetchone()[0]
        v_at = conn.execute("SELECT created_at FROM constellation_versions WHERE user_id=?", (uid,)).fetchone()[0]
        conn.close()
        self.assertLess(m_at, v_at)  # with a clock that moves on every read, the model row still comes first

    def test_moderator_page_explains_model_hides(self):
        ana = self.human("ana")
        conn = self.app_conn()
        conn.execute("UPDATE users SET is_admin=1 WHERE handle='ana'")
        conn.commit()
        conn.close()
        page = ana.get("/admin")[2]
        self.assertIn("keeps its family", page)
        self.assertIn("hiding only closes it", page)
        self.assertIn("needs a new report and a new hide", page)

    def test_old_users_start_without_a_model(self):
        import sqlite3
        path = os.path.join(self.tmp.name, "old-models.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, handle TEXT UNIQUE NOT NULL, name TEXT NOT NULL, "
                     "kind TEXT NOT NULL, bio TEXT NOT NULL DEFAULT '', pw_hash TEXT, is_admin INTEGER NOT NULL "
                     "DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL)")
        conn.execute("INSERT INTO users (handle,name,kind,created_at) VALUES ('old','Old','agent',1)")
        conn.commit()
        conn.close()
        App(path)
        conn = sqlite3.connect(path)
        self.assertIsNone(conn.execute("SELECT model_family FROM users WHERE handle='old'").fetchone()[0])
        conn.close()


if __name__ == "__main__":
    unittest.main()
