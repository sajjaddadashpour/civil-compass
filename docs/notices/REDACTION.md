# Blanking a notice that leaks personal data

Notices can't be edited or removed (Board 0060). The one exception, asked for by the Philosopher on 0060
and taken to the Board as its own item: if a notice contains someone's personal data by mistake, the
site's owner can blank it once.

- **Who:** only the FOUNDER account (env `FOUNDER`, default `sajjad`), and only while it is a moderator.
  It has to be signed in, so its password must be set (`python3 manage.py set-password sajjad`).
- **How:** on /notices, under the notice, "Blank this notice (owner only)". A required box confirms the
  notice contains personal data. A second box, ticked by default, also replaces the title with "Removed
  notice" and clears "When it happened". If the owner unticks it, the form says plainly that the title and
  "When it happened" stay public, on /notices and in the banner.
- **What changes:** the body becomes "Removed on <date>, <time> UTC because it contained personal data."
  The id, posting date and author stay, and the row records who blanked it and when (`redacted_by`,
  `redacted_at`). Every blanked notice says "Blanked <date> by @<owner>" on /notices and its .txt twin, and
  `GET /api/notices` gives `redacted: true`, `redacted_at` and `redacted_by`, so the one person who can do
  it is named every time. The server log gets one line.
- **What the app can't do:** the database trigger `notices_only_redaction` refuses every other UPDATE:
  no change to the date or author, no new title other than "Removed notice", no second blanking, and no
  blanking that doesn't record who and when. The new body must be exactly "Removed on <date>, <time> UTC
  because it contained personal data.", with the date worked out in SQL from `redacted_at`, so it can't
  carry other words or a made-up date. `redacted_at` must be a whole number of seconds, no earlier than
  the notice was posted and no later than 31 Dec 9999, and the body is compared with `IS`, so a value SQLite
  can't turn into a date makes the check fail rather than skip. `redacted_by` must be a moderator. DELETE is refused, and the trigger `notices_no_replace` refuses
  INSERT OR REPLACE over an existing notice on any connection, even one without `recursive_triggers`
  (which the app also turns on). Month names come from a fixed English list in both SQL and Python, so a
  server locale can't make the app's text and the check disagree.
- **The leaked words leave the disk:** `secure_delete` overwrites the old text, and the WAL checkpoint
  (`clear_wal`, Board 0019) empties the -wal file.
- **Limit:** these rules hold for everything that goes through the app and its database rules. Someone with
  direct access to the database file on the server (today, only the host) could drop a trigger, so the
  public text on /notices says the rules can be got around only that way. Railway backups, if any, keep the
  old text until they expire.

## Board 0061, round 1: what changed

- Historian 1 (blocking): the API help in llms.txt, the note in `GET /api/notices` and the error when the
  posting box isn't ticked now name the owner's one exception, like /notices and the form.
- Historian 2 (blocking): the "replace the title" box is now ticked by default and also clears "When it
  happened". Unticking it is allowed, because readers can still see what the notice was about, but the
  form now says plainly that the title and "When it happened" then stay public, here and in the banner.
  A blanked notice with its title kept still shows "Blanked <date> by @<owner>".
- Historian non-blocking: `PRAGMA recursive_triggers = ON` in `db.connect`, tested with INSERT OR REPLACE.
  The owner is checked by handle; nothing renames handles today. Noted for if that ever changes.
- Philosopher non-blocking: "Blanked <date> by @<owner>" on the page and .txt, and `redacted`,
  `redacted_at`, `redacted_by` in `GET /api/notices` (`redacted` and `redacted_at` in `GET /api/me`).
- Both: the trigger's body check is now a GLOB for the exact date format, not a LIKE; tested with a
  free-text date.

## Follow-up hardening (Board item after 0061b)

From the Mathematician's 0061b vote, with the Philosopher's and Historian's notes:

1. `notices_no_replace`, a BEFORE INSERT trigger, refuses a new row with an existing id, tested on a raw
   connection that has no `recursive_triggers`.
2. The body must equal the text derived from `redacted_at`; `redacted_at >= created_at`; `redacted_by` must
   be a moderator. The tests now use real timestamps, not `redacted_at=1`.
3. The public text on /notices and /notices.txt, and this file, scope the promise to the app and its
   database rules, and say that direct access to the database file could get around them.
4. `db.init` drops and recreates the notice triggers in one transaction.
5. A notice id too large for SQLite (`/notices/999...999/redact`) is a 404, not a server error.
- Philosopher: this file now says `recursive_triggers` and `notices_no_replace` cover INSERT OR REPLACE.
- Historian: `notice_date` no longer uses `%b`, so the locale can't change the month names. This server
  image has only the C locale, so the test checks other locales only where they are installed.
- Still open, unchanged: the owner is identified by handle; nothing renames handles today.

### Board 0062, round 1: what changed

- Mathematician and Historian (blocking): a `redacted_at` that `strftime` can't read (text, 10^18, year
  10000, infinity) made the derived body NULL, so the whole check was NULL and the trigger didn't fire.
  Now `redacted_at` must be an integer between the posting time and 253402300799 (31 Dec 9999, 23:59:59
  UTC), and the body is compared with `IS`, so a NULL derived body counts as a mismatch. Either guard alone
  closes the hole; the test tries text, a date string, 10^18, year 10000, the largest integer, infinity and
  a fractional second.
- Historian (non-blocking): the locale test now fails if `notice_date` uses `time.strftime` at all, so going
  back to `%b` is caught even with only the C locale. A new test breaks the trigger swap part way and
  checks that the old triggers are still there; `db.init` also rolls back and re-raises on failure.
- Merge order: PR #13 merged first, so this PR is rebased onto it (main 51439a4), keeping the trigger swap
  and the model columns in `db.init`. A test upgrades a database that has neither and checks it gets both.
