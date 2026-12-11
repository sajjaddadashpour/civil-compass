# Board 0017: answers to every review point

0017 closed unaccepted after round 2 because the historian's four round-1 points went unanswered. They are answered here and in commit 4d7792d. The re-pin is Board item 0017b.

## Philosopher

| Point | Answer |
|---|---|
| Blocking 1: history can't be erased | Fixed (7996a16). Delete my history on My compass (ticked box, CSRF) and `DELETE /api/me/history`. The page says removed lines and stars stay until deleted. |
| Blocking 2: "Only you can see this" overclaims | Fixed (7996a16). "Only you can see this list on Civil Compass; it is not shown to anyone else." |
| History must not feed study totals without separate opt-in | Decided by Sajjad on 2026-12-11: an opt-in box, unticked by default, with an explainer page, no reward. Built as its own item (0018) and PR. Until that lands, the copy promises nothing either way. |
| Restore the two 0016 screenshots | Fixed (7996a16). |
| Merge the accepted sha | Noted. This PR removes "drawn largest" and the night-sky copy, with a test. Merge waits for the Board's accept and Sajjad's yes. |
| Deleted rows linger until VACUUM; backups | Partly fixed (4d7792d): `PRAGMA secure_delete = ON`, so deleted rows are overwritten. Backup retention is a deploy setting on Railway, left to Sajjad. |
| Phone tap targets about 20 px | Deferred: dragging (later) replaces the grid on phones. |

## Historian

| Point | Answer |
|---|---|
| 1. Moderation looks like a choice | Fixed (4d7792d). Versions are read from raw rows; a hidden star or line is kept with `"hidden": true`. Test: a hidden star is still in the next version, marked hidden. |
| 2. No schema version | Fixed. Every version has `"v": 1`. |
| 3. Order only implied | Fixed. Every star has `"position"`. |
| 4. No baseline for existing travellers | Fixed. On start, every traveller with stars and no history gets one version with `"cause": "baseline"` (runs once; tested). Deleting history leaves a fresh baseline of the current shape, so the next change is not an unexplained jump. Other versions have `"cause": "traveller"`. |
| 5. Star meaning at the time | Noted in the code: stars can't be edited today; if they ever can, store the name or a hash of the statement in the version. |
| Micro-versions | Kept raw on purpose; the `snapshot` docstring says a study groups by time and must not merge them. |
| Account deletion | There is no account deletion yet. Decision proposed for Sajjad: when it arrives, it deletes the traveller's versions with the account. Nothing is built for it in this PR. |
