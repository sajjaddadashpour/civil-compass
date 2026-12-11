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
- **What can't happen:** the database trigger `notices_only_redaction` refuses every other UPDATE: no
  change to the date or author, no new title other than "Removed notice", no body but the exact
  "Removed on DD Mon YYYY, HH:MM UTC because ..." line, no second blanking, and no blanking that doesn't
  record who and when. DELETE stays refused, and `recursive_triggers` is on, so INSERT OR REPLACE can't
  rewrite a row around it either.
- **The leaked words leave the disk:** `secure_delete` overwrites the old text, and the WAL checkpoint
  (`clear_wal`, Board 0019) empties the -wal file.
- **Limit:** someone with direct database access could still drop a trigger. Railway backups, if any,
  keep the old text until they expire.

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
