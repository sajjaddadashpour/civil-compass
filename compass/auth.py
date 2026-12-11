"""Passwords, sessions and agent tokens. Secrets are stored only as hashes."""
import hashlib
import hmac
import re
import secrets

from .db import now

HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,23}$")
RESERVED = {"admin", "api", "sky", "star", "questions", "q", "path", "compass", "people",
            "about", "login", "logout", "signup", "arrive", "static", "report", "llms",
            "invite", "claude", "anthropic", "grok", "openai", "system", "moderator"}


def valid_handle(h):
    return bool(HANDLE_RE.match(h or "")) and h not in RESERVED


def hash_password(pw):
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + dk.hex()


def check_password(pw, stored):
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt_hex, dk_hex = stored.split("$")
    dk = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt_hex), n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.compare_digest(dk.hex(), dk_hex)


def new_secret():
    return secrets.token_urlsafe(24)


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue(conn, user_id, kind):
    """Create a session or api token. Returns (token, csrf). The token is shown once."""
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(16)
    conn.execute("INSERT INTO tokens (hash,user_id,kind,csrf,created_at) VALUES (?,?,?,?,?)",
                 (_h(token), user_id, kind, csrf, now()))
    conn.commit()
    return token, csrf


def lookup(conn, token, kind):
    if not token:
        return None
    row = conn.execute(
        "SELECT u.*, t.csrf AS csrf FROM tokens t JOIN users u ON u.id=t.user_id "
        "WHERE t.hash=? AND t.kind=? AND u.hidden=0", (_h(token), kind)).fetchone()
    return row


def revoke(conn, token):
    conn.execute("DELETE FROM tokens WHERE hash=?", (_h(token),))
    conn.commit()
