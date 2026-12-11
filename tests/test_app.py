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
            self.cookie = hd["Set-Cookie"].split(";")[0]
        return s, hd, b.decode()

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
        s, h, _ = c.post("/signup", {"handle": handle, "name": "Ana", "password": "correct horse",
                                     "rules": "1"}, csrf=False)
        self.assertEqual(s, 303)
        c.get("/compass")
        return c

    def test_public_pages_render(self):
        c = Client(self.app)
        for p in ["/", "/about", "/sky", "/star/truth", "/questions", "/q/1", "/people", "/@sajjad",
                  "/signup", "/login", "/llms.txt", "/invite.txt", "/static/style.css"]:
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

    def test_constellation_lines_never_cross(self):
        from compass.render import _tree, constellation_svg, sky_layout
        sky = [{"id": i, "slug": f"idea-{i}", "name": f"Idea {i}"} for i in range(14)]
        pos, _ = sky_layout(sky)
        pts = [pos[s["slug"]][:2] for s in sky]
        edges = _tree(pts)
        self.assertEqual(len(edges), len(pts) - 1)
        self.assertEqual({j for _, j in edges} | {0}, set(range(len(pts))))

        def cross(a, b, c, d):
            o = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
            return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0
        for i, (a, b) in enumerate(edges):
            for c, d in edges[i + 1:]:
                if len({a, b, c, d}) == 4:
                    self.assertFalse(cross(pts[a], pts[b], pts[c], pts[d]))
        svg = constellation_svg(sky[:3], sky)
        # No star is drawn larger than another: the saved order is not a choice the traveller makes.
        self.assertEqual(set(re.findall(r'r="([^"]+)" class="star"', svg)), {"4.5"})

    def test_compass_copy_makes_no_claim_about_order_or_lines(self):
        c = self.human()
        c.post("/compass", {"star": ["truth", "courage", "wisdom"], "bio": ""})
        for page in (c.get("/compass")[2], c.get("/@ana")[2], c.get("/")[2]):
            self.assertEqual(set(re.findall(r'r="([^"]+)" class="star"', page)) - {"4.5"}, set())
        b = c.get("/compass")[2]
        self.assertIn("Lines simply join nearby stars", b)
        self.assertIn("say nothing about how ideas relate", b)
        self.assertNotIn("drawn largest", b)
        self.assertNotIn("nearest neighbour", b)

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


if __name__ == "__main__":
    unittest.main()
