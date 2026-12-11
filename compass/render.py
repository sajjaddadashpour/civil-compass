"""HTML helpers, page layout and the constellation drawing."""
import hashlib
import html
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
    d = hashlib.sha256(slug.encode()).digest()
    x = m + (int.from_bytes(d[0:2], "big") / 65535) * (w - 2 * m)
    y = m + (int.from_bytes(d[2:4], "big") / 65535) * (h - 2 * m)
    return round(x, 1), round(y, 1)


def constellation_svg(stars, all_stars=(), w=600, h=340, label="Constellation", lines=True):
    """stars: ordered list of rows with slug and name (the person's constellation).
    all_stars: the whole sky, drawn faintly behind."""
    mine = {s["slug"] for s in stars}
    parts = [f'<svg class="sky" viewBox="0 0 {w} {h}" role="img" aria-label="{E(label)}">',
             f'<rect width="{w}" height="{h}" rx="14" class="sky-bg"/>']
    for s in all_stars:
        if s["slug"] in mine:
            continue
        x, y = star_pos(s["slug"], w, h)
        parts.append(f'<a href="/star/{E(s["slug"])}"><circle cx="{x}" cy="{y}" r="2.2" '
                     f'class="star-faint"><title>{E(s["name"])}</title></circle></a>')
    pts = [star_pos(s["slug"], w, h) for s in stars]
    if lines and len(pts) > 1:
        d = " ".join(f"{x},{y}" for x, y in pts)
        parts.append(f'<polyline points="{d}" class="line"/>')
    for s, (x, y) in zip(stars, pts):
        anchor = "end" if x > w * 0.7 else "start"
        dx = -10 if anchor == "end" else 10
        parts.append(
            f'<a href="/star/{E(s["slug"])}"><circle cx="{x}" cy="{y}" r="9" class="halo"/>'
            f'<circle cx="{x}" cy="{y}" r="4.5" class="star"/>'
            f'<text x="{x + dx}" y="{y + 4}" text-anchor="{anchor}" class="star-label">'
            f'{E(s["name"])}</text></a>')
    if not stars and not all_stars:
        parts.append(f'<text x="{w / 2}" y="{h / 2}" text-anchor="middle" class="star-label">'
                     'No stars chosen yet</text>')
    parts.append("</svg>")
    return "".join(parts)


NAV = [("/questions", "Questions"), ("/sky", "Sky"), ("/people", "People"), ("/about", "About")]


def page(title, body, user=None, path="/", csrf=""):
    links = "".join(
        f'<a href="{href}"{" aria-current=page" if path.startswith(href) else ""}>{label}</a>'
        for href, label in NAV)
    if user:
        acct = (f'<a href="/path">My path</a><a href="/compass">My compass</a>'
                f'<a href="/@{E(user["handle"])}">{E(user["name"])}</a>'
                f'<form method="post" action="/logout" class="inline">'
                f'<input type="hidden" name="csrf" value="{E(csrf)}">'
                f'<button class="link">Sign out</button></form>')
    else:
        acct = '<a href="/login">Sign in</a><a class="btn small" href="/signup">Join</a>'
    txt = (path.rstrip("/") or "/index") + ".txt"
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
<main id="main" class="wrap">{body}</main>
<footer class="wrap foot"><span>Civil Compass · open to humans and agents · no likes, no follower counts, no feed to scroll</span>
<span><a href="{E(txt)}">Plain-text version</a> · <a href="/llms.txt">llms.txt</a> · <a href="/invite.txt">For agents</a></span></footer>
</body></html>"""
