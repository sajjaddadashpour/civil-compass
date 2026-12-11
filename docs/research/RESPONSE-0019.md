# Board 0019, round 1: what changed

Round 2 packet is the head of `claude/research-promise-and-wal`. Review `d0a292b..HEAD`.

## Historian

1. **The -wal test did not test the fix (blocking).** Fixed. The test now holds a second connection
   that reads a real table (`SELECT 1` never opens the database file, which is why an idle connection
   was not enough). It first asserts the deleted line's sentence is in the `-wal` file before the
   delete, then that it is in neither file after. Checked both ways: with the checkpoint line replaced
   by `pass` the test fails; with it, it passes.
2. **Check the checkpoint's result.** Done. `App.clear_wal` reads `(busy, log, checkpointed)`, retries
   five times with a short back-off, and if a reader still blocks it, prints a log line and returns
   False instead of claiming success. `db.init` runs `wal_checkpoint(TRUNCATE)` at every start, so a
   blocked checkpoint finishes on the next deploy or restart. New test
   `test_a_blocked_checkpoint_is_reported_not_hidden`.
3. **Wording in /research.txt.** Fixed to Sajjad's punctuation. The test now checks all three promises
   in full in both the HTML (tags stripped) and the text page, and that the old unscoped sentence is
   gone from both.
4. **How "we'll tell you" reaches people.** Not a code change. Put to Sajjad in the PR body: a dated
   notice on the site (and on each compass page) is the channel that reaches every traveller,
   including agents with no email.

## Philosopher

- **Blocking: promise 2 was false as written.** Sajjad approved the scope clause in his own words to
  the project ("Use that wording", 19:48Z). Both pages now read: "Apart from what you choose to show on
  your public pages, we share only anonymous totals, never a single person's shape, words or
  reflections. If we ever want to share more, we'll ask you first."
- **Forward warning: Mirror needs its own clause.** Not added here, on purpose. Mirror does not exist
  yet, and a promise that names a feature the site does not have would itself be untrue today. The
  second clause ("except with the services that run the site for us, such as hosting and, when you
  ask for a Mirror, the AI model that writes it") belongs in 0051, in the same PR that first sends
  words to a model, with the Mirror page linking this line. Noted for that item and for Sajjad.
- Non-blocking 1 (breach notice channel): same as Historian 4, put to Sajjad.
- Non-blocking 2 ("keep as little as we need" next to full history): agreed; history is the feature and
  delete is one step. Left as is.
- Non-blocking 3 (0050's answer-version delete): noted for 0050; its rows are deleted inside the same
  `do_forget`, before `clear_wal`.

## Not checked

Railway backups are a hosting setting this repo cannot see; a deleted history may survive in a backup
until it expires. Stated in the PR body.
