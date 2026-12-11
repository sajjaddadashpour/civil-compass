# Blanking a notice that leaks personal data

Notices can't be edited or removed (Board 0060). The one exception, asked for by the Philosopher on 0060
and taken to the Board as its own item: if a notice contains someone's personal data by mistake, the
site's owner can blank it once.

- **Who:** only the FOUNDER account (env `FOUNDER`, default `sajjad`), and only while it is a moderator.
  It has to be signed in, so its password must be set (`python3 manage.py set-password sajjad`).
- **How:** on /notices, under the notice, "Blank this notice (owner only)". A required box confirms the
  notice contains personal data. An optional box replaces the title too, with "Removed notice".
- **What changes:** the body becomes "Removed on <date>, <time> UTC because it contained personal data."
  If the title is replaced, "When it happened" is cleared too. The id, posting date and author stay, and
  the row records who blanked it and when (`redacted_by`, `redacted_at`). The server log gets one line.
- **What can't happen:** the database trigger `notices_only_redaction` refuses every other UPDATE: no
  change to the date or author, no new title other than "Removed notice", no second blanking, and no
  blanking that doesn't record who and when. DELETE stays refused.
- **The leaked words leave the disk:** `secure_delete` overwrites the old text, and the WAL checkpoint
  (`clear_wal`, Board 0019) empties the -wal file.
- **Limit:** someone with direct database access could still drop a trigger. Railway backups, if any,
  keep the old text until they expire.
