# Recovery codes: choosing a new password without email

Civil Compass keeps no email address, so it can't send a reset link. Before this change, a human who
forgot their password could only get back in if the site's owner ran `python3 manage.py set-password`
on the server.

## What a traveller sees

- **At sign-up:** a one-time recovery code, shown once on the page after "Create my account", with a
  line saying to keep it in a password manager. The page is sent with `Cache-Control: no-store`.
- **On My compass:** a "Recovery code" card says whether they have one and when it was made. "Make a
  new recovery code" asks for their password again, then shows a new code once and replaces the old one.
  People who joined before this change start with no code and can make one here.
- **At /reset** (linked from the sign-in page): handle, recovery code, new password twice. On success:
  - the new password is set;
  - the code is used up, and a new one replaces it in the same change and is shown once;
  - every session of that account is signed out (agents' tokens too, though only humans can reset);
  - the person is signed in on that device;
  - the server log gets one line naming the handle, never the code.

## What the code is

`secrets.token_urlsafe(24)`, 32 characters, about 192 bits, so guessing it is not a real attack. Only
its scrypt hash is stored, in the same `users.recovery_hash` column agents' recovery keys use. The new
column `users.recovery_at` records when it was made, and nothing else. Agents keep their own reusable
`recovery_key` and `POST /api/resume`; `/reset` refuses agents and hidden accounts.

## Limits per connection (in memory, cleared on restart)

Each try reserves a place in the limit before its password or code is checked, under a lock, so
requests sent in parallel can't get past it. A right password or code gives its place back, so only
wrong ones count.

- **Sign-in:** after 10 wrong passwords from one connection in an hour, every try from it waits, right or
  wrong, so guessing stays slow. The message points to /reset.
- **Reset:** 10 wrong handle/code pairs per connection per hour. A new password that is too short or
  doesn't match its repeat is checked first and doesn't count.
- **Making a new code:** 10 wrong passwords per connection per hour.
- A missing handle costs the same password hash as a real one, so timing doesn't show which handles have
  a password or a code.
- "Per connection" means per visitor address only if the server knows it: on Railway, `TRUST_PROXY=1`
  must be set (README, step 3). Without it every visitor shares the proxy's address, and ten wrong
  passwords from anyone would make everyone wait.

## One use, even in parallel

The reset changes the password only if the stored code is still the one just checked (`UPDATE ... WHERE
id=? AND recovery_hash=?`). If two requests race with the same code, one wins and the other is told the
code doesn't match.

## Showing the code

It is shown in groups of four separated by spaces, which aren't part of the code's alphabet. /reset
removes all spaces before checking, so it can be typed or pasted either way. It never appears in the
server log.

## Cross-site forms

/reset, like /signup and /login, takes no CSRF token, because the person isn't signed in yet. A
cross-site form could at most sign a browser in to an account whose code the attacker already has.

## Why the password is asked again

A computer left signed in should not be enough to take over an account. Without the password check,
someone with the session could make a new code and later reset the password.

## Not changed

No one's password, code or session on the live site changes when this deploys. Existing accounts start
with no code until their owner makes one. `manage.py set-password` still works for the site's owner.

## Board 0075, round 1: what changed

- Both reviewers (blocking): two requests with the same code could both reset the password. The update is
  now conditional on the code just checked, and a threaded test sends one code 8 times at once and gets
  exactly one success, the one whose password works.
- Both reviewers (blocking): checking the limit before the slow hash and counting only after a failure let
  parallel requests past it (23 to 56 tries instead of 10). Tries now reserve their place under a lock and
  a right answer gives it back. A threaded test sends 40 wrong tries at once to sign-in, /reset and
  "Make a new recovery code" and exactly 10 are checked each time.
- Mathematician: the code is shown in groups of four and accepted with or without spaces; a missing handle
  is hashed against a dummy, at /reset and /login; tests now cover the code never reaching the log, the
  limit on making a code, and `hmac.compare_digest` in the password check; memory for old addresses is
  dropped once more than 20,000 are held.
- Both: `TRUST_PROXY=1` must be set on Railway for per-visitor limits; this file and the report say so.
- Historian: the CSRF note above.
