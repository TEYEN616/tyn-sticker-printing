"""Sticker-Print: Freunde laden Bilder hoch, ich gebe sie zum Druck frei."""
import datetime as dt
import hashlib
import io
import os
import secrets
import sqlite3
import uuid
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import printing

DATA_DIR = os.environ.get("DATA_DIR", "/data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "app.db")
WEEKLY_QUOTA = int(os.environ.get("WEEKLY_QUOTA", "3"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "10"))
MAX_SIDE = int(os.environ.get("MAX_IMAGE_SIDE", "2000"))  # laengste Bildseite in Pixeln nach dem Upload
TZ = ZoneInfo(os.environ.get("APP_TIMEZONE", "Europe/Berlin"))
# Gueltigkeit von Einladungs- und Passwort-Links
LINK_TTL = dt.timedelta(minutes=int(os.environ.get("LINK_TTL_MINUTES", "60")))

# Schutz vor "Decompression Bombs": Pillow bricht erst beim Doppelten ab, also max. 40 Megapixel
Image.MAX_IMAGE_PIXELS = 20_000_000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP"}
ALLOWED_TEXT = "JPG, PNG, WEBP, GIF, BMP, SVG, PDF"

# Vergleichs-Hash fuer nicht existierende Nutzer: der Login rechnet immer einen Hash durch,
# damit die Antwortzeit keinen gueltigen Benutzernamen verraet
DUMMY_PW_HASH = generate_password_hash("ungueltig")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(
    SECRET_KEY=os.environ["SECRET_KEY"],
    MAX_CONTENT_LENGTH=MAX_UPLOAD_MB * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
    PERMANENT_SESSION_LIFETIME=dt.timedelta(days=30),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY,
    username   TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash    TEXT NOT NULL,
    is_admin   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    code       TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    used_by    INTEGER REFERENCES users(id),
    used_at    TEXT
);
CREATE TABLE IF NOT EXISTS uploads (
    id            INTEGER PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    filename      TEXT NOT NULL,
    original_name TEXT,
    status        TEXT NOT NULL DEFAULT 'wartet',  -- wartet | freigegeben | abgelehnt | gedruckt
    created_at    TEXT NOT NULL,
    decided_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_uploads_user_created ON uploads(user_id, created_at);
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,           -- nur der SHA-256 des Tokens wird gespeichert
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE TABLE IF NOT EXISTS settings (      -- Einstellungen des Admins, z. B. eingelegter Etikettenbogen
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Spalten, die nach dem ersten Release dazugekommen sind (werden bei Bedarf ergaenzt)
MIGRATIONS = {
    "users": {
        "disabled": "INTEGER NOT NULL DEFAULT 0",
        "session_version": "INTEGER NOT NULL DEFAULT 0",
    },
    "invites": {
        "expires_at": "TEXT",   # alte Einladungen ohne Ablaufzeit gelten als abgelaufen
        "revoked_at": "TEXT",
    },
    "uploads": {
        "sha256": "TEXT",       # Pruefsumme der hochgeladenen Datei, gegen doppeltes Absenden
        "queue_pos": "INTEGER", # Platz auf dem Bogen, per Drag & Drop gesetzt; NULL = hinten anstellen
        "copy_of": "INTEGER",   # vom Admin angelegte Kopie (gleiche Datei, eigenes Etikett); NULL = Original
    },
}

STATUS_LABELS = {
    "wartet": "wartet auf Freigabe",
    "freigegeben": "freigegeben, nächster Etikettenbogen",
    "abgelehnt": "abgelehnt",
    "gedruckt": "gedruckt",
}


# ---------------------------------------------------------------- Datenbank
def now():
    return dt.datetime.now(TZ).replace(microsecond=0)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with sqlite3.connect(DB_PATH) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():
            existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            for name, definition in columns.items():
                if name not in existing:
                    try:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                    except sqlite3.OperationalError as exc:  # zweiter Worker war schneller
                        if "duplicate column" not in str(exc):
                            raise


init_db()


# ---------------------------------------------------------------- Hilfen
def week_start():
    """Montag 00:00 der aktuellen Woche (Kontingent wird montags zurueckgesetzt)."""
    today = now().date()
    monday = today - dt.timedelta(days=today.weekday())
    return dt.datetime.combine(monday, dt.time(), TZ)


def used_this_week(user_id):
    row = get_db().execute(
        "SELECT COUNT(*) FROM uploads WHERE user_id = ? AND created_at >= ? AND copy_of IS NULL",
        (user_id, week_start().isoformat()),
    ).fetchone()
    return row[0]


def is_expired(expires_at):
    return not expires_at or dt.datetime.fromisoformat(expires_at) <= now()


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(user):
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["ver"] = user["session_version"]


def current_user():
    uid = session.get("user_id")
    if uid is None:
        return None
    if "user" not in g:
        user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        # Geloescht, gesperrt oder Passwort geaendert -> alte Sitzungen sind ungueltig
        if user is None or user["disabled"] or session.get("ver") != user["session_version"]:
            session.clear()
            user = None
        g.user = user
    return g.user


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user()["is_admin"]:
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def safe_next(target):
    # "/\evil" macht der Browser zu "//evil" -> fremde Seite, daher Backslash mit ablehnen
    if target and target.startswith("/") and not target.startswith(("//", "/\\")):
        return target
    return url_for("index")


# ---------------------------------------------------------------- CSRF-Schutz
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.before_request
def check_csrf():
    if request.method == "POST":
        sent = request.form.get("csrf", "")
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
            abort(400, "Ungueltiges Formular-Token. Bitte Seite neu laden.")


@app.context_processor
def inject_globals():
    return {"csrf_token": csrf_token, "user": current_user(), "status_labels": STATUS_LABELS}


# ---------------------------------------------------------------- Konto
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        # Immer einen Hash pruefen (auch ohne Treffer) -> gleiche Antwortzeit, keine Namens-Verraeterei
        ok = check_password_hash(user["pw_hash"] if user else DUMMY_PW_HASH, password)
        if user and ok:
            if user["disabled"]:
                flash("Dieses Konto ist gesperrt.", "error")
                return render_template("login.html")
            start_session(user)
            return redirect(safe_next(request.args.get("next")))
        flash("Benutzername oder Passwort falsch.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/registrieren", methods=["GET", "POST"])
def register():
    code = (request.values.get("code") or "").strip()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        invite = db.execute(
            "SELECT * FROM invites WHERE code = ? AND used_at IS NULL AND revoked_at IS NULL", (code,)
        ).fetchone()
        if not invite or is_expired(invite["expires_at"]):
            flash("Einladung ungueltig, abgelaufen oder schon benutzt. Bitte um einen neuen Link.", "error")
        elif not (3 <= len(username) <= 30) or not username.replace("_", "").replace("-", "").isalnum():
            flash("Benutzername: 3-30 Zeichen, nur Buchstaben, Zahlen, - und _.", "error")
        elif len(password) < 10:
            flash("Das Passwort muss mindestens 10 Zeichen lang sein.", "error")
        # Einladung zuerst beanspruchen: bei zwei gleichzeitigen Anmeldungen gewinnt nur eine
        elif not db.execute("UPDATE invites SET used_at = ? WHERE code = ? AND used_at IS NULL AND revoked_at IS NULL",
                            (now().isoformat(), code)).rowcount:
            flash("Einladung ungueltig, abgelaufen oder schon benutzt. Bitte um einen neuen Link.", "error")
        else:
            try:
                cur = db.execute(
                    "INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
                    (username, generate_password_hash(password), now().isoformat()),
                )
            except sqlite3.IntegrityError:  # Name schon vergeben; Rollback gibt die Einladung wieder frei
                db.rollback()
                flash("Dieser Benutzername ist schon vergeben.", "error")
                return render_template("register.html", code=code)
            db.execute("UPDATE invites SET used_by = ? WHERE code = ?", (cur.lastrowid, code))
            db.commit()
            start_session(db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone())
            flash("Willkommen! Du kannst jetzt Bilder hochladen.", "ok")
            return redirect(url_for("index"))
    return render_template("register.html", code=code)


@app.route("/passwort/<token>", methods=["GET", "POST"])
def reset_password(token):
    db = get_db()
    row = db.execute(
        "SELECT r.*, u.username FROM password_resets r JOIN users u ON u.id = r.user_id "
        "WHERE r.token_hash = ? AND r.used_at IS NULL", (hash_token(token),)
    ).fetchone()
    if row is None or is_expired(row["expires_at"]):
        flash("Dieser Link ist ungueltig, abgelaufen oder wurde schon benutzt. Bitte um einen neuen.", "error")
        return redirect(url_for("login"))
    if request.method == "POST":
        password = request.form.get("password", "")
        if len(password) < 10:
            flash("Das Passwort muss mindestens 10 Zeichen lang sein.", "error")
        elif password != request.form.get("password2", ""):
            flash("Die Passwoerter stimmen nicht ueberein.", "error")
        else:
            # Neues Passwort, alle offenen Links verbrauchen, alte Sitzungen abmelden
            db.execute("UPDATE users SET pw_hash = ?, session_version = session_version + 1 WHERE id = ?",
                       (generate_password_hash(password), row["user_id"]))
            db.execute("UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                       (now().isoformat(), row["user_id"]))
            db.commit()
            session.clear()
            flash("Passwort geaendert. Du kannst dich jetzt anmelden.", "ok")
            return redirect(url_for("login"))
    return render_template("reset.html", username=row["username"])


def current_sheet():
    """Vom Admin gewaehlter Etikettenbogen (Schluessel aus printing.SHEETS)."""
    row = get_db().execute("SELECT value FROM settings WHERE key = 'sheet'").fetchone()
    return row["value"] if row and row["value"] in printing.SHEETS else printing.DEFAULT_SHEET


# ---------------------------------------------------------------- Upload
@app.route("/")
@login_required
def index():
    user = current_user()
    uploads = get_db().execute(
        "SELECT * FROM uploads WHERE user_id = ? AND copy_of IS NULL ORDER BY created_at DESC LIMIT 50", (user["id"],)
    ).fetchall()
    remaining = None if user["is_admin"] else max(0, WEEKLY_QUOTA - used_this_week(user["id"]))
    return render_template("index.html", uploads=uploads, remaining=remaining,
                           quota=WEEKLY_QUOTA, max_mb=MAX_UPLOAD_MB,
                           label_mm=tuple(printing.SHEETS[current_sheet()][k] for k in ("w", "h", "inset")))


def vector_kind(head):
    """'pdf' oder 'svg', wenn die Datei eine Vektorgrafik ist (am Inhalt erkannt, nicht am Namen)."""
    if b"%PDF-" in head[:1024]:
        return "pdf"
    start = head[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if start.startswith(b"<") and b"<svg" in start:
        return "svg"
    return None


def rasterize_vector(data, kind):
    """Erste Seite einer PDF/SVG auf den Inhalt zuschneiden und gestochen scharf rastern.

    Eine Acrobat-Unterschrift liegt oft klein auf einer ganzen A4-Seite: erst grob rendern und den
    Inhalt suchen, dann nur diesen Ausschnitt mit MAX_SIDE Pixeln (laengste Seite) neu rendern.
    Ergebnis ist RGBA mit transparentem Hintergrund; beim Druck wird es auf Weiss gelegt.
    """
    with pymupdf.open(stream=data, filetype=kind) as doc:
        if doc.page_count < 1:
            raise ValueError("leeres Dokument")
        page = doc[0]
        page.remove_rotation()  # gedrehte PDF-Seiten: Ausschnitt-Koordinaten = Bildkoordinaten
        area = page.rect
        if area.is_empty:
            raise ValueError("Seite ohne Groesse")
        z = 800 / max(area.width, area.height)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=True)
        probe = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
        ink = Image.alpha_composite(Image.new("RGBA", probe.size, "white"), probe).convert("L")
        box = ink.point(lambda v: 255 if v < 247 else 0).getbbox()  # alles, was nicht (fast) weiss ist
        if not box:
            raise ValueError("nichts zu sehen")
        clip = pymupdf.Rect(area.x0 + (box[0] - 2) / z, area.y0 + (box[1] - 2) / z,
                            area.x0 + (box[2] + 2) / z, area.y0 + (box[3] + 2) / z) & area
        z = (MAX_SIDE - 1) / max(clip.width, clip.height)  # MuPDF rundet angeschnittene Pixel auf
        pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), clip=clip, alpha=True)
        return Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)


@app.route("/hochladen", methods=["POST"])
@login_required
def upload():
    user = current_user()
    # shortcut: erst zaehlen, spaeter einfuegen; gleichzeitige Uploads koennen das Kontingent um
    # (Worker - 1) ueberschreiten, bei 2 Workern also um 1 Bild. Erst bei mehr Workern atomar machen.
    if not user["is_admin"] and used_this_week(user["id"]) >= WEEKLY_QUOTA:
        flash(f"Dein Kontingent von {WEEKLY_QUOTA} Bildern ist diese Woche aufgebraucht. Ab Montag geht es weiter.", "error")
        return redirect(url_for("index"))

    file = request.files.get("bild")
    if not file or not file.filename:
        flash("Bitte ein Bild auswaehlen.", "error")
        return redirect(url_for("index"))

    # Gleiches Bild nochmal? Erst wieder erlaubt, wenn das erste gedruckt oder abgelehnt ist
    digest = hashlib.sha256(file.stream.read()).hexdigest()
    file.stream.seek(0)
    if get_db().execute("SELECT 1 FROM uploads WHERE user_id = ? AND sha256 = ? AND status IN ('wartet', 'freigegeben')",
                        (user["id"], digest)).fetchone():
        flash("Dieses Bild hast du schon geschickt, es wartet noch auf Freigabe.", "error")
        return redirect(url_for("index"))

    name = f"{uuid.uuid4().hex}.png"
    target = os.path.join(UPLOAD_DIR, name)
    data = file.stream.read()
    kind = vector_kind(data)
    try:
        if kind:
            # Vektorgrafik (z. B. Unterschrift): nur als Pixelbild gespeichert, das Original (mit
            # eventuellen Skripten oder Links) wird nie ausgeliefert
            img = rasterize_vector(data, kind)
        else:
            with Image.open(io.BytesIO(data)) as probe:
                fmt = probe.format
                probe.verify()
            if fmt not in ALLOWED_FORMATS:
                raise UnidentifiedImageError
            img = Image.open(io.BytesIO(data))
            img.seek(0)  # bei GIF nur das erste Bild
            if img.mode not in ("RGB", "RGBA", "L", "LA"):
                img = img.convert("RGBA")
            # Fuer Etiketten reichen MAX_SIDE Pixel; spart Platz und Rechenzeit auf dem Celeron.
            # Erst verkleinern (JPEG wird dann gleich klein dekodiert), dann drehen: spart viel RAM.
            img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            img = ImageOps.exif_transpose(img)
        # Neu als PNG speichern: entfernt Metadaten (z. B. GPS) und eventuelle Schadinhalte.
        # Erst in eine Temp-Datei, damit bei einem Abbruch keine halbe Datei liegen bleibt.
        img.save(target + ".tmp", "PNG", compress_level=6)
        os.replace(target + ".tmp", target)
    except Exception:  # Datei vom Nutzer: jeder Lese- oder Renderfehler heisst "kein gueltiges Bild"
        app.logger.info("Upload abgelehnt", exc_info=True)
        flash(f"Die Datei ist kein gueltiges Bild (erlaubt: {ALLOWED_TEXT}).", "error")
        return redirect(url_for("index"))

    db = get_db()
    db.execute(
        "INSERT INTO uploads (user_id, filename, sha256, created_at) VALUES (?, ?, ?, ?)",
        (user["id"], name, digest, now().isoformat()),
    )
    db.commit()
    flash("Hochgeladen! Das Bild wartet jetzt auf Freigabe.", "ok")
    return redirect(url_for("index"))


@app.route("/bild/<int:upload_id>")
@login_required
def image(upload_id):
    row = get_db().execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone()
    user = current_user()
    if row is None or (row["user_id"] != user["id"] and not user["is_admin"]):
        abort(404)
    return send_from_directory(UPLOAD_DIR, row["filename"], max_age=3600)


# ---------------------------------------------------------------- Admin
@app.route("/admin")
@admin_required
def admin():
    db = get_db()
    pending = db.execute(
        "SELECT u.*, us.username FROM uploads u JOIN users us ON us.id = u.user_id "
        "WHERE u.status = 'wartet' ORDER BY u.created_at"
    ).fetchall()
    queued = sheet_queue(db)
    recent = db.execute(
        "SELECT u.*, us.username FROM uploads u JOIN users us ON us.id = u.user_id "
        "WHERE u.status IN ('abgelehnt', 'gedruckt') ORDER BY u.decided_at DESC LIMIT 30"
    ).fetchall()
    invites = []
    for i in db.execute(
        "SELECT i.*, us.username FROM invites i LEFT JOIN users us ON us.id = i.used_by "
        "ORDER BY i.created_at DESC LIMIT 30"
    ):
        if i["used_by"] or i["used_at"]:
            state = "benutzt"
        elif i["revoked_at"]:
            state = "zurueckgezogen"
        elif is_expired(i["expires_at"]):
            state = "abgelaufen"
        else:
            state = "offen"
        invites.append({**dict(i), "state": state})
    users = db.execute(
        "SELECT us.*, (SELECT COUNT(*) FROM uploads WHERE user_id = us.id AND copy_of IS NULL) AS upload_count "
        "FROM users us ORDER BY us.username"
    ).fetchall()
    return render_template("admin.html", pending=pending, recent=recent, invites=invites, users=users,
                           queued=queued, per_sheet=printing.LABELS_PER_SHEET,
                           start_label=start_label(request.args.get("start")),
                           rotated={row["id"] for row in queued[:printing.LABELS_PER_SHEET]
                                    if printing.image_needs_rotation(os.path.join(UPLOAD_DIR, row["filename"]))},
                           cols=printing.SHEET_COLS, sheet=current_sheet(), sheets=printing.SHEETS,
                           open_queue=bool(request.args.get("offen")),
                           link_minutes=int(LINK_TTL.total_seconds() // 60))


def start_label(value):
    """Erstes freies Etikett (1-24) aus Formular/URL; Unsinn faellt auf 1 zurueck."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 1
    return number if 1 <= number <= printing.LABELS_PER_SHEET else 1


def sheet_queue(db):
    """Freigegebene Bilder in Druckreihenfolge: per Drag & Drop sortierte zuerst, dann nach Freigabezeit."""
    return db.execute(
        "SELECT u.*, us.username FROM uploads u JOIN users us ON us.id = u.user_id "
        "WHERE u.status = 'freigegeben' ORDER BY u.queue_pos IS NULL, u.queue_pos, u.decided_at, u.id"
    ).fetchall()


@app.route("/admin/bogen/reihenfolge", methods=["POST"])
@admin_required
def reorder_sheet():
    """Neue Reihenfolge der eingereihten Bilder (Drag & Drop). Unbekannte IDs werden ignoriert,
    fehlende (z. B. gerade erst freigegebene) behalten ihre Reihenfolge und kommen dahinter."""
    db = get_db()
    queued = [row["id"] for row in sheet_queue(db)]
    wanted = []
    for part in request.form.get("order", "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) in queued and int(part) not in wanted:
            wanted.append(int(part))
    order = wanted + [i for i in queued if i not in wanted]
    db.executemany("UPDATE uploads SET queue_pos = ? WHERE id = ? AND status = 'freigegeben'",
                   list(enumerate(order)))
    db.commit()
    flash("Reihenfolge auf dem Bogen gespeichert.", "ok")
    start = start_label(request.form.get("start"))
    return redirect(url_for("admin", start=start) if start > 1 else url_for("admin"))


@app.route("/admin/bogen/format", methods=["POST"])
@admin_required
def set_sheet_format():
    """Welcher Etikettenbogen liegt ein? Gilt fuer Vorschau, Druck und den Editor beim Hochladen."""
    sheet = request.form.get("bogen")
    if sheet not in printing.SHEETS:
        abort(400)
    db = get_db()
    db.execute("INSERT INTO settings (key, value) VALUES ('sheet', ?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (sheet,))
    db.commit()
    flash(f"Etikettenbogen: {printing.SHEETS[sheet]['name']}.", "ok")
    start = start_label(request.form.get("start"))
    return redirect(url_for("admin", start=start) if start > 1 else url_for("admin"))


@app.route("/admin/bogen/<mode>", methods=["POST"])
@admin_required
def print_sheet(mode):
    """Bogen drucken (gewaehlter Etikettenbogen) oder Probedruck mit Etikettenumrissen auf Normalpapier."""
    if mode not in ("drucken", "probe"):
        abort(404)
    db = get_db()
    start = start_label(request.form.get("start"))
    free = printing.LABELS_PER_SHEET - start + 1  # ab Etikett start bis zum Ende des Bogens
    batch = sheet_queue(db)[:free]
    paths = [os.path.join(UPLOAD_DIR, row["filename"]) for row in batch]
    back = url_for("admin", start=start) if start > 1 else url_for("admin")
    sheet = current_sheet()
    if mode == "probe":
        try:
            job = printing.print_sheet(paths, "Probedruck Etikettenbogen", outlines=True, start=start - 1,
                                       sheet=sheet)
            flash(f"Probedruck ab Etikett {start} mit {len(paths)} Bild(ern) und Etikettenumrissen gesendet "
                  f"(Auftrag {job}). Normales Papier verwenden und gegen einen Etikettenbogen halten.", "ok")
        except (printing.PrintError, OSError) as exc:
            flash(f"Probedruck fehlgeschlagen: {exc}", "error")
        return redirect(back)

    if not batch:
        flash("Keine freigegebenen Bilder für einen Bogen.", "error")
        return redirect(back)
    # Erst beanspruchen, dann drucken: ein Doppelklick findet nichts mehr und druckt nicht doppelt
    ids = [row["id"] for row in batch]
    marks = ",".join("?" * len(ids))
    claimed = db.execute(f"UPDATE uploads SET status = 'gedruckt', decided_at = ? "
                         f"WHERE status = 'freigegeben' AND id IN ({marks})",
                         (now().isoformat(), *ids)).rowcount
    if claimed != len(ids):
        db.rollback()
        flash("Der Bogen wurde gerade schon gedruckt.", "error")
        return redirect(url_for("admin"))
    db.commit()
    try:
        job = printing.print_sheet(paths, f"Etikettenbogen ({len(paths)} Bilder)", start=start - 1, sheet=sheet)
        flash(f"Etikettenbogen ab Etikett {start} mit {len(paths)} Bild(ern) wird gedruckt (Auftrag {job}). "
              f"{free - len(paths)} freie Etiketten bleiben leer.", "ok")
    except Exception as exc:  # jeder Fehler (auch unerwartete): Bilder wieder einreihen, nichts geht verloren
        db.execute(f"UPDATE uploads SET status = 'freigegeben' WHERE id IN ({marks})", ids)
        db.commit()
        if not isinstance(exc, (printing.PrintError, OSError)):
            app.logger.exception("Bogendruck fehlgeschlagen")
        flash(f"Drucken fehlgeschlagen: {exc}. Die Bilder bleiben für den nächsten Bogen eingereiht.", "error")
    return redirect(url_for("admin"))


@app.route("/admin/bild/<int:upload_id>/<action>", methods=["POST"])
@admin_required
def decide(upload_id, action):
    new_status = {"freigeben": "freigegeben", "ablehnen": "abgelehnt", "gedruckt": "gedruckt",
                  "drucken": "freigegeben"}.get(action)
    if new_status is None:
        abort(404)
    db = get_db()
    row = db.execute("SELECT u.*, us.username FROM uploads u JOIN users us ON us.id = u.user_id WHERE u.id = ?",
                     (upload_id,)).fetchone()
    if row is None:
        abort(404)
    if action == "freigeben":
        # Nur ein Klick gewinnt: Doppelklick oder neu gesendetes Formular reiht nicht doppelt ein
        claimed = db.execute("UPDATE uploads SET status = 'freigegeben', decided_at = ?, queue_pos = NULL "
                             "WHERE id = ? AND status = 'wartet'",
                             (now().isoformat(), upload_id)).rowcount
        db.commit()
        if not claimed:
            flash("Dieses Bild wurde schon bearbeitet.", "error")
        else:
            flash(f"Bild von {row['username']} eingereiht: {len(sheet_queue(db))} von "
                  f"{printing.LABELS_PER_SHEET} Etiketten auf dem nächsten Bogen belegt.", "ok")
        return redirect(url_for("admin"))
    if action == "drucken":
        # Nochmal drucken = wieder für den nächsten Bogen einreihen
        flash(f"Bild von {row['username']} ist wieder für den nächsten Bogen eingereiht.", "ok")
    # queue_pos zuruecksetzen: wieder Eingereihte stellen sich hinten an
    db.execute("UPDATE uploads SET status = ?, decided_at = ?, queue_pos = NULL WHERE id = ?",
               (new_status, now().isoformat(), upload_id))
    db.commit()
    return redirect(admin_back())


def admin_back():
    """Zurueck zur Admin-Seite; kam die Aktion aus "Eingereihte Bilder", bleibt die Liste aufgeklappt."""
    if request.form.get("offen"):
        return url_for("admin", offen=1, _anchor="eingereiht")
    return url_for("admin")


@app.route("/admin/bilder/auswahl", methods=["POST"])
@admin_required
def decide_many():
    """Mehrere eingereihte Bilder auf einmal ablehnen oder als gedruckt markieren (Haekchen-Auswahl)."""
    new_status = {"ablehnen": "abgelehnt", "gedruckt": "gedruckt"}.get(request.form.get("action"))
    if new_status is None:
        abort(400)
    ids = sorted({int(i) for i in request.form.getlist("ids") if i.isdigit()})
    if not ids:
        flash("Keine Bilder ausgewählt.", "error")
        return redirect(admin_back())
    db = get_db()
    marks = ",".join("?" * len(ids))
    # nur Eingereihte: was inzwischen gedruckt oder abgelehnt wurde, bleibt unveraendert
    changed = db.execute(f"UPDATE uploads SET status = ?, decided_at = ?, queue_pos = NULL "
                         f"WHERE status = 'freigegeben' AND id IN ({marks})",
                         (new_status, now().isoformat(), *ids)).rowcount
    db.commit()
    flash(f"{changed} Bild(er) {'abgelehnt' if new_status == 'abgelehnt' else 'als gedruckt markiert'}.", "ok")
    return redirect(admin_back())


@app.route("/admin/bild/<int:upload_id>/kopien", methods=["POST"])
@admin_required
def add_copies(upload_id):
    """Bild zusaetzlich auf weitere Etiketten drucken: jede Kopie ist ein eigener Eintrag mit derselben
    Datei, kommt hinten auf den Bogen und laesst sich per Drag & Drop einzeln verschieben."""
    try:
        count = int(request.form.get("anzahl", "1"))
    except ValueError:
        count = 0
    if not 1 <= count < printing.LABELS_PER_SHEET:
        flash(f"Bitte 1 bis {printing.LABELS_PER_SHEET - 1} Kopien angeben.", "error")
        return redirect(admin_back())
    db = get_db()
    row = db.execute("SELECT * FROM uploads WHERE id = ? AND status IN ('freigegeben', 'gedruckt')",
                     (upload_id,)).fetchone()
    if row is None:
        flash("Kopien gehen nur von freigegebenen oder gedruckten Bildern.", "error")
        return redirect(admin_back())
    stamp = now().isoformat()
    db.executemany(
        "INSERT INTO uploads (user_id, filename, original_name, status, created_at, decided_at, copy_of) "
        "VALUES (?, ?, ?, 'freigegeben', ?, ?, ?)",
        [(row["user_id"], row["filename"], row["original_name"], row["created_at"], stamp,
          row["copy_of"] or row["id"])] * count)
    db.commit()
    flash(f"{count} Kopie(n) eingereiht: {len(sheet_queue(db))} Bild(er) warten auf den Bogen.", "ok")
    return redirect(admin_back())


def new_invite():
    """Einmal-Einladung anlegen (auch fuer manage.py); gibt Code und Ablaufzeit zurueck."""
    code, expires = secrets.token_urlsafe(9), now() + LINK_TTL
    db = get_db()
    db.execute("INSERT INTO invites (code, created_at, expires_at) VALUES (?, ?, ?)",
               (code, now().isoformat(), expires.isoformat()))
    db.commit()
    return code, expires


@app.route("/admin/einladung", methods=["POST"])
@admin_required
def create_invite():
    code, expires = new_invite()
    link = url_for("register", code=code, _external=True)
    flash(f"Neuer Einladungslink (gueltig bis {expires:%H:%M} Uhr, einmalig): {link}", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/einladung/<code>/zurueckziehen", methods=["POST"])
@admin_required
def revoke_invite(code):
    db = get_db()
    db.execute("UPDATE invites SET revoked_at = ? WHERE code = ? AND used_at IS NULL AND revoked_at IS NULL",
               (now().isoformat(), code))
    db.commit()
    flash("Einladung zurueckgezogen.", "ok")
    return redirect(url_for("admin"))


def target_user(user_id):
    """Nutzer fuer eine Admin-Aktion laden; das eigene Konto ist geschuetzt."""
    user = get_db().execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    if user["id"] == current_user()["id"]:
        flash("Das eigene Konto kannst du hier nicht aendern.", "error")
        return None
    return user


@app.route("/admin/nutzer/<int:user_id>/passwort-link", methods=["POST"])
@admin_required
def create_reset_link(user_id):
    user = target_user(user_id)
    if user:
        token = secrets.token_urlsafe(24)
        db = get_db()
        # Aeltere, noch offene Links dieses Nutzers verfallen
        db.execute("UPDATE password_resets SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                   (now().isoformat(), user["id"]))
        db.execute("INSERT INTO password_resets (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                   (hash_token(token), user["id"], now().isoformat(), (now() + LINK_TTL).isoformat()))
        db.commit()
        link = url_for("reset_password", token=token, _external=True)
        flash(f"Passwort-Link fuer {user['username']} (gueltig bis {(now() + LINK_TTL):%H:%M} Uhr, einmalig): {link}", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/nutzer/<int:user_id>/<action>", methods=["POST"])
@admin_required
def set_user_state(user_id, action):
    if action not in ("sperren", "entsperren"):
        abort(404)
    user = target_user(user_id)
    if user:
        db = get_db()
        if action == "sperren":
            # session_version erhoehen meldet den Nutzer sofort ueberall ab
            db.execute("UPDATE users SET disabled = 1, session_version = session_version + 1 WHERE id = ?", (user["id"],))
            flash(f"{user['username']} ist gesperrt und abgemeldet.", "ok")
        else:
            db.execute("UPDATE users SET disabled = 0 WHERE id = ?", (user["id"],))
            flash(f"{user['username']} ist wieder freigeschaltet.", "ok")
        db.commit()
    return redirect(url_for("admin"))


@app.route("/admin/nutzer/<int:user_id>/loeschen", methods=["POST"])
@admin_required
def delete_user(user_id):
    user = target_user(user_id)
    if user:
        db = get_db()
        # Kopien teilen sich die Datei mit dem Original, also jede Datei nur einmal
        files = {r["filename"] for r in db.execute("SELECT filename FROM uploads WHERE user_id = ?", (user["id"],))}
        db.execute("DELETE FROM uploads WHERE user_id = ?", (user["id"],))
        db.execute("UPDATE invites SET used_by = NULL WHERE used_by = ?", (user["id"],))
        db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        db.commit()
        for name in files:
            try:
                os.remove(os.path.join(UPLOAD_DIR, name))
            except FileNotFoundError:
                pass
        flash(f"{user['username']} und {len(files)} Bild(er) geloescht.", "ok")
    return redirect(url_for("admin"))


@app.errorhandler(413)
def too_large(_exc):
    flash(f"Die Datei ist zu gross (hoechstens {MAX_UPLOAD_MB} MB).", "error")
    return redirect(url_for("index"))


@app.route("/healthz")
def healthz():
    return "ok"


@app.template_filter("datum")
def format_date(value):
    if not value:
        return ""
    return dt.datetime.fromisoformat(value).strftime("%d.%m.%Y %H:%M")
