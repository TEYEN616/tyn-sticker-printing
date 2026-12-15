"""Druck: Bild auf eine A4-Seite setzen und per IPP an den CUPS-Container schicken."""
import http.client
import io
import os
import struct

from PIL import Image, ImageDraw, ImageOps

CUPS_HOST = os.environ.get("CUPS_HOST", "cups")
CUPS_PORT = int(os.environ.get("CUPS_PORT", "631"))
PRINTER = os.environ.get("PRINTER_NAME", "Laser")

DPI = 300
A4 = (2480, 3508)               # 210 x 297 mm bei 300 dpi
MARGIN = round(10 / 25.4 * DPI)  # 10 mm Rand rundherum


class PrintError(Exception):
    pass


def _load_gray(path):
    """Bild laden, Transparenz auf Weiss legen, in Graustufen (der Drucker ist schwarz-weiss)."""
    with Image.open(path) as src:
        img = src.convert("RGBA")
    white = Image.new("RGBA", img.size, (255, 255, 255, 255))
    return Image.alpha_composite(white, img).convert("L")


def render_a4(path):
    """Bild zentriert und so gross wie moeglich auf A4 (hochkant) setzen, in Graustufen."""
    img = _load_gray(path)
    # Querformat drehen, damit es das Blatt besser ausnutzt
    if img.width > img.height:
        img = img.rotate(90, expand=True)
    box = (A4[0] - 2 * MARGIN, A4[1] - 2 * MARGIN)
    img = ImageOps.contain(img, box, Image.Resampling.LANCZOS)
    page = Image.new("L", A4, 255)
    page.paste(img, ((A4[0] - img.width) // 2, (A4[1] - img.height) // 2))
    out = io.BytesIO()
    page.save(out, "PNG", dpi=(DPI, DPI))
    return out.getvalue()


def _attr(tag, name, value):
    n = name.encode()
    v = value if isinstance(value, bytes) else str(value).encode()
    return bytes([tag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(v)) + v


def _parse_job_id(data):
    """job-id aus einer IPP-Antwort lesen (Integer-Attribut)."""
    marker = _attr(0x21, "job-id", b"")[:-2]  # Tag + Namenslaenge + Name
    pos = data.find(marker)
    if pos < 0:
        return None
    pos += len(marker)
    length = struct.unpack(">H", data[pos:pos + 2])[0]
    return int.from_bytes(data[pos + 2:pos + 2 + length], "big")


def print_png(document, job_name):
    """PNG an CUPS senden. Gibt die Auftragsnummer zurueck oder wirft PrintError."""
    uri = f"ipp://{CUPS_HOST}:{CUPS_PORT}/printers/{PRINTER}"
    request = (
        struct.pack(">BBHI", 2, 0, 0x0002, 1) + b"\x01"
        + _attr(0x47, "attributes-charset", "utf-8")
        + _attr(0x48, "attributes-natural-language", "de")
        + _attr(0x45, "printer-uri", uri)
        + _attr(0x42, "requesting-user-name", "sticker-print")
        + _attr(0x42, "job-name", job_name[:100])
        + _attr(0x49, "document-format", "image/png")
        + b"\x02"
        + _attr(0x44, "print-scaling", "none")
        + _attr(0x44, "media", "iso_a4_210x297mm")
        + b"\x03" + document
    )
    try:
        conn = http.client.HTTPConnection(CUPS_HOST, CUPS_PORT, timeout=30)
        conn.request("POST", f"/printers/{PRINTER}", request, {"Content-Type": "application/ipp"})
        resp = conn.getresponse()
        data = resp.read()
    except OSError as exc:
        raise PrintError(f"Druckdienst nicht erreichbar ({exc})") from exc
    if resp.status != 200 or len(data) < 4:
        raise PrintError(f"Druckdienst antwortet mit HTTP {resp.status}")
    status = struct.unpack(">H", data[2:4])[0]
    if status > 0x00FF:  # 0x0000-0x00FF = erfolgreich
        raise PrintError(f"Druckauftrag abgelehnt (IPP-Status {status:#06x})")
    return _parse_job_id(data)


def print_image_a4(path, job_name):
    return print_png(render_a4(path), job_name)


# --------------------------------------------------------------- Etikettenbogen
# Waehlbare A4-Etikettenboegen, beide 3 Spalten x 8 Reihen (Masse in mm).
# inset = Abstand des Bildes zum Etikettenrand, damit Druckerversaetze nicht abschneiden.
SHEET_COLS, SHEET_ROWS = 3, 8
LABELS_PER_SHEET = SHEET_COLS * SHEET_ROWS
SHEETS = {
    # ohne Zwischenraeume, Rand oben/unten 4,5, links/rechts 0 (3*70 = 210, 4,5 + 8*36 + 4,5 = 297).
    # 4 mm Abstand (Avery-Empfehlung) haelt die aeusseren Spalten aus dem unbedruckbaren Blattrand.
    "avery3475": {"name": "Avery Zweckform 3475", "w": 70.0, "h": 36.0,
                  "left": 0.0, "top": 4.5, "gap_x": 0.0, "gap_y": 0.0, "inset": 4.0},
    # Outdoor-Folie; Masse aus der HERMA-Stanzvorlage 9532_SV.pdf (3*63,5 + 2*2,54 + 2*7,21 = 210)
    "herma9532": {"name": "HERMA 9532", "w": 63.5, "h": 33.9,
                  "left": 7.21, "top": 12.9, "gap_x": 2.54, "gap_y": 0.0, "inset": 1.5},
}
DEFAULT_SHEET = "avery3475"
# Feinjustierung, falls der Drucker das Bild verschoben druckt (positiv = nach rechts/unten)
OFFSET_X_MM = float(os.environ.get("PRINT_OFFSET_X_MM", "0"))
OFFSET_Y_MM = float(os.environ.get("PRINT_OFFSET_Y_MM", "0"))


def _px(mm):
    return round(mm / 25.4 * DPI)


def label_box(index, inset=False, sheet=DEFAULT_SHEET):
    """Pixel-Rechteck (x0, y0, x1, y1) von Etikett Nr. index (zeilenweise, oben links = 0).

    inset=True: nur der Bereich fuers Bild (Etikett minus Abstand zum Rand)."""
    s = SHEETS[sheet]
    pad = s["inset"] if inset else 0.0
    row, col = divmod(index, SHEET_COLS)
    x = s["left"] + col * (s["w"] + s["gap_x"]) + OFFSET_X_MM + pad
    y = s["top"] + row * (s["h"] + s["gap_y"]) + OFFSET_Y_MM + pad
    return (_px(x), _px(y), _px(x + s["w"] - 2 * pad), _px(y + s["h"] - 2 * pad))


def should_rotate(width, height, box_w=SHEETS[DEFAULT_SHEET]["w"], box_h=SHEETS[DEFAULT_SHEET]["h"]):
    """Bild drehen, wenn seine Ausrichtung nicht zum Etikett passt (Hochformat auf querem Etikett).

    Dieselbe Regel nutzt die Vorschau auf der Admin-Seite, damit sie dem Druck entspricht.
    """
    return (height > width) != (box_h > box_w)


def _fit_into(img, box_w, box_h):
    """So gross wie moeglich ohne Verzerrung; Hochformat wird um 90 Grad gegen den Uhrzeigersinn gedreht."""
    if should_rotate(img.width, img.height, box_w, box_h):
        img = img.rotate(90, expand=True)
    return ImageOps.contain(img, (box_w, box_h), Image.Resampling.LANCZOS)


def image_needs_rotation(path):
    """Fuer die Vorschau: liest nur die Bildgroesse, nicht das ganze Bild."""
    try:
        with Image.open(path) as img:
            return should_rotate(img.width, img.height)
    except OSError:
        return False


def render_sheet(paths, outlines=False, start=0, sheet=DEFAULT_SHEET):
    """Bilder auf einen Etikettenbogen (SHEETS) setzen, zeilenweise ab Etikett Nr. start (0 = oben links).

    start > 0: die ersten Etiketten sind schon verbraucht und bleiben frei.
    outlines=True zeichnet zusaetzlich die Etikettenumrisse - fuer einen Probedruck auf Normalpapier;
    verbrauchte Etiketten werden dabei durchgekreuzt.
    """
    if not 0 <= start < LABELS_PER_SHEET:
        raise ValueError("Start-Etikett ausserhalb des Bogens")
    if len(paths) > LABELS_PER_SHEET - start:
        raise ValueError("zu viele Bilder fuer die freien Etiketten")
    page = Image.new("L", A4, 255)
    for offset, path in enumerate(paths):
        x0, y0, x1, y1 = label_box(start + offset, inset=True, sheet=sheet)
        img = _fit_into(_load_gray(path), x1 - x0, y1 - y0)
        page.paste(img, (x0 + (x1 - x0 - img.width) // 2, y0 + (y1 - y0 - img.height) // 2))
    if outlines:
        draw = ImageDraw.Draw(page)
        for index in range(LABELS_PER_SHEET):
            box = label_box(index, sheet=sheet)
            draw.rounded_rectangle(box, radius=_px(2), outline=128, width=3)
            if index < start:
                draw.line(box, fill=160, width=3)
                draw.line((box[0], box[3], box[2], box[1]), fill=160, width=3)
    out = io.BytesIO()
    page.save(out, "PNG", dpi=(DPI, DPI))
    return out.getvalue()


def print_sheet(paths, job_name, outlines=False, start=0, sheet=DEFAULT_SHEET):
    return print_png(render_sheet(paths, outlines, start, sheet), job_name)
