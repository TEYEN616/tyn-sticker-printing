"""Verwaltung ueber die Kommandozeile.

  docker compose exec app python manage.py create-admin <name>
  docker compose exec app python manage.py invite
"""
import getpass
import os
import sys

from werkzeug.security import generate_password_hash

import app as webapp


def create_admin(username):
    password = getpass.getpass("Passwort (mind. 10 Zeichen): ")
    if len(password) < 10 or password != getpass.getpass("Passwort wiederholen: "):
        sys.exit("Passwort zu kurz oder nicht gleich.")
    db = webapp.get_db()
    exists = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if exists:
        db.execute("UPDATE users SET pw_hash = ?, is_admin = 1, disabled = 0, "
                   "session_version = session_version + 1 WHERE id = ?",
                   (generate_password_hash(password), exists["id"]))
        print(f"Benutzer {username} ist jetzt Admin, Passwort aktualisiert.")
    else:
        db.execute("INSERT INTO users (username, pw_hash, is_admin, created_at) VALUES (?, ?, 1, ?)",
                   (username, generate_password_hash(password), webapp.now().isoformat()))
        print(f"Admin {username} angelegt.")
    db.commit()


def invite():
    code, expires = webapp.new_invite()
    domain = os.environ.get("DOMAIN") or "<deine-adresse>"
    print(f"Einladungslink (gueltig bis {expires:%H:%M} Uhr, einmalig):")
    print(f"https://{domain}/registrieren?code={code}")


if __name__ == "__main__":
    with webapp.app.app_context():  # damit get_db() wie in der App funktioniert
        if len(sys.argv) == 3 and sys.argv[1] == "create-admin":
            create_admin(sys.argv[2])
        elif len(sys.argv) == 2 and sys.argv[1] == "invite":
            invite()
        else:
            sys.exit(__doc__)
