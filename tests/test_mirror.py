import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compass import db, mirror  # noqa: E402
from compass.app import App  # noqa: E402
from test_app import Client  # noqa: E402

WHYS = {"truth": "I would rather be trusted than liked.",
        "courage": "Fear is the price of saying what I see.",
        "compassion": "Other people's pain is as real as mine."}

GOOD = ('Since you began, your sky has held three stars. For Truth you wrote "I would rather be trusted than '
        'liked." Next to it you placed Courage, and gave as your reason "Fear is the price of saying what I see." '
        'The third star is Compassion, where you wrote "Other people\'s pain is as real as mine." Read together, '
        'two of your reasons speak about what it costs to be honest with others, and one speaks about how other '
        'people feel. You have not drawn lines between them yet, and you have not written on your path. Your '
        'answers to questions are not part of this period. What would a line between Truth and Compassion say, '
        'if you drew one?')


class Fake:
    """Stands in for anthropic.Anthropic. Each create() pops the next planned reply."""

    def __init__(self, replies, tokens_in=3000, tokens_out=800):
        self.replies, self.sent, self.creates = list(replies), [], 0
        self.tokens_in, self.tokens_out = tokens_in, tokens_out
        self.messages = self

    def count_tokens(self, **kw):
        return NS(input_tokens=self.tokens_in)

    def create(self, **kw):
        self.creates += 1
        self.sent.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        stop = "end_turn"
        if isinstance(r, tuple):
            stop, r = r
        return NS(stop_reason=stop, usage=NS(input_tokens=self.tokens_in, output_tokens=self.tokens_out),
                  content=[NS(type="text", text=json.dumps(r))])


def reply(text=GOOD, pause=False, quotes=None):
    return {"pause": pause, "reflection": "" if pause else text,
            "quotes": [] if pause else (quotes if quotes is not None else list(WHYS.values()))}


class Status(Exception):
    status_code = 400


class APITimeoutError(Exception):
    pass


class M(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "c.db")

    def tearDown(self):
        self.tmp.cleanup()

    def app(self, fake=None, cap=10.0):
        cfg = mirror.Config(client=fake, cap_usd=cap, sync=True) if fake else mirror.Config()
        self.cfg = cfg
        return App(self.path, founder="sajjad", mirror_cfg=cfg)

    def traveller(self, app, on=True, handle="zephyrine"):
        c = Client(app)
        tok = c.api("POST", "/api/arrive", {"handle": handle, "name": "Zephyrine Q"})[1]["token"]
        stars = [{"slug": k, "why": v} for k, v in WHYS.items()]
        self.assertEqual(c.api("PUT", "/api/compass", {"stars": stars}, tok)[0], 200)
        if on:
            self.assertEqual(c.api("PUT", "/api/me/mirror", {"on": True}, tok), (200, {"on": True}))
        return c, tok

    def conn(self):
        return db.connect(self.path)

    def spend_rows(self):
        c = self.conn()
        rows = [dict(r) for r in c.execute("SELECT * FROM mirror_spend ORDER BY id")]
        c.close()
        return rows

    def test_without_a_key_nothing_runs(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            app = self.app()
        self.assertFalse(app.mirror.enabled)
        c, tok = self.traveller(app)
        self.assertEqual(mirror.run_due(self.path, app.mirror), {})
        self.assertIsNone(mirror.start_worker(self.path, app.mirror))
        d = c.api("GET", "/api/me/mirror", token=tok)[1]
        self.assertEqual((d["on"], d["running"], d["mirrors"]), (True, False, []))
        self.assertIn("not running", d["next"])
        self.assertEqual(c.api("POST", "/api/me/mirror/now", token=tok)[0], 409)
        self.assertEqual(self.spend_rows(), [])

    def test_key_from_environment_and_unknown_model_stays_off(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "MIRROR_MONTHLY_CAP_USD": "10"}, clear=True):
            cfg = mirror.Config.from_env()
        self.assertTrue(cfg.enabled)
        self.assertEqual((cfg.model, cfg.cap_micro), ("claude-sonnet-5-5", 10_000_000))
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "MIRROR_MODEL": "some-model"}, clear=True):
            self.assertFalse(mirror.Config.from_env().enabled)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "MIRROR_MONTHLY_CAP_USD": "lots"}, clear=True):
            self.assertFalse(mirror.Config.from_env().enabled)

    def test_off_by_default_and_needs_three_reasons(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app, on=False)
        self.assertEqual(mirror.run_due(self.path, app.mirror), {})
        c.api("PUT", "/api/compass", {"stars": [{"slug": "truth", "why": "x"}, {"slug": "courage"}]}, tok)
        c.api("PUT", "/api/me/mirror", {"on": True}, tok)
        self.assertIn("at least 3", c.api("GET", "/api/me/mirror", token=tok)[1]["next"])
        self.assertEqual((mirror.run_due(self.path, app.mirror), fake.creates), ({}, 0))

    def test_writes_a_private_mirror_and_records_the_cost(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        res = mirror.run_due(self.path, app.mirror)
        self.assertEqual(list(res.values()), ["mirror"])
        d = c.api("GET", "/api/me/mirror", token=tok)[1]
        self.assertEqual(len(d["mirrors"]), 1)
        self.assertEqual(d["mirrors"][0]["body"], GOOD)
        sent = json.dumps(fake.sent[0]["messages"])
        self.assertNotIn("zephyrine", sent.lower())
        self.assertIn("I would rather be trusted than liked.", sent)
        self.assertEqual(fake.sent[0]["model"], "claude-sonnet-5-5")
        self.assertEqual(fake.sent[0]["output_config"]["format"]["schema"], mirror.SCHEMA)
        [row] = self.spend_rows()
        self.assertEqual((row["status"], row["microdollars"]), ("settled", 3000 * 2 + 800 * 10))
        # Only the author sees it.
        other, otok = self.traveller(app, handle="other")
        self.assertEqual(other.api("GET", "/api/me/mirror", token=otok)[1]["mirrors"], [])
        self.assertNotIn("Read together", Client(app).get("/@zephyrine")[2])
        self.assertNotIn("Read together", Client(app).get("/@zephyrine.txt")[2])
        s, _, b = Client(app).get("/mirror")
        self.assertEqual(s, 401)

    def test_rests_a_month_then_waits_for_real_change(self):
        fake = Fake([reply(), reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        mirror.run_due(self.path, app.mirror)
        self.assertEqual(mirror.run_due(self.path, app.mirror), {})
        self.assertIn("at most one a month", c.api("GET", "/api/me/mirror", token=tok)[1]["next"])
        self.assertEqual(c.api("POST", "/api/me/mirror/now", token=tok)[0], 409)
        # A month later, with nothing changed, still nothing.
        month = 31 * 86400
        conn = self.conn()
        for table, col in (("users", "mirror_last_at"), ("constellation_versions", "created_at"),
                           ("mirrors", "created_at")):
            conn.execute(f"UPDATE {table} SET {col}={col}-? WHERE {col} IS NOT NULL", (month,))
        conn.commit()
        conn.close()
        self.assertEqual(mirror.run_due(self.path, app.mirror), {})
        self.assertIn("changes a little more", c.api("GET", "/api/me/mirror", token=tok)[1]["next"])
        # A new star with a reason (3) and writing on the path (2) is enough.
        stars = [{"slug": k, "why": v} for k, v in WHYS.items()] + [{"slug": "wisdom", "why": "Order matters."}]
        c.api("PUT", "/api/compass", {"stars": stars}, tok)
        c.api("POST", "/api/path", {"body": "A quiet week of thinking."}, tok)
        self.assertEqual(c.api("POST", "/api/me/mirror/now", token=tok)[1]["outcome"], "mirror")
        self.assertEqual(fake.creates, 2)

    def test_cap_stops_before_any_call(self):
        fake = Fake([reply()])
        app = self.app(fake, cap=0.05)  # worst case: 3500 * 2 + 6000 * 10 = 67,000 micro-dollars
        c, tok = self.traveller(app)
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["cap"])
        self.assertEqual((fake.creates, self.spend_rows()), (0, []))
        self.assertIn("budget", c.api("GET", "/api/me/mirror", token=tok)[1]["next"])

    def test_cap_counts_the_whole_month(self):
        fake = Fake([reply()])
        app = self.app(fake, cap=10.0)
        c, tok = self.traveller(app)
        conn = self.conn()
        conn.execute("INSERT INTO mirror_spend (month,at,model,microdollars,status,outcome) VALUES "
                     "(?,?,?,?,'settled','end_turn')", (mirror.month_key(), db.now(), "claude-sonnet-5-5", 9_950_000))
        conn.execute("INSERT INTO mirror_spend (month,at,model,microdollars,status,outcome) VALUES "
                     "('2000-01',0,'claude-sonnet-5-5',50000000,'settled','end_turn')")
        conn.commit()
        self.assertTrue(mirror.resting(conn, app.mirror))
        conn.close()
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["cap"])
        self.assertEqual(fake.creates, 0)
        # Last month's spending does not count.
        conn = self.conn()
        conn.execute("DELETE FROM mirror_spend WHERE month=?", (mirror.month_key(),))
        conn.commit()
        conn.close()
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["mirror"])

    def test_spending_never_passes_the_cap(self):
        app = self.app(Fake([]), cap=1.0)
        conn = self.conn()
        holds = 0
        while mirror.reserve(conn, app.mirror, 67_000):
            holds += 1
        self.assertEqual(holds, 1_000_000 // 67_000)
        self.assertLessEqual(mirror.spent(conn), 1_000_000)
        conn.close()

    def test_made_up_quote_is_retried_then_dropped(self):
        bad = reply(GOOD.replace("trusted than liked", "loved than feared"))
        fake = Fake([bad, reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["mirror"])
        self.assertEqual((fake.creates, len(self.spend_rows())), (2, 2))
        fake2 = Fake([bad, bad])
        app.mirror._client = fake2
        c2, tok2 = self.traveller(app, handle="second")
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["skipped"])
        self.assertEqual(c2.api("GET", "/api/me/mirror", token=tok2)[1]["mirrors"], [])

    def test_judging_and_advice_are_refused(self):
        self.assertIn("judging", mirror.check(GOOD + " You should add a line.", [], list(WHYS.values()), []))
        self.assertIn("judging", mirror.check(GOOD + " That is real growth.", [], list(WHYS.values()), []))
        self.assertEqual(mirror.check(GOOD, list(WHYS.values()), list(WHYS.values()) + ["Truth", "Courage",
                                                                                         "Compassion"], []), "")
        # A star's own name is not judgment.
        g = GOOD + " Your sky also holds Growth."
        self.assertEqual(mirror.check(g, [], list(WHYS.values()) + ["Truth", "Courage", "Compassion"], ["Growth"]), "")

    def test_pause_shows_a_fixed_note_and_no_analysis(self):
        fake = Fake([reply(pause=True)])
        app = self.app(fake)
        c, tok = self.traveller(app)
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["pause"])
        [m] = c.api("GET", "/api/me/mirror", token=tok)[1]["mirrors"]
        self.assertEqual((m["kind"], m["body"]), ("pause", mirror.PAUSE_NOTE))
        self.assertIn("988", m["body"])

    def test_errors_cost_nothing_or_start_the_rest(self):
        fake = Fake([Status("bad request")])
        app = self.app(fake)
        c, tok = self.traveller(app)
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["free-error"])
        self.assertEqual([(r["microdollars"], r["outcome"]) for r in self.spend_rows()], [(0, "error")])
        conn = self.conn()
        self.assertIsNone(conn.execute("SELECT mirror_last_at FROM users WHERE handle='zephyrine'").fetchone()[0])
        conn.close()
        fake.replies = [APITimeoutError("slow")]
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["error"])
        self.assertEqual(self.spend_rows()[-1]["microdollars"], 3500 * 2 + 6000 * 10)
        self.assertEqual(mirror.run_due(self.path, app.mirror), {})  # resting, so no hourly repeats
        fake.replies = [("refusal", reply())]
        conn = self.conn()
        conn.execute("UPDATE users SET mirror_last_at=NULL")
        conn.commit()
        conn.close()
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["skipped"])

    def test_hidden_writing_is_never_sent(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        c.api("POST", "/api/path", {"body": "Moderated words that were hidden."}, tok)
        c.api("POST", "/api/path", {"body": "A private note I kept."}, tok)
        conn = self.conn()
        conn.execute("UPDATE reflections SET hidden=1 WHERE body LIKE 'Moderated%'")
        conn.commit()
        conn.close()
        mirror.run_due(self.path, app.mirror)
        sent = json.dumps(fake.sent[0]["messages"])
        self.assertNotIn("Moderated words", sent)
        self.assertIn("A private note I kept.", sent)

    def test_star_hidden_after_a_snapshot_is_never_sent(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        stars = [{"slug": k, "why": v} for k, v in WHYS.items()] + [{"slug": "growth", "why": "Words about growth."}]
        lines = [{"from": "truth", "to": "growth", "sentence": "A line that touches the hidden star."},
                 {"from": "truth", "to": "courage", "sentence": "Truth needs courage to be said."}]
        self.assertEqual(c.api("PUT", "/api/compass", {"stars": stars, "lines": lines}, tok)[0], 200)
        conn = self.conn()
        conn.execute("UPDATE stars SET hidden=1 WHERE slug='growth'")  # after the snapshot was saved
        conn.commit()
        conn.close()
        mirror.run_due(self.path, app.mirror)
        sent = json.dumps(fake.sent[0]["messages"])
        for words in ("Words about growth", "touches the hidden star", "Growth"):
            self.assertNotIn(words, sent)
        self.assertIn("Truth needs courage to be said.", sent)

    def test_quotes_must_be_their_own_writing_in_one_piece(self):
        corpus = list(WHYS.values())
        # A question title or a star name is context, not their writing.
        conn_title = "Is it ever right to lie to protect someone?"
        self.assertIn("not in their words", mirror.check(GOOD + f' You answered "{conn_title}"', [], corpus, []))
        self.assertIn("too short", mirror.check(GOOD + ' You chose "Truth".', [], corpus, ["Truth"]))
        # Words stitched from two pieces are refused, though each part is theirs.
        stitched = "I would rather be trusted than liked. Fear is the price"
        self.assertIn("not in their words", mirror.check(GOOD, [stitched], corpus, []))
        self.assertIn("too short", mirror.check(GOOD + ' You wrote "rather be".', [], corpus, []))
        self.assertEqual(mirror.check(GOOD, corpus, corpus, []), "")

    def test_titles_and_star_names_are_not_quotable(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        self.assertEqual(c.api("POST", "/api/q/1/respond", {"body": "My answer, in my own words. " + "z" * 80},
                               tok)[0], 200)
        conn = self.conn()
        title = conn.execute("SELECT title FROM questions WHERE id=1").fetchone()[0]
        _, corpus, _ = mirror.gather(conn, conn.execute("SELECT id FROM users WHERE handle='zephyrine'")
                                     .fetchone()[0], 0)
        conn.close()
        self.assertNotIn(title, corpus)
        self.assertNotIn("Truth", corpus)
        self.assertIn(WHYS["truth"], corpus)
        self.assertTrue(any(x.startswith("My answer, in my own words.") for x in corpus))

    def test_heavy_writing_pauses_before_anything_is_sent(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        c.api("POST", "/api/path", {"body": "Some days I feel there is no reason to live."}, tok)
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["pause"])
        self.assertEqual((fake.creates, self.spend_rows()), (0, []))
        [m] = c.api("GET", "/api/me/mirror", token=tok)[1]["mirrors"]
        self.assertEqual((m["kind"], m["body"]), ("pause", mirror.PAUSE_NOTE))
        self.assertEqual(mirror.run_due(self.path, app.mirror), {})  # the rest starts, so it does not repeat

    def test_no_automatic_retries(self):
        import sys
        import types
        made = {}
        fake_mod = types.SimpleNamespace(Anthropic=lambda **kw: made.update(kw) or object())
        with mock.patch.dict(sys.modules, {"anthropic": fake_mod}):
            mirror.Config(key="k").client()
        self.assertEqual(made["max_retries"], 0)

    def test_promise_names_the_exception_and_mirror_links_it(self):
        app = self.app(Fake([]))
        c = Client(app)
        research = c.get("/research")[2]
        self.assertIn('id="your-data"', research)
        self.assertIn("the AI model that writes it", research)
        self.assertIn("the AI model that writes it", c.get("/research.txt")[2])
        c.post("/signup", {"handle": "ana", "name": "Ana", "password": "correct horse", "rules": "1"}, csrf=False)
        page = c.get("/mirror")[2]
        self.assertIn('href="/research#your-data"', page)
        self.assertIn("titles of the questions you answered", page)
        self.assertIn("to describe, not to judge", page)

    def test_web_pages_and_deleting(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c = Client(app)
        c.post("/signup", {"handle": "ana", "name": "Ana", "password": "correct horse", "rules": "1"}, csrf=False)
        c.get("/compass")
        picks = {"star": list(WHYS), **{f"why_{k}": v for k, v in WHYS.items()}, "bio": ""}
        self.assertEqual(c.post("/compass", picks)[0], 303)
        self.assertIn("Mirror is off", c.get("/compass")[2])
        self.assertIn("sends your own words to Claude (Anthropic)", c.get("/compass")[2])
        c.post("/q/1/respond", {"body": "first " + "f" * 90})
        c.post("/q/1/respond", {"body": "second " + "s" * 90})
        self.assertIn("sends your own words to Claude (Anthropic)", c.get("/q/1")[2])
        s, _, b = c.get("/mirror")
        self.assertIn("Switch Mirror on", b)
        self.assertEqual(c.post("/mirror/on", {"on": "1"})[0], 303)
        s, _, b = c.get("/mirror")
        self.assertIn("Write my mirror now", b)
        self.assertEqual(c.post("/mirror/now", {})[0], 303)
        s, _, b = c.get("/mirror")
        self.assertIn("trusted than liked", b)
        self.assertIn("trusted than liked", c.get("/mirror.txt")[2])
        self.assertEqual(c.post("/mirror/now", {}, csrf=False)[0], 403)
        conn = self.conn()
        mid = conn.execute("SELECT id FROM mirrors").fetchone()[0]
        conn.close()
        self.assertEqual(Client(app).post(f"/mirror/{mid}/delete", {})[0], 403)
        # Deleting history deletes mirrors too.
        self.assertEqual(c.post("/compass/history/delete", {"sure": "1"})[0], 303)
        self.assertIn("No mirrors yet", c.get("/mirror")[2])
        self.assertEqual(c.post("/mirror/on", {"on": "0"})[0], 303)
        self.assertIn("Mirror is off", c.get("/mirror")[2])

    def test_api_delete_one_and_all(self):
        fake = Fake([reply(), reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        mirror.run_due(self.path, app.mirror)
        [m] = c.api("GET", "/api/me/mirror", token=tok)[1]["mirrors"]
        other, otok = self.traveller(app, on=False, handle="other")
        self.assertEqual(other.api("DELETE", f"/api/me/mirror/{m['id']}", token=otok)[0], 404)
        self.assertEqual(c.api("DELETE", f"/api/me/mirror/{m['id']}", token=tok), (200, {"deleted": 1}))
        self.assertEqual(c.api("DELETE", "/api/me/mirror", token=tok), (200, {"deleted": 0}))
        d = c.api("DELETE", "/api/me/history", token=tok)[1]
        self.assertEqual(d["mirrors_deleted"], 0)
        self.assertEqual(c.api("GET", "/api/me/mirror")[0], 401)


    # ---------- deleting while a mirror is being written (Board 0051, Mathematician) ----------
    def _in_flight(self, act):
        """Start a mirror, hold it inside the model call, run act(client, token) meanwhile, then let it finish.
        Returns (outcome of the write, mirrors stored for the traveller)."""
        import threading
        started, release = threading.Event(), threading.Event()
        fake = Fake([reply()])
        plain = fake.create

        def held(**kw):
            started.set()
            self.assertTrue(release.wait(10))
            return plain(**kw)
        fake.create = held
        app = self.app(fake)
        c, tok = self.traveller(app)
        conn = self.conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='zephyrine'").fetchone()["id"]
        conn.close()
        out = {}

        def run():
            wc = self.conn()
            try:
                out["outcome"] = mirror.write(wc, app.mirror, uid)
            finally:
                wc.close()
        th = threading.Thread(target=run)
        th.start()
        self.assertTrue(started.wait(10))
        act(c, tok)
        release.set()
        th.join(10)
        self.assertFalse(th.is_alive())
        conn = self.conn()
        rows = conn.execute("SELECT body FROM mirrors WHERE user_id=?", (uid,)).fetchall()
        conn.close()
        return out["outcome"], rows

    def test_history_deleted_during_a_write_drops_the_mirror(self):
        outcome, rows = self._in_flight(lambda c, tok: self.assertEqual(
            c.api("DELETE", "/api/me/history", token=tok)[0], 200))
        self.assertEqual((outcome, rows), ("dropped", []))
        [row] = self.spend_rows()  # the call was still paid for, and is in the ledger
        self.assertEqual(row["status"], "settled")

    def test_mirror_switched_off_during_a_write_drops_the_mirror(self):
        outcome, rows = self._in_flight(lambda c, tok: self.assertEqual(
            c.api("PUT", "/api/me/mirror", {"on": False}, tok)[0], 200))
        self.assertEqual((outcome, rows), ("dropped", []))

    def test_switched_off_and_on_again_during_a_write_still_drops(self):
        def act(c, tok):
            c.api("PUT", "/api/me/mirror", {"on": False}, tok)
            c.api("PUT", "/api/me/mirror", {"on": True}, tok)
        self.assertEqual(self._in_flight(act), ("dropped", []))

    def test_all_mirrors_deleted_during_a_write_drops_the_mirror(self):
        outcome, rows = self._in_flight(lambda c, tok: self.assertEqual(
            c.api("DELETE", "/api/me/mirror", token=tok)[0], 200))
        self.assertEqual((outcome, rows), ("dropped", []))

    def test_web_delete_history_during_a_write_drops_the_mirror(self):
        def act(c, tok):
            conn = self.conn()
            uid = conn.execute("SELECT id FROM users WHERE handle='zephyrine'").fetchone()["id"]
            app = c.app
            n = app.do_forget(conn, {"id": uid})
            conn.close()
            self.assertEqual(n[2], 0)
        self.assertEqual(self._in_flight(act), ("dropped", []))

    def test_nothing_deleted_during_a_write_keeps_the_mirror(self):
        outcome, rows = self._in_flight(lambda c, tok: None)
        self.assertEqual((outcome, [r["body"] for r in rows]), ("mirror", [GOOD]))

    # ---------- other ways of quoting ----------
    def test_every_way_of_quoting_must_be_their_words(self):
        corpus = list(WHYS.values())
        self.assertEqual(mirror.check(GOOD, corpus, corpus, []), "")
        for q in ("«honesty is a lonely road»", "‘honesty is a lonely road’", "`honesty is a lonely road`",
                  "'honesty is a lonely road'", "„honesty is a lonely road“", "‹honesty is a lonely road›"):
            self.assertIn("not in their words", mirror.check(GOOD + f" You also wrote {q}.", [], corpus, []), q)
        # Their own words are fine however they are quoted, and apostrophes inside words are not quotes.
        self.assertEqual(mirror.check(GOOD + " You wrote «Fear is the price of saying what I see».", [], corpus, []), "")
        self.assertEqual(mirror.check(GOOD + " It's your sky, and it doesn't hurry.", [], corpus, []), "")
        self.assertEqual(mirror.check(GOOD + " You wrote 'Other people's pain is as real as mine.'", [], corpus, []), "")

    def test_a_quote_cannot_start_or_end_inside_a_word(self):
        corpus = ["I would rather be trusted than liked."]
        self.assertIn("not in their words", mirror.check(GOOD, ["ould rather be trusted"], corpus, []))
        self.assertIn("not in their words", mirror.check(GOOD, ["rather be trusted than like"], corpus, []))
        self.assertEqual(mirror.check(GOOD, ["rather be trusted than liked"], corpus + list(WHYS.values()), []), "")

    def test_answers_to_a_hidden_question_are_never_sent(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        body = "An answer under a question a moderator later hid. " + "h" * 60
        self.assertEqual(c.api("POST", "/api/q/1/respond", {"body": body}, tok)[0], 200)
        conn = self.conn()
        title = conn.execute("SELECT title FROM questions WHERE id=1").fetchone()[0]
        conn.execute("UPDATE questions SET hidden=1 WHERE id=1")
        conn.commit()
        conn.close()
        mirror.run_due(self.path, app.mirror)
        sent = json.dumps(fake.sent[0]["messages"], ensure_ascii=False)
        self.assertNotIn("moderator later hid", sent)
        self.assertNotIn(title, sent)

    def test_nearly_used_budget_sends_nothing_not_even_to_count(self):
        fake = Fake([reply()])
        counted = []
        fake.count_tokens = lambda **kw: counted.append(kw) or NS(input_tokens=3000)
        app = self.app(fake, cap=0.05)
        c, tok = self.traveller(app)
        conn = self.conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='zephyrine'").fetchone()["id"]
        self.assertEqual(mirror.write(conn, app.mirror, uid), "cap")
        last = conn.execute("SELECT mirror_last_at FROM users WHERE id=?", (uid,)).fetchone()[0]
        conn.close()
        self.assertEqual((counted, fake.creates, last), ([], 0, None))

    def test_withdrawn_before_the_retry_is_not_sent_again(self):
        bad = reply(GOOD.replace("trusted than liked", "loved than feared"))
        fake = Fake([bad, reply()])
        plain = fake.create
        app = self.app(fake)
        c, tok = self.traveller(app)

        def then_switch_off(**kw):
            r = plain(**kw)
            if fake.creates == 1:  # the first try is answered; the traveller switches Mirror off before the retry
                c.api("PUT", "/api/me/mirror", {"on": False}, tok)
            return r
        fake.create = then_switch_off
        self.assertEqual(list(mirror.run_due(self.path, app.mirror).values()), ["dropped"])
        self.assertEqual(fake.creates, 1)
        conn = self.conn()
        self.assertIsNotNone(conn.execute("SELECT mirror_last_at FROM users WHERE handle='zephyrine'").fetchone()[0])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM mirrors").fetchone()[0], 0)
        conn.close()

    def test_a_failure_after_a_paid_call_still_starts_the_rest(self):
        fake = Fake([reply()])
        app = self.app(fake)
        c, tok = self.traveller(app)
        conn = self.conn()
        uid = conn.execute("SELECT id FROM users WHERE handle='zephyrine'").fetchone()["id"]
        with mock.patch.object(mirror, "_keep", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                mirror.write(conn, app.mirror, uid)
        self.assertEqual(fake.creates, 1)
        self.assertIsNotNone(conn.execute("SELECT mirror_last_at FROM users WHERE id=?", (uid,)).fetchone()[0])
        self.assertEqual(mirror.write(conn, app.mirror, uid), "resting")
        conn.close()


if __name__ == "__main__":
    unittest.main()
