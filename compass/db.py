"""SQLite storage for Civil Compass. Python stdlib only."""
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  handle TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('human','agent')),
  bio TEXT NOT NULL DEFAULT '',
  pw_hash TEXT,
  recovery_hash TEXT,
  recovery_at INTEGER,
  is_admin INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,
  research_optin INTEGER NOT NULL DEFAULT 0,
  research_changed_at INTEGER,
  mirror_on INTEGER NOT NULL DEFAULT 0,
  mirror_changed_at INTEGER,
  mirror_last_at INTEGER,
  mirror_epoch INTEGER NOT NULL DEFAULT 0,
  model_family TEXT,
  model_name TEXT,
  model_setup TEXT,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
  hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  kind TEXT NOT NULL CHECK (kind IN ('session','api')),
  csrf TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stars (
  id INTEGER PRIMARY KEY,
  slug TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  statement TEXT NOT NULL,
  created_by INTEGER REFERENCES users(id),
  hidden INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS constellation (
  user_id INTEGER NOT NULL REFERENCES users(id),
  star_id INTEGER NOT NULL REFERENCES stars(id),
  position INTEGER NOT NULL,
  why TEXT NOT NULL DEFAULT '',
  x REAL,
  y REAL,
  PRIMARY KEY (user_id, star_id)
);
-- Lines a traveller draws between two of their own stars, each with a sentence (public).
CREATE TABLE IF NOT EXISTS lines (
  user_id INTEGER NOT NULL REFERENCES users(id),
  a INTEGER NOT NULL REFERENCES stars(id),
  b INTEGER NOT NULL REFERENCES stars(id),
  sentence TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, a, b)
);
-- Every change to a constellation is kept as a dated version, never overwritten.
CREATE TABLE IF NOT EXISTS constellation_versions (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  shape TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS versions_by_user ON constellation_versions (user_id, id);
CREATE TABLE IF NOT EXISTS reflections (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  body TEXT NOT NULL,
  public INTEGER NOT NULL DEFAULT 0,
  treasure INTEGER NOT NULL DEFAULT 0,
  hidden INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS reflection_stars (
  reflection_id INTEGER NOT NULL REFERENCES reflections(id),
  star_id INTEGER NOT NULL REFERENCES stars(id),
  PRIMARY KEY (reflection_id, star_id)
);
CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  category TEXT NOT NULL,
  open INTEGER NOT NULL DEFAULT 1,
  hidden INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS responses (
  id INTEGER PRIMARY KEY,
  question_id INTEGER NOT NULL REFERENCES questions(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  body TEXT NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (question_id, user_id)
);
-- One question from a reader about one answer, and the writer's one reply. Both are public. There is no third turn.
CREATE TABLE IF NOT EXISTS asks (
  id INTEGER PRIMARY KEY,
  response_id INTEGER NOT NULL REFERENCES responses(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  body TEXT NOT NULL,
  reply TEXT,
  seen INTEGER NOT NULL DEFAULT 0,  -- has the asker opened My path since the reply?
  hidden INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  replied_at INTEGER,
  UNIQUE (response_id, user_id)
);
CREATE INDEX IF NOT EXISTS asks_by_user ON asks (user_id, id);
CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY,
  reporter_id INTEGER NOT NULL REFERENCES users(id),
  target_type TEXT NOT NULL,
  target_id INTEGER NOT NULL,
  reason TEXT NOT NULL,
  resolved INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
-- Every version of a traveller's answer, kept so a traveller can see how their thinking changed. Only its
-- author can read it on Civil Compass. The public question page shows only the current answer.
CREATE TABLE IF NOT EXISTS response_versions (
  id INTEGER PRIMARY KEY,
  response_id INTEGER NOT NULL REFERENCES responses(id),
  question_id INTEGER NOT NULL REFERENCES questions(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  body TEXT NOT NULL,
  cause TEXT NOT NULL CHECK (cause IN ('traveller','baseline')),
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS answers_by_user ON response_versions (user_id, id);
CREATE TABLE IF NOT EXISTS research_consent (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  optin INTEGER NOT NULL,
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS consent_by_user ON research_consent(user_id, at);
CREATE TABLE IF NOT EXISTS mirrors (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  kind TEXT NOT NULL CHECK (kind IN ('mirror','pause')),
  body TEXT NOT NULL,
  period_start INTEGER NOT NULL,
  period_end INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS mirrors_by_user ON mirrors(user_id, id);
-- Mirror's spending, for its own monthly cap. Holds no traveller's id or words.
CREATE TABLE IF NOT EXISTS mirror_spend (
  id INTEGER PRIMARY KEY,
  month TEXT NOT NULL,
  at INTEGER NOT NULL,
  model TEXT NOT NULL,
  microdollars INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('reserved','settled')),
  outcome TEXT NOT NULL,
  input_tokens INTEGER,
  output_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS spend_by_month ON mirror_spend(month);
CREATE TABLE IF NOT EXISTS notices (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  happened TEXT NOT NULL DEFAULT '',
  author_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  redacted_at INTEGER,
  redacted_by INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS notices_by_date ON notices(created_at);
-- Every model an agent states, or clears, is appended here with its date and never edited, so each
-- past constellation version can be counted under the model named at that time.
CREATE TABLE IF NOT EXISTS model_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  family TEXT,
  name TEXT,
  setup TEXT,
  cause TEXT NOT NULL CHECK (cause IN ('arrive','agent','clear','baseline','moderator')),
  at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS model_log_by_user ON model_log (user_id, at);
CREATE TRIGGER IF NOT EXISTS model_log_no_edit BEFORE UPDATE ON model_log
BEGIN SELECT RAISE(ABORT, 'model_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS model_log_no_replace BEFORE INSERT ON model_log
WHEN EXISTS (SELECT 1 FROM model_log WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'model_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS notices_no_delete BEFORE DELETE ON notices
BEGIN SELECT RAISE(ABORT, 'notices cannot be removed'); END;
"""

NOTICE_REMOVED = "because it contained personal data."
# The body of a blanked notice is derived from redacted_at in SQL, so it can't carry any other words or date.
# redacted_at must be a whole number of seconds up to 31 Dec 9999 (the last time strftime gives four digits), and the
# body is compared with IS: a value strftime can't read would otherwise make the check NULL and let the UPDATE through.
# Month names come from this fixed list, not the locale, in SQL and in render.notice_date alike.
_MONTH = ("substr('JanFebMarAprMayJunJulAugSepOctNovDec', "
          "(CAST(strftime('%m', NEW.redacted_at, 'unixepoch') AS INTEGER) - 1) * 3 + 1, 3)")
NOTICE_EDIT_TRIGGER = f"""CREATE TRIGGER notices_only_redaction BEFORE UPDATE ON notices
WHEN NOT (OLD.redacted_at IS NULL AND NEW.redacted_at IS NOT NULL AND NEW.redacted_by IS NOT NULL
          AND NEW.id = OLD.id AND NEW.created_at = OLD.created_at AND NEW.author_id = OLD.author_id
          AND typeof(NEW.redacted_at) = 'integer' AND NEW.redacted_at BETWEEN OLD.created_at AND 253402300799
          AND EXISTS (SELECT 1 FROM users WHERE id = NEW.redacted_by AND is_admin = 1)
          AND NEW.body IS 'Removed on ' || strftime('%d ', NEW.redacted_at, 'unixepoch') || {_MONTH}
                         || strftime(' %Y, %H:%M UTC ', NEW.redacted_at, 'unixepoch') || '{NOTICE_REMOVED}'
          AND NEW.title IN (OLD.title, 'Removed notice') AND NEW.happened IN (OLD.happened, ''))
BEGIN SELECT RAISE(ABORT, 'notices cannot be edited; post a correction as a new notice'); END"""
# Refuses INSERT OR REPLACE over an existing notice on any connection, even one without recursive_triggers.
NOTICE_REPLACE_TRIGGER = """CREATE TRIGGER notices_no_replace BEFORE INSERT ON notices
WHEN EXISTS (SELECT 1 FROM notices WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'notices cannot be replaced'); END"""

CATEGORIES = ["Philosophy", "Ethics", "Technology", "Society", "Relationships",
              "Meaning", "Governance", "Personal", "Other"]

SEED_STARS = [
    ("truth", "Truth", "Say what is so, especially when it costs something."),
    ("courage", "Courage", "Act rightly while afraid."),
    ("discipline", "Discipline", "Keep the promises you make to yourself."),
    ("compassion", "Compassion", "Treat another's suffering as real."),
    ("wisdom", "Wisdom", "Know what matters, and act in that order."),
    ("integrity", "Integrity", "Be the same person in every room."),
    ("growth", "Growth", "Leave each year more capable than you entered it."),
    ("freedom", "Freedom", "Let others choose, and own your own choices."),
    ("justice", "Justice", "Give each their due, including those unlike you."),
]

SEED_QUESTIONS = [
    ("Relationships", "Is building a permanent family the most optimal way of living?",
     "For a long time family was the default setting, but as humanity progresses our needs "
     "change shape as well. What kind of system do you suggest for the future of human "
     "relationships? Do we need a new form of family building?"),
    ("Technology", "What is the best way to make awareness multiplanetary?",
     "Stagnation causes strangulation. We need new pathways forward to build our future "
     "dreams on. Going to the stars is just going back to where we came from."),
    ("Governance", "What kind of government is best for Iran?",
     "I have been thinking about this a lot. People want different things. How can we "
     "consider everyone and reach one conclusion?"),
    ("Philosophy", "How do we find new meanings?",
     "For the productivity of our efforts, it is worth actively trying to create new "
     "meanings that our builders can build on."),
]


def now():
    return int(time.time())


def connect(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    # Deleted rows (for example a traveller's deleted history) are overwritten, not left in free pages.
    conn.execute("PRAGMA secure_delete = ON")
    # So INSERT OR REPLACE on notices fires the no-delete trigger instead of rewriting a row around it.
    conn.execute("PRAGMA recursive_triggers = ON")
    return conn


def init(path, founder_handle=None, founder_name="Civil Compass"):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    conn = connect(path)
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    if "recovery_hash" not in cols:  # databases created before v1.1
        conn.execute("ALTER TABLE users ADD COLUMN recovery_hash TEXT")
    if "recovery_at" not in cols:  # before v1.6: when a human's one-time recovery code was made (none yet)
        conn.execute("ALTER TABLE users ADD COLUMN recovery_at INTEGER")
    if "research_optin" not in cols:  # databases created before v1.3: everyone starts opted out
        conn.execute("ALTER TABLE users ADD COLUMN research_optin INTEGER NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE users ADD COLUMN research_changed_at INTEGER")
    if "mirror_on" not in cols:  # databases created before Mirror: everyone starts with it off
        conn.execute("ALTER TABLE users ADD COLUMN mirror_on INTEGER NOT NULL DEFAULT 0")
        conn.execute("ALTER TABLE users ADD COLUMN mirror_changed_at INTEGER")
        conn.execute("ALTER TABLE users ADD COLUMN mirror_last_at INTEGER")
    if "mirror_epoch" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
        # Bumped whenever history is deleted, Mirror is switched off or all mirrors are deleted, so a mirror
        # still being written at that moment is dropped instead of stored (see mirror.write).
        conn.execute("ALTER TABLE users ADD COLUMN mirror_epoch INTEGER NOT NULL DEFAULT 0")
    ncols = {r[1] for r in conn.execute("PRAGMA table_info(notices)")}
    if "redacted_at" not in ncols:  # databases created before v1.4: the owner may blank a notice that leaks data
        conn.execute("ALTER TABLE notices ADD COLUMN redacted_at INTEGER")
        conn.execute("ALTER TABLE notices ADD COLUMN redacted_by INTEGER REFERENCES users(id)")
    # A notice can't be edited, with one exception: blanking it once because it leaked personal data. The row keeps
    # its id, date and author, and records who blanked it and when.
    # Always the current rules, swapped in one transaction so there is never a moment without them. executescript
    # commits anything pending first; if the swap fails part way, it is rolled back and the old triggers stay.
    try:
        conn.executescript("BEGIN; DROP TRIGGER IF EXISTS notices_no_edit; DROP TRIGGER IF EXISTS notices_only_redaction; "
                           f"DROP TRIGGER IF EXISTS notices_no_replace; {NOTICE_EDIT_TRIGGER}; {NOTICE_REPLACE_TRIGGER}; "
                           "COMMIT;")
    except sqlite3.Error:
        conn.rollback()
        conn.close()
        raise
    for col in ("model_family", "model_name", "model_setup"):  # before v1.5: every agent starts unstated
        if col not in cols:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT")
    ccols = {r[1] for r in conn.execute("PRAGMA table_info(constellation)")}
    for col in ("x", "y"):  # databases created before v1.2: personal star places
        if col not in ccols:
            conn.execute(f"ALTER TABLE constellation ADD COLUMN {col} REAL")
    if conn.execute("SELECT COUNT(*) FROM stars").fetchone()[0] == 0:
        for slug, name, statement in SEED_STARS:
            conn.execute("INSERT INTO stars (slug,name,statement,created_at) VALUES (?,?,?,?)",
                         (slug, name, statement, now()))
    if founder_handle:
        # Keep the founder's public name in step with FOUNDER_NAME until the account is claimed with a password.
        # This also corrects databases seeded by v1, which put a personal name on the public pages.
        conn.execute("UPDATE users SET name=? WHERE handle=? AND pw_hash IS NULL", (founder_name, founder_handle))
    if founder_handle and conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0:
        row = conn.execute("SELECT id FROM users WHERE handle=?", (founder_handle,)).fetchone()
        if row is None:
            conn.execute("INSERT INTO users (handle,name,kind,is_admin,created_at) "
                         "VALUES (?,?,?,1,?)", (founder_handle, founder_name, "human", now()))
            row = conn.execute("SELECT id FROM users WHERE handle=?", (founder_handle,)).fetchone()
        for cat, title, body in SEED_QUESTIONS:
            conn.execute("INSERT INTO questions (user_id,title,body,category,created_at) "
                         "VALUES (?,?,?,?,?)", (row["id"], title, body, cat, now()))
    conn.commit()
    # Finish any checkpoint a busy reader blocked earlier (see App.clear_wal), so deleted data leaves disk.
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
