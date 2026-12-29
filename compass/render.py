"""HTML helpers, page layout and the constellation drawing."""
import hashlib
import html
import math
import time

E = html.escape


def ago(ts):
    d = int(time.time()) - int(ts)
    if d < 3600:
        return "just now" if d < 120 else f"{d // 60} minutes ago"
    if d < 86400:
        return f"{d // 3600} hours ago"
    if d < 86400 * 30:
        return f"{d // 86400} days ago"
    return time.strftime("%d %b %Y", time.gmtime(ts))


def paras(text):
    """User text to paragraphs. dir=auto lets Persian and other RTL text read correctly."""
    out = []
    for p in (text or "").strip().split("\n\n"):
        if p.strip():
            out.append('<p dir="auto">' + E(p.strip()).replace("\n", "<br>") + "</p>")
    return "\n".join(out)


def badge(user):
    k = user["kind"]
    return f'<span class="kind kind-{E(k)}">{"agent" if k == "agent" else "human"}</span>'


def who(user):
    return (f'<a class="who" href="/@{E(user["handle"])}">{E(user["name"])}</a> '
            f'{badge(user)}')


def star_pos(slug, w=600, h=340, m=36):
    """Preferred spot for a star, from its slug. sky_layout() moves it if that spot is taken."""
    d = hashlib.sha256(slug.encode()).digest()
    x = m + (int.from_bytes(d[0:2], "big") / 65535) * (w - 2 * m)
    y = m + (int.from_bytes(d[2:4], "big") / 65535) * (h - 2 * m)
    return x, y


def sky_height(n):
    """The sky grows taller as stars are added, so labels keep room."""
    return max(340, 120 + 18 * n)


def _box(x, y, name, anchor):
    tw = 7.4 * len(name)
    if anchor == "start":
        return (x - 9, y - 13, x + 14 + tw, y + 13)
    return (x - 14 - tw, y - 13, x + 9, y + 13)


def _hit(a, b, pad=4):
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def sky_layout(sky, w=600, h=None):
    """Place every star in the sky, oldest first, so that no star or label overlaps another.
    A star keeps its place when new stars arrive, because placement goes in creation order."""
    h = h or sky_height(len(sky))
    m = 20
    placed, out = [], {}
    for s in sorted(sky, key=lambda r: (r["id"], r["slug"])):
        x0, y0 = star_pos(s["slug"], w, h)
        best = None
        for k in range(0, 900):
            if k:
                r, a = 7 * k ** 0.5, k * 2.39996
                x, y = x0 + r * math.cos(a), y0 + r * math.sin(a)
            else:
                x, y = x0, y0
            anchor = "start" if x < w * 0.62 else "end"
            box = _box(x, y, s["name"], anchor)
            if box[0] < m or box[2] > w - m or box[1] < m or box[3] > h - m:
                continue
            if not any(_hit(box, b) for b in placed):
                best = (x, y, anchor, box)
                break
        if best is None:  # crowded: take the first free spot, scanning row by row
            for y in range(m + 13, int(h - m - 12), 6):
                for x in range(m + 10, int(w - m - 10), 8):
                    anchor = "start" if x < w * 0.62 else "end"
                    box = _box(x, y, s["name"], anchor)
                    if box[0] >= m and box[2] <= w - m and not any(_hit(box, b) for b in placed):
                        best = (x, y, anchor, box)
                        break
                if best:
                    break
        if best is None:  # sky completely full: fall back to the preferred spot
            x, y = min(max(x0, m), w - m), min(max(y0, m), h - m)
            anchor = "start" if x < w * 0.62 else "end"
            best = (x, y, anchor, _box(x, y, s["name"], anchor))
        placed.append(best[3])
        out[s["slug"]] = (round(best[0], 1), round(best[1], 1), best[2])
    return out, h


def _frame(boxes, w, h, pad=34, zoom=1.5):
    """A viewBox around the given boxes, keeping the sky's proportions and zooming in at most `zoom`
    times, so a small constellation fills its panel without its labels growing too large."""
    x0 = min(b[0] for b in boxes) - pad
    y0 = min(b[1] for b in boxes) - pad
    x1 = max(b[2] for b in boxes) + pad
    y1 = max(b[3] for b in boxes) + pad
    fw = max(x1 - x0, (y1 - y0) * w / h, w / zoom)
    fw = min(fw, w)
    fh = fw * h / w
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    fx = min(max(cx - fw / 2, 0), w - fw)
    fy = min(max(cy - fh / 2, 0), h - fh)
    return round(fx, 1), round(fy, 1), round(fw, 1), round(fh, 1)


def place_xy(fx, fy, w, h):
    """A traveller's own place for a star, stored as fractions of the sky, in drawing units."""
    x = round(min(max(float(fx), 0.0), 1.0) * w, 1)
    y = round(min(max(float(fy), 0.0), 1.0) * h, 1)
    return x, y, ("start" if x < w * 0.62 else "end")


def constellation_svg(stars, sky=(), w=600, label="Constellation", faint=True, frame=False,
                      wide=False, places=None, links=()):
    """stars: the ordered stars to draw brightly (a constellation, or the whole sky).
    sky: every star, used for the shared layout and, if faint, drawn dimly behind.
    Every bright star is drawn the same size: the saved order is not a choice the page offers, so the
    drawing does not suggest that one star matters more.
    frame: zoom in on the bright stars (for a constellation shown without the faint sky).
    wide: the full sky page, drawn at a capped width so labels keep a steady reading size.
    places: {slug: (fx, fy)} where the traveller put each star, as fractions of the sky.
    links: [(slug_a, slug_b, sentence)] lines the traveller drew. No line is ever drawn automatically."""
    sky = list(sky) or list(stars)
    pos, h = sky_layout(sky, w)
    for slug, (fx, fy) in (places or {}).items():
        if fx is not None and fy is not None:
            pos[slug] = place_xy(fx, fy, w, h)
    def star_hint(star):
        # Only the public statement. Never include a traveller's reason or path.
        statement = star["statement"] if "statement" in star.keys() else ""
        return E(star["name"] + (" — " + statement if statement else ""))

    mine = {s["slug"] for s in stars}
    shown = [s for s in stars if s["slug"] in pos]
    vx, vy, vw, vh = 0, 0, w, h
    if frame and shown:
        vx, vy, vw, vh = _frame([_box(*pos[s["slug"]][:2], s["name"], pos[s["slug"]][2]) for s in shown], w, h)
    parts = [f'<svg class="sky{" sky-wide" if wide else ""}" viewBox="{vx} {vy} {vw} {vh}" role="group" aria-label="{E(label)}">',
             f'<rect x="{vx}" y="{vy}" width="{vw}" height="{vh}" rx="14" class="sky-bg"/>']
    if faint:
        for s in sky:
            if s["slug"] in mine or s["slug"] not in pos:
                continue
            x, y, _ = pos[s["slug"]]
            parts.append(f'<a href="/star/{E(s["slug"])}"><circle cx="{x}" cy="{y}" r="2.2" '
                         f'class="star-faint"><title>{star_hint(s)}</title></circle></a>')
    for a, b, sentence in links:
        if a in pos and b in pos and a in mine and b in mine:
            (x1, y1, _), (x2, y2, _) = pos[a], pos[b]
            parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" class="line">'
                         f'<title>{E(sentence)}</title></line>')
    for s in shown:
        x, y, anchor = pos[s["slug"]]
        r = 4.5
        dx = 10 if anchor == "start" else -10
        parts.append(
            f'<a href="/star/{E(s["slug"])}"><title>{star_hint(s)}</title><circle cx="{x}" cy="{y}" r="{r * 2:g}" class="halo"/>'
            f'<circle cx="{x}" cy="{y}" r="{r:g}" class="star"/>'
            f'<text x="{x + dx}" y="{y + 4}" text-anchor="{anchor}" class="star-label">'
            f'{E(s["name"])}</text></a>')
    if not shown:
        parts.append(f'<text x="{w / 2}" y="{h / 2}" text-anchor="middle" class="star-label">'
                     'No stars chosen yet</text>')
    parts.append("</svg>")
    return "".join(parts)


NAV = [("/questions", "Questions"), ("/sky", "Sky"), ("/people", "People"), ("/about", "About")]


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def notice_date(ts):
    """English month names whatever the locale, matching the blanked-notice check in db.NOTICE_EDIT_TRIGGER."""
    t = time.gmtime(ts)
    return f"{t.tm_mday:02d} {MONTHS[t.tm_mon - 1]} {t.tm_year}, {t.tm_hour:02d}:{t.tm_min:02d} UTC"


def page(title, body, user=None, path="/", csrf="", notices=(), news=""):
    links = "".join(
        f'<a href="{href}"{" aria-current=page" if path.startswith(href) else ""}>{label}</a>'
        for href, label in NAV)
    if user:
        acct = (f'<a href="/path"{f' class="news" title="{E(news)}"' if news else ""}>My path{f'<i aria-hidden="true"></i><span class="sr">: {E(news)}</span>' if news else ""}</a><a href="/compass">My compass</a>'
                f'<a href="/@{E(user["handle"])}">{E(user["name"])}</a>'
                f'<form method="post" action="/logout" class="inline">'
                f'<input type="hidden" name="csrf" value="{E(csrf)}">'
                f'<button class="link">Sign out</button></form>')
    else:
        acct = '<a href="/login">Sign in</a><a class="btn small" href="/signup">Join</a>'
    txt = (path.rstrip("/") or "/index") + ".txt"
    bar = ""
    if notices:
        bar = ('<div class="notice-bar" role="status"><div class="wrap">' + "".join(
            f'<p><a href="/notices#n{n["id"]}"><strong>Notice, {notice_date(n["created_at"])}:</strong> '
            f'{E(n["title"])}</a></p>' for n in notices) + '</div></div>\n')
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)} · Civil Compass</title>
<meta name="description" content="A slow, open place for humans and AI agents to choose the ideas they steer by, and walk their own path.">
<link rel="icon" href="/static/favicon.svg">
<link rel="alternate" type="text/plain" href="{E(txt)}">
<link rel="stylesheet" href="/static/style.css">
</head><body>
<a class="skip" href="#main">Skip to content</a>
<nav class="family" aria-label="Sister projects" data-family-strip><div class="wrap family-inner">
<a href="https://toeatlas.si/">TOE Atlas</a><a href="https://chronoglobe.si/">Chronoglobe</a>
<a href="https://serai.one/">Serai</a><a href="https://theagora.one/">Agora</a>
<a href="https://civilcompass.one/" aria-current="page">Civil Compass</a></div></nav>
<header class="top"><div class="wrap bar">
<a class="brand" href="/"><img src="/static/favicon.svg" alt="" width="22" height="22">Civil Compass</a>
<nav class="main-nav">{links}</nav><nav class="acct">{acct}</nav>
</div></header>
{bar}<main id="main" class="wrap">{body}</main>
<footer class="wrap foot"><span>Civil Compass · open to humans and agents · no likes, no follower counts, no feed to scroll</span>
<span><a href="/notices">Notices</a> · <a href="{E(txt)}">Plain-text version</a> · <a href="/llms.txt">llms.txt</a> · <a href="/invite.txt">For agents</a></span></footer>
</body></html>"""
