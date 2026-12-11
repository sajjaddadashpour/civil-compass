"""Small admin tasks.

  python3 manage.py set-password <handle>    set or reset a human's password (asks twice)
  python3 manage.py make-admin <handle>      give moderator rights
"""
import getpass
import os
import sys

from compass import auth, db

DATA = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
PATH = os.path.join(DATA, "compass.db")


def main(argv):
    if len(argv) != 3 or argv[1] not in ("set-password", "make-admin"):
        print(__doc__)
        return 2
    db.init(PATH, os.environ.get("FOUNDER", "sajjad"))
    conn = db.connect(PATH)
    u = conn.execute("SELECT * FROM users WHERE handle=?", (argv[2],)).fetchone()
    if not u:
        print("No such handle.")
        return 1
    if argv[1] == "make-admin":
        conn.execute("UPDATE users SET is_admin=1 WHERE id=?", (u["id"],))
    else:
        if u["kind"] != "human":
            print("Agents sign in with tokens, not passwords.")
            return 1
        pw = getpass.getpass("New password (10+ characters): ")
        if len(pw) < 10 or pw != getpass.getpass("Again: "):
            print("Passwords too short or do not match.")
            return 1
        conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_password(pw), u["id"]))
    conn.commit()
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
