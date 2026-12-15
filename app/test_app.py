"""Tests fuer die wichtigsten Regeln. Laufen ohne Drucker, mit eigener Temp-Datenbank:

  docker compose run --rm --no-deps app python -m unittest -v test_app
"""
import io
import os
import re
import struct
import tempfile
import unittest

# Vor dem Import der App setzen: nie die echten Daten in /data anfassen
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test"
os.environ["COOKIE_SECURE"] = "0"
os.environ["WEEKLY_QUOTA"] = "3"
os.environ["MAX_UPLOAD_MB"] = "1"

from PIL import Image  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import app as webapp  # noqa: E402
import printing  # noqa: E402

PASSWORD = "richtig-langes-pw"


def png(color="red"):
    buf = io.BytesIO()
    Image.new("RGB", (20, 10), color).save(buf, "PNG")
    return buf.getvalue()


class AppTest(unittest.TestCase):
    def setUp(self):
        self.prints = []
        printing.print_image_a4 = lambda path, name: self.prints.append(path) or 1
        self.sheets = []  # (Pfade, mit Umrissen?) je gedrucktem Bogen
        printing.print_sheet = lambda paths, name, outlines=False, start=0, sheet=printing.DEFAULT_SHEET: (
            self.sheets.append((list(paths), outlines)) or self.starts.append(start) or self.formats.append(sheet) or 7)
        self.starts = []  # Start-Etikett (0 = oben links) je gedrucktem Bogen
        self.formats = []  # Etikettenbogen je gedrucktem Bogen
        with webapp.app.app_context():
            db = webapp.get_db()
            for table in ("uploads", "password_resets", "invites", "users", "settings"):
                db.execute(f"DELETE FROM {table}")
            for name, admin in (("admin", 1), ("freund", 0)):
                db.execute("INSERT INTO users (username, pw_hash, is_admin, created_at) VALUES (?, ?, ?, ?)",
                           (name, generate_password_hash(PASSWORD), admin, webapp.now().isoformat()))
            db.commit()

    def client(self, username=None):
        """Test-Client mit CSRF-Token, optional angemeldet."""
        c = webapp.app.test_client()
        c.get("/login")
        if username:
            c.post("/login", data={"username": username, "password": PASSWORD, "csrf": self.token(c)})
            c.get("/")  # neues CSRF-Token nach dem Login
        return c

    @staticmethod
    def token(c):
        with c.session_transaction() as s:
            return s["csrf"]

    def post(self, c, url, **data):
        return c.post(url, data={"csrf": self.token(c), **data}, content_type="multipart/form-data")

    def upload(self, c, data=None):
        return self.post(c, "/hochladen", bild=(io.BytesIO(data or png()), "bild.png"))

    def count(self, sql, *args):
        with webapp.app.app_context():
            return webapp.get_db().execute(sql, args).fetchone()[0]

    def test_post_without_csrf_is_rejected(self):
        self.assertEqual(webapp.app.test_client().post("/login").status_code, 400)

    def test_invite_works_once(self):
        exp = (webapp.now() + webapp.LINK_TTL).isoformat()
        with webapp.app.app_context():
            db = webapp.get_db()
            db.execute("INSERT INTO invites (code, created_at, expires_at) VALUES ('C1', ?, ?)", (exp, exp))
            db.commit()
        register = lambda name: self.post(self.client(), "/registrieren", code="C1", username=name,  # noqa: E731
                                          password=PASSWORD)
        self.assertIn("vergeben", register("Freund").get_data(as_text=True))  # Name belegt, Einladung bleibt
        self.assertEqual(register("alice").status_code, 302)
        self.assertIn("ungueltig", register("bob").get_data(as_text=True))
        self.assertEqual(self.count("SELECT COUNT(*) FROM users"), 3)

    def test_fourth_upload_in_week_is_refused(self):
        c = self.client("freund")
        for color in ("red", "green", "blue", "white"):
            self.upload(c, png(color))
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 3)

    def test_same_image_only_again_after_decision(self):
        c = self.client("freund")
        self.upload(c)
        self.upload(c)  # gleiches Bild sofort nochmal
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 1)
        self.post(self.client("admin"), f"/admin/bild/{self.count('SELECT id FROM uploads')}/ablehnen")
        self.upload(c)  # nach der Entscheidung wieder erlaubt
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 2)

    def test_too_large_upload_shows_message(self):
        c = self.client("freund")
        r = self.upload(c, b"x" * 2_000_000)
        self.assertEqual(r.status_code, 302)
        with c.session_transaction() as s:
            self.assertIn("zu gross", s["_flashes"][0][1])

    def test_approve_queues_once_sheet_prints_once(self):
        self.upload(self.client("freund"))
        uid = self.count("SELECT id FROM uploads")
        admin = self.client("admin")
        self.post(admin, f"/admin/bild/{uid}/freigeben")
        self.post(admin, f"/admin/bild/{uid}/freigeben")  # Doppelklick
        self.assertEqual((self.prints, self.sheets), ([], []))  # Freigabe druckt nicht, sie reiht ein
        self.assertEqual(self.count("SELECT status FROM uploads"), "freigegeben")
        self.post(admin, "/admin/bogen/drucken")
        self.post(admin, "/admin/bogen/drucken")  # Doppelklick: nichts mehr eingereiht
        self.assertEqual(len(self.sheets), 1)
        self.assertEqual((len(self.sheets[0][0]), self.sheets[0][1]), (1, False))
        self.assertEqual(self.count("SELECT status FROM uploads"), "gedruckt")
        self.post(admin, f"/admin/bild/{uid}/drucken")  # Nochmal auf Bogen
        self.assertEqual(self.count("SELECT status FROM uploads"), "freigegeben")

    def test_failed_sheet_keeps_images_queued(self):
        self.upload(self.client("freund"))
        admin = self.client("admin")
        self.post(admin, f"/admin/bild/{self.count('SELECT id FROM uploads')}/freigeben")

        def broken(paths, name, outlines=False, start=0, sheet=None):
            raise printing.PrintError("Drucker aus")
        printing.print_sheet = broken
        self.post(admin, "/admin/bogen/drucken")
        self.assertEqual(self.count("SELECT status FROM uploads"), "freigegeben")

        def crash(*args, **kwargs):  # unerwarteter Fehler darf Bilder auch nicht verschlucken
            raise RuntimeError("Bug")
        printing.print_sheet = crash
        self.assertEqual(self.post(admin, "/admin/bogen/drucken").status_code, 302)
        self.assertEqual(self.count("SELECT status FROM uploads"), "freigegeben")

    def test_probe_print_changes_nothing(self):
        self.upload(self.client("freund"))
        admin = self.client("admin")
        self.post(admin, f"/admin/bild/{self.count('SELECT id FROM uploads')}/freigeben")
        self.post(admin, "/admin/bogen/probe")
        self.assertEqual((len(self.sheets[0][0]), self.sheets[0][1]), (1, True))
        self.assertEqual(self.count("SELECT status FROM uploads"), "freigegeben")

    def test_sheet_takes_24_in_approval_order(self):
        admin = self.client("admin")
        with webapp.app.app_context():
            db = webapp.get_db()
            for i in range(26):
                db.execute("INSERT INTO uploads (user_id, filename, status, created_at, decided_at) "
                           "VALUES (2, ?, 'freigegeben', ?, ?)", (f"f{i:02d}.png", "2026-12-07T10:00:00+01:00",
                                                                  f"2026-12-07T10:{i:02d}:00+01:00"))
            db.commit()
        self.post(admin, "/admin/bogen/drucken")
        names = [os.path.basename(p) for p in self.sheets[0][0]]
        self.assertEqual(names, [f"f{i:02d}.png" for i in range(24)])
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE status = 'freigegeben'"), 2)

    def test_start_label_skips_used_labels(self):
        admin = self.client("admin")
        with webapp.app.app_context():
            db = webapp.get_db()
            for i in range(26):
                db.execute("INSERT INTO uploads (user_id, filename, status, created_at, decided_at) "
                           "VALUES (2, ?, 'freigegeben', ?, ?)", (f"f{i:02d}.png", "2026-12-07T10:00:00+01:00",
                                                                  f"2026-12-07T10:{i:02d}:00+01:00"))
            db.commit()
        page = admin.get("/admin?start=4").get_data(as_text=True)
        self.assertIn("21 von 21", page)  # 3 verbraucht -> 21 frei, alle belegt
        self.assertEqual(page.count('class="label used"'), 3)
        self.post(admin, "/admin/bogen/probe", start="4")
        self.post(admin, "/admin/bogen/drucken", start="4")
        self.assertEqual(self.starts, [3, 3])
        self.assertEqual(len(self.sheets[1][0]), 21)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE status = 'freigegeben'"), 5)
        self.post(admin, "/admin/bogen/drucken", start="99")  # Unsinn -> ab Etikett 1
        self.assertEqual(self.starts[-1], 0)
        self.assertIn("ab Etikett", admin.get("/admin?start=abc").get_data(as_text=True))

    def test_portrait_is_always_rotated_in_print_and_preview(self):
        self.assertTrue(printing.should_rotate(1000, 1040))   # auch knapp hochkant
        self.assertTrue(printing.should_rotate(923, 2000))
        self.assertFalse(printing.should_rotate(2000, 923))   # quer passt schon
        self.assertFalse(printing.should_rotate(500, 500))    # quadratisch bleibt
        for name, size in (("hoch.png", (300, 320)), ("quer.png", (320, 300))):
            Image.new("RGB", size, "black").save(os.path.join(webapp.UPLOAD_DIR, name))
        with webapp.app.app_context():
            db = webapp.get_db()
            for i, name in enumerate(("hoch.png", "quer.png")):
                db.execute("INSERT INTO uploads (user_id, filename, status, created_at, decided_at) "
                           "VALUES (2, ?, 'freigegeben', '2026-12-07T10:00:00+01:00', ?)",
                           (name, f"2026-12-07T10:0{i}:00+01:00"))
            db.commit()
        page = self.client("admin").get("/admin").get_data(as_text=True)
        self.assertEqual(page.count('class="rot"'), 1)  # nur das Hochformat-Bild
        out = Image.open(io.BytesIO(printing.render_sheet([os.path.join(webapp.UPLOAD_DIR, "hoch.png")])))
        bx0, by0, bx1, by1 = Image.eval(out, lambda v: 255 - v).getbbox()
        self.assertGreater(bx1 - bx0, by1 - by0)  # im Druck quer

    def test_render_sheet_with_start(self):
        path = os.path.join(os.environ["DATA_DIR"], "quer.png")
        Image.new("RGB", (400, 200), "black").save(path)
        page = Image.open(io.BytesIO(printing.render_sheet([path], start=3)))
        bx0, by0, bx1, by1 = Image.eval(page, lambda v: 255 - v).getbbox()
        lx0, ly0, lx1, ly1 = printing.label_box(3)  # Etikett 4 = Reihe 2, Spalte 1
        self.assertTrue(lx0 <= bx0 and ly0 <= by0 and bx1 <= lx1 and by1 <= ly1)
        with self.assertRaises(ValueError):
            printing.render_sheet([path] * 22, start=3)  # nur 21 frei
        with self.assertRaises(ValueError):
            printing.render_sheet([path], start=24)

    def test_sheet_layout_matches_avery_3475(self):
        # Etikett 1 oben links und Etikett 24 unten rechts laut Avery-Zweckform-3475-Vorlage
        self.assertEqual(printing.label_box(0), (0, printing._px(4.5), printing._px(70), printing._px(40.5)))
        x0, y0, x1, y1 = printing.label_box(23)
        self.assertEqual((x1, y1), (printing.A4[0], printing._px(292.5)))  # buendig am rechten Blattrand
        path = os.path.join(os.environ["DATA_DIR"], "hoch.png")
        Image.new("RGB", (100, 400), "black").save(path)  # Hochformat wird ins quere Etikett gedreht
        page = Image.open(io.BytesIO(printing.render_sheet([path])))
        self.assertEqual(page.size, printing.A4)
        bx0, by0, bx1, by1 = Image.eval(page, lambda v: 255 - v).getbbox()
        lx0, ly0, lx1, ly1 = printing.label_box(0)
        self.assertTrue(lx0 <= bx0 and ly0 <= by0 and bx1 <= lx1 and by1 <= ly1)  # bleibt im Etikett
        self.assertGreater(bx1 - bx0, by1 - by0)  # gedreht: breiter als hoch
        with self.assertRaises(ValueError):
            printing.render_sheet([path] * 25)

    def test_locked_user_is_logged_out(self):
        friend = self.client("freund")
        self.assertEqual(friend.get("/").status_code, 200)
        self.post(self.client("admin"), f"/admin/nutzer/{self.count('SELECT id FROM users WHERE username = ?', 'freund')}/sperren")
        self.assertEqual(friend.get("/").status_code, 302)

    def test_non_image_upload_is_refused(self):
        c = self.client("freund")
        self.assertEqual(self.upload(c, b"kein bild, nur text").status_code, 302)  # Meldung statt Absturz
        with c.session_transaction() as s:
            self.assertIn("kein gueltiges Bild", s["_flashes"][0][1])
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 0)

    def latest_upload(self):
        with webapp.app.app_context():
            name = webapp.get_db().execute("SELECT filename FROM uploads ORDER BY id DESC").fetchone()[0]
        with Image.open(os.path.join(webapp.UPLOAD_DIR, name)) as img:
            img.load()
        return img

    def test_pdf_signature_is_cropped_and_sharp(self):
        # Acrobat-Fall: kleine Unterschrift unten rechts auf einer leeren A4-Seite
        doc = webapp.pymupdf.open()
        page = doc.new_page(width=595, height=842)
        page.draw_line((400, 700), (520, 740), width=1.5)
        c = self.client("admin")
        self.post(c, "/hochladen", bild=(io.BytesIO(doc.tobytes()), "unterschrift.pdf"))
        img = self.latest_upload()
        self.assertEqual(img.mode, "RGBA")
        self.assertIn(max(img.size), (webapp.MAX_SIDE - 1, webapp.MAX_SIDE))  # nur der Strich, in voller Aufloesung
        self.assertAlmostEqual(img.width / img.height, 124 / 44, delta=0.4)  # 120 x 40 pt plus Rand
        self.assertEqual(img.getpixel((0, 0))[3], 0)  # Hintergrund bleibt transparent

    def test_svg_upload_becomes_png_without_script(self):
        svg = (b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
               b'<script>alert(1)</script><rect x="10" y="10" width="80" height="30" fill="black"/></svg>')
        c = self.client("admin")
        self.post(c, "/hochladen", bild=(io.BytesIO(svg), "logo.svg"))
        img = self.latest_upload()
        self.assertEqual(img.format, "PNG")
        self.assertIn(max(img.size), (webapp.MAX_SIDE - 1, webapp.MAX_SIDE))
        self.assertAlmostEqual(img.width / img.height, 84 / 34, delta=0.3)
        self.assertEqual(img.getpixel((img.width // 2, img.height // 2)), (0, 0, 0, 255))
        # wird auf dem Etikett eingepasst gedruckt
        x0, y0, x1, y1 = printing.label_box(0, inset=True)
        page = Image.open(io.BytesIO(printing.render_sheet([img.filename])))
        bx0, by0, bx1, by1 = Image.eval(page, lambda v: 255 - v).getbbox()
        self.assertTrue(x0 <= bx0 and y0 <= by0 and bx1 <= x1 and by1 <= y1)

    def test_broken_or_empty_vector_is_refused(self):
        c = self.client("admin")
        empty = webapp.pymupdf.open()
        empty.new_page()
        for data, fname in [(b"<svg kaputt", "a.svg"), (b"%PDF-1.7 Muell", "b.pdf"), (empty.tobytes(), "leer.pdf")]:
            self.post(c, "/hochladen", bild=(io.BytesIO(data), fname))
            with c.session_transaction() as s:
                self.assertIn("kein gueltiges Bild", s["_flashes"][-1][1], fname)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 0)

    def test_password_link_works_once_and_logs_out(self):
        friend = self.client("freund")
        admin = self.client("admin")
        self.post(admin, f"/admin/nutzer/{self.count('SELECT id FROM users WHERE username = ?', 'freund')}/passwort-link")
        with admin.session_transaction() as s:
            url = re.search(r"/passwort/\S+", s["_flashes"][-1][1]).group()
        c = self.client()
        new = {"password": "ganz-neues-passwort", "password2": "ganz-neues-passwort"}
        self.assertEqual(self.post(c, url, **new).status_code, 302)
        self.assertEqual(friend.get("/").status_code, 302)  # alte Sitzung abgemeldet
        c.get("/login")  # Reset leert die Sitzung, neues CSRF-Token holen
        self.post(c, "/login", username="freund", password=new["password"])
        self.assertEqual(c.get("/").status_code, 200)  # neues Passwort gilt
        c = self.client()
        self.post(c, url, password="noch-ein-passwort", password2="noch-ein-passwort")  # zweites Mal
        c.get("/login")  # Reset leert die Sitzung, neues CSRF-Token holen
        self.post(c, "/login", username="freund", password="noch-ein-passwort")
        self.assertEqual(c.get("/").status_code, 302)  # Link war verbraucht

    def test_friend_cannot_see_admin_or_other_images(self):
        self.upload(self.client("admin"))
        uid = self.count("SELECT id FROM uploads")
        friend = self.client("freund")
        self.assertEqual(friend.get("/admin").status_code, 403)
        self.assertEqual(friend.get(f"/bild/{uid}").status_code, 404)

    def queue_files(self, n, status="freigegeben"):
        """n Bilder direkt einreihen (f00.png, f01.png, ...), freigegeben in dieser Reihenfolge."""
        with webapp.app.app_context():
            db = webapp.get_db()
            for i in range(n):
                db.execute("INSERT INTO uploads (user_id, filename, status, created_at, decided_at) "
                           "VALUES (2, ?, ?, ?, ?)", (f"f{i:02d}.png", status, "2020-01-06T10:00:00+01:00",  # zaehlt nicht ins Kontingent
                                                     f"2026-12-07T10:{i:02d}:00+01:00"))
            db.commit()
            return [r[0] for r in db.execute("SELECT id FROM uploads ORDER BY id")]

    def printed_names(self):
        return [os.path.basename(p) for p in self.sheets[-1][0]]

    def test_drag_and_drop_order_is_printed(self):
        a, b, c = self.queue_files(3)
        admin = self.client("admin")
        # unbekannte, doppelte und kaputte IDs werden ignoriert, fehlende kommen dahinter
        r = self.post(admin, "/admin/bogen/reihenfolge", order=f"{c},999,x,{c},{a}", start="4")
        self.assertEqual(r.headers["Location"], "/admin?start=4")
        self.post(admin, "/admin/bogen/probe")
        self.assertEqual(self.printed_names(), ["f02.png", "f00.png", "f01.png"])
        self.assertIn(b'data-queue="%d,%d,%d"' % (c, a, b), admin.get("/admin").data)

    def test_newly_queued_images_go_behind_sorted_ones(self):
        a, b, c = self.queue_files(3)
        admin = self.client("admin")
        self.post(admin, "/admin/bogen/reihenfolge", order=f"{c},{b},{a}")
        self.upload(self.client("freund"))
        new = self.count("SELECT MAX(id) FROM uploads")
        self.post(admin, f"/admin/bild/{new}/freigeben")
        self.post(admin, f"/admin/bild/{c}/ablehnen")
        self.post(admin, f"/admin/bild/{c}/drucken")  # "Nochmal auf Bogen" stellt sich hinten an
        self.post(admin, "/admin/bogen/probe")
        names = self.printed_names()
        self.assertEqual(names[:2], ["f01.png", "f00.png"])  # Sortierte bleiben vorne
        self.assertEqual(len(names), 4)
        self.assertIn("f02.png", names[2:])  # neu und wieder Eingereihte dahinter (gleiche Sekunde -> nach ID)

    def test_failed_print_keeps_sorted_order(self):
        a, b = self.queue_files(2)
        admin = self.client("admin")
        self.post(admin, "/admin/bogen/reihenfolge", order=f"{b},{a}")

        def broken(*args, **kwargs):
            raise printing.PrintError("aus")
        printing.print_sheet = broken
        self.post(admin, "/admin/bogen/drucken")
        printing.print_sheet = lambda paths, name, outlines=False, start=0, sheet=None: self.sheets.append((list(paths), outlines))
        self.post(admin, "/admin/bogen/drucken")
        self.assertEqual(self.printed_names(), ["f01.png", "f00.png"])

    def test_only_admin_can_reorder(self):
        a, b = self.queue_files(2)
        friend = self.client("freund")
        self.assertEqual(self.post(friend, "/admin/bogen/reihenfolge", order=f"{b},{a}").status_code, 403)
        self.assertEqual(self.client().post("/admin/bogen/reihenfolge", data={"order": f"{b},{a}"}).status_code, 400)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE queue_pos IS NOT NULL"), 0)

    def test_herma_layout_still_matches_stencil(self):
        # alter Bogen HERMA 9532, Masse aus der Stanzvorlage
        box = lambda i: printing.label_box(i, sheet="herma9532")
        self.assertEqual(box(0), (printing._px(7.21), printing._px(12.9), printing._px(70.71), printing._px(46.8)))
        self.assertEqual(box(23)[2:], (printing._px(202.79), printing._px(284.1)))
        path = os.path.join(os.environ["DATA_DIR"], "quer.png")
        Image.new("RGB", (400, 100), "black").save(path)
        page = Image.open(io.BytesIO(printing.render_sheet([path], start=23, sheet="herma9532")))
        bx0, by0, bx1, by1 = Image.eval(page, lambda v: 255 - v).getbbox()
        lx0, ly0, lx1, ly1 = printing.label_box(23, inset=True, sheet="herma9532")
        self.assertTrue(lx0 <= bx0 and ly0 <= by0 and bx1 <= lx1 and by1 <= ly1)

    def test_admin_switches_sheet_format(self):
        admin, friend = self.client("admin"), self.client("freund")
        self.queue_files(2)
        self.assertIn(b"Avery Zweckform 3475, 70 \xc3\x97 36 mm", admin.get("/admin").data)
        r = self.post(admin, "/admin/bogen/format", bogen="herma9532", start="3")
        self.assertEqual(r.headers["Location"], "/admin?start=3")
        page = admin.get("/admin").data
        self.assertIn(b"HERMA 9532, 63,5 \xc3\x97 33,9 mm", page)
        self.assertIn(b'class="sheet herma9532"', page)
        self.assertIn(b'data-label="63.5,33.9,1.5"', friend.get("/").data)  # Editor nutzt denselben Bogen
        self.post(admin, "/admin/bogen/probe")
        self.post(admin, "/admin/bogen/drucken")
        self.assertEqual(self.formats, ["herma9532", "herma9532"])
        self.assertEqual(self.post(admin, "/admin/bogen/format", bogen="quatsch").status_code, 400)
        self.assertEqual(self.post(friend, "/admin/bogen/format", bogen="avery3475").status_code, 403)
        self.post(admin, "/admin/bogen/format", bogen="avery3475")
        self.assertIn(b'data-label="70.0,36.0,4.0"', friend.get("/").data)

    def test_several_queued_images_at_once(self):
        a, b, c, d = self.queue_files(4)
        waiting = self.queue_files(1, status="wartet")[-1]
        admin = self.client("admin")
        r = self.post(admin, "/admin/bilder/auswahl", action="ablehnen", ids=[str(a), str(c), str(waiting), "x"], offen="1")
        self.assertEqual(r.headers["Location"], "/admin?offen=1#eingereiht")  # Liste bleibt aufgeklappt
        self.post(admin, "/admin/bilder/auswahl", action="gedruckt", ids=[str(b)], offen="1")
        status = lambda i: self.count("SELECT status FROM uploads WHERE id = ?", i)
        self.assertEqual([status(i) for i in (a, b, c, d, waiting)],
                         ["abgelehnt", "gedruckt", "abgelehnt", "freigegeben", "wartet"])  # Wartende bleiben
        self.assertIn(b'<details id="eingereiht" open>', admin.get("/admin?offen=1").data)
        self.assertIn(b"Keine Bilder", self.flash_after(admin, "/admin/bilder/auswahl", action="ablehnen"))
        self.assertEqual(self.post(admin, "/admin/bilder/auswahl", action="loeschen", ids=[str(d)]).status_code, 400)
        friend = self.client("freund")
        self.post(friend, "/admin/bilder/auswahl", action="ablehnen", ids=[str(d)])
        self.assertEqual(status(d), "freigegeben")
        # Einzelaktion aus der Liste haelt sie ebenfalls offen
        r = self.post(admin, f"/admin/bild/{d}/ablehnen", offen="1")
        self.assertEqual(r.headers["Location"], "/admin?offen=1#eingereiht")

    def flash_after(self, c, url, **data):
        self.post(c, url, **data)
        with c.session_transaction() as s:
            return s["_flashes"][-1][1].encode()

    def test_upload_page_knows_label_size_and_accepts_jpeg(self):
        friend = self.client("freund")
        self.assertIn(b'data-label="70.0,36.0,4.0"', friend.get("/").data)
        buf = io.BytesIO()
        Image.new("RGB", (900, 438), "white").save(buf, "JPEG", quality=92)  # wie der Editor es schickt
        self.post(friend, "/hochladen", bild=(io.BytesIO(buf.getvalue()), "katze-sticker.jpg"))
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 1)

    def test_admin_prints_copies_on_separate_labels(self):
        friend = self.client("freund")
        self.upload(friend)
        uid = self.count("SELECT id FROM uploads")
        admin = self.client("admin")
        self.post(admin, f"/admin/bild/{uid}/kopien", anzahl="2")  # wartet noch: keine Kopie
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 1)
        self.post(admin, f"/admin/bild/{uid}/freigeben")
        for bad in ("0", "24", "x"):
            self.post(admin, f"/admin/bild/{uid}/kopien", anzahl=bad)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 1)
        self.post(admin, f"/admin/bild/{uid}/kopien", anzahl="2")
        copy = self.count("SELECT MAX(id) FROM uploads")
        self.post(admin, f"/admin/bild/{copy}/kopien", anzahl="1")  # Kopie einer Kopie zeigt aufs Original
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE copy_of = ?", uid), 3)
        self.post(admin, "/admin/bogen/drucken")
        paths = self.sheets[-1][0]
        self.assertEqual(len(paths), 4)
        self.assertEqual(len(set(paths)), 1)  # gleiche Datei auf 4 Etiketten
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads WHERE status = 'gedruckt'"), 4)
        # Fuer den Freund zaehlt nur sein eigenes Bild: Kontingent und Sticker-Buch unveraendert
        page = friend.get("/").data.decode()
        self.assertEqual(page.count('src="/bild/'), 1)
        self.assertIn('<span class="big">2</span>', page)

    def test_only_admin_can_add_copies(self):
        (uid,) = self.queue_files(1)
        friend = self.client("freund")
        self.assertEqual(self.post(friend, f"/admin/bild/{uid}/kopien", anzahl="3").status_code, 403)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 1)

    def test_deleting_user_removes_shared_file_once(self):
        self.upload(self.client("freund"))
        uid = self.count("SELECT id FROM uploads")
        admin = self.client("admin")
        self.post(admin, f"/admin/bild/{uid}/freigeben")
        self.post(admin, f"/admin/bild/{uid}/kopien", anzahl="3")
        name = self.count("SELECT filename FROM uploads WHERE id = ?", uid)
        r = self.post(admin, "/admin/nutzer/2/loeschen")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.count("SELECT COUNT(*) FROM uploads"), 0)
        self.assertFalse(os.path.exists(os.path.join(webapp.UPLOAD_DIR, name)))
        self.assertIn("1 Bild(er)", admin.get("/admin").data.decode())


class IppTest(unittest.TestCase):
    def test_parse_job_id(self):
        response = (struct.pack(">BBHI", 2, 0, 0x0000, 1) + b"\x01"
                    + printing._attr(0x47, "attributes-charset", "utf-8")
                    + b"\x02" + printing._attr(0x21, "job-id", struct.pack(">i", 42))
                    + printing._attr(0x21, "job-id-x", struct.pack(">i", 7)) + b"\x03")
        self.assertEqual(printing._parse_job_id(response), 42)
        self.assertIsNone(printing._parse_job_id(b"\x02\x00\x00\x00"))


class RedirectTest(unittest.TestCase):
    def test_safe_next_only_allows_same_site_paths(self):
        with webapp.app.test_request_context():
            self.assertEqual(webapp.safe_next("/hochladen"), "/hochladen")
            # Fremde Ziele (auch per Backslash, den der Browser zu "/" macht) landen auf der Startseite
            for bad in ("//evil.example", "/\\evil.example", "https://evil.example", "", None):
                self.assertEqual(webapp.safe_next(bad), webapp.url_for("index"))


if __name__ == "__main__":
    unittest.main()
