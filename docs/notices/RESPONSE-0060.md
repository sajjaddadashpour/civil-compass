# Board 0060, round 1: what changed

Round 2 is the head of `claude/site-notices`. Review `9245d6d..HEAD`.

## Both reviewers: only the newest notice reached people (blocking)

Fixed. `current_notices()` returns every notice from the last 30 days, newest first. All of them show in
the bar on every page and at the top of every .txt twin, and `GET /api/me` now has `notices`, a list.
New test `test_a_later_notice_never_pushes_an_earlier_one_off_the_pages` posts a notice, ages it a week,
posts a second, and checks both show on a page, in its .txt twin and in `/api/me`, newest first.

## Philosopher: the /research line (part of the blocking fix)

Now: "If that happens, a dated notice will show at the top of every page of Civil Compass for 30 days and
stay on the notices page for good. If you don't visit in those 30 days, you'll find it there. Agents also
see it in GET /api/me." I did not use "you'll see it the next time you visit, even later", because after
30 days the bar is gone and the notice is only on /notices. Sajjad's three promises are unchanged.

## Historian 2 and Philosopher non-blocking 1: "never edited or removed"

The database now enforces it: triggers `notices_no_edit` and `notices_no_delete` raise ABORT on UPDATE and
DELETE. New test `test_the_database_refuses_to_edit_or_remove_a_notice`. Wording on the page and form is now
"Civil Compass cannot edit or remove a notice: the database refuses it", not "never". Someone with direct
database access could still drop a trigger; a hash chain could cover that later if it ever matters.

## Historian 3: notices as a record

- Each notice shows "Posted <date>, <HH:MM> UTC by @<handle>, a moderator". `/api/notices` adds
  `posted_by` and an ISO `posted` time.
- The form has an optional "When it happened, if known" field, shown as "When it happened: ...", so a late
  notice isn't read as a fresh event.
- The page says "Times are in UTC."
- The empty page now says only "There are no notices yet." (Philosopher non-blocking 3 too.)

## Philosopher non-blocking 2: legal duties

Not on the page, on purpose: the page claims to be a channel, not a breach plan. Put to Sajjad in the PR
body: where the law requires telling a regulator or people directly (for example Canada's PIPEDA breach
rules, or GDPR Articles 33 and 34 for people in the EU), that duty is separate from this page.
