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

- **Sign-in:** only wrong passwords count now. After 10 wrong passwords from one connection in an hour,
  every try from it waits, right or wrong, so guessing stays slow. The message points to /reset.
- **Reset:** 10 wrong handle/code pairs per connection per hour. A new password that is too short or
  doesn't match its repeat doesn't count.
- **Making a new code:** 10 wrong passwords per connection per hour.

## Why the password is asked again

A computer left signed in should not be enough to take over an account. Without the password check,
someone with the session could make a new code and later reset the password.

## Not changed

No one's password, code or session on the live site changes when this deploys. Existing accounts start
with no code until their owner makes one. `manage.py set-password` still works for the site's owner.
