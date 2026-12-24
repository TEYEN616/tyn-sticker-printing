<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.png">
  <img alt="TYN Sticker Printing – Stickerdruck." src="docs/banner-light.png">
</picture>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-Flask-1d1d1f?style=flat-square&logo=python&logoColor=white">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-1d1d1f?style=flat-square&logo=docker&logoColor=white">
  <img alt="nginx" src="https://img.shields.io/badge/nginx-HTTPS-1d1d1f?style=flat-square&logo=nginx&logoColor=white">
  <img alt="CUPS" src="https://img.shields.io/badge/CUPS-IPP_Everywhere-1d1d1f?style=flat-square">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-33_grün-248a3d?style=flat-square">
</p>

<p align="center">
  Eine kleine Web-App auf meinem Homeserver: Freunde laden ein Bild hoch, ich gebe es frei,<br>
  und es kommt als schwarz-weißer Sticker auf einen Avery-Zweckform-Etikettenbogen aus meinem Laserdrucker.
</p>

---

## So funktioniert's

|  |  |  |
| :---: | :---: | :---: |
| **1 · Hochladen** | **2 · Freigeben** | **3 · Drucken** |
| Bild auswählen und im Etikettenrahmen zuschneiden, direkt am Handy. | Nichts wird gedruckt, bevor ich es freigegeben habe. | 24 Sticker pro Bogen, Reihenfolge per Drag & Drop. |
| <img src="docs/editor-mobil.png" width="240" alt="Bild-Editor am Handy"> | <img src="docs/sticker-buch-light.png" width="300" alt="Sticker-Buch mit Status"> | <img src="docs/admin-bogen-light.png" width="200" alt="Vorschau des Etikettenbogens"> |

## Das Sticker-Buch

Jeder Freund sieht seine Bilder als eingeklebte Sticker, mit Status von *wartet auf Freigabe* bis *gedruckt*. Hell- und Dunkelmodus folgen dem Gerät.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/sticker-buch-dark.png">
  <img alt="Sticker-Buch" src="docs/sticker-buch-light.png">
</picture>

## Was drin steckt

- **Einladung statt offener Registrierung:** Einmal-Links, 1 Stunde gültig, jederzeit zurückziehbar
- **Kontingent:** 3 Bilder pro Woche und Person, serverseitig geprüft
- **Bild-Editor im Browser:** verschieben, zoomen, drehen, genau im Format 70 × 36 mm
- **Vektor-Upload:** SVG und PDF (z. B. eine Unterschrift) werden scharf gerastert und auf den Inhalt zugeschnitten
- **Zwei Bogenformate:** Avery Zweckform 3475 (70 × 36 mm) oder HERMA 9532 (63,5 × 33,9 mm), im Admin umschaltbar
- **Mehrfachauswahl:** eingereihte Bilder per Häkchen gesammelt ablehnen oder als gedruckt markieren
- **Bogen-Planung:** Start-Etikett wählbar, Hochformat wird gedreht, Kopien auf mehrere Etiketten, Probedruck auf Normalpapier
- **Selbstheilender Druck:** Ist der Drucker aus, richtet sich die Warteschlange ein, sobald er wieder da ist

## Architektur

```mermaid
flowchart LR
    F["📱 Freunde<br/>(Browser)"] -- HTTPS --> R["Router<br/>nur Port 80 / 443"]
    R --> N["nginx<br/>TLS · CSP · Rate-Limit"]
    N --> A["Flask-App<br/>gunicorn"]
    A --- D[("SQLite<br/>+ Bilder")]
    A -- IPP --> C["CUPS<br/>internes Netz"]
    C --> P["🖨️ Laserdrucker<br/>Avery Zweckform 3475"]
    L["certbot<br/>Let's Encrypt"] -.-> N
```

Alles läuft per **Docker Compose** auf einem alten Mini-PC (Celeron, 4 GB RAM). Kubernetes wäre für vier Container nur Ballast.

## Sicherheit

| | |
| :--- | :--- |
| 🔒 **Zugang** | Passwörter als scrypt-Hash, Reset per Einmal-Link (Token nur als SHA-256 gespeichert), CSRF-Schutz, gleiche Antwortzeit bei falschem Namen |
| 🧱 **Container** | App read-only, `cap_drop: ALL`, `no-new-privileges`, CUPS ohne Port nach außen |
| 🌐 **Netz** | HTTPS mit HSTS, Content-Security-Policy ohne Inline-JS, Login-Drosselung pro echter IP |
| 🖼️ **Uploads** | Format- und Größenprüfung, Neu-Kodierung als PNG ohne Metadaten |
| 🔄 **Betrieb** | Images wöchentlich und nach dem Hochfahren neu gebaut, Trivy-Scan ohne kritische Funde |

<details>
<summary><b>Selbst betreiben</b></summary>

```bash
cp .env.example .env            # SECRET_KEY und DOMAIN setzen
mkdir -p data certbot/www certbot/conf
docker compose up -d --build    # startet zunächst nur mit HTTP

# Erstes Zertifikat holen (Port 80 muss von außen erreichbar sein), dann nginx neu starten
docker compose run --rm --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
  -d "$DOMAIN" --agree-tos --register-unsafely-without-email
docker compose restart nginx    # wechselt automatisch auf HTTPS

docker compose exec app python manage.py create-admin <name>
docker compose exec app python manage.py invite
docker compose run --rm --no-deps app python -m unittest -v test_app   # Tests, ohne Drucker und echte Daten
```

Drucker über `PRINTER_URI` in `.env` (siehe `.env.example`). Zu sichern sind nur `data/` und `.env`.

</details>

<p align="center"><sub>Die Sticker in den Screenshots sind Demo-Motive. Schriften: TeX Gyre Heros und IBM Plex Mono, selbst gehostet.<br>Code unter <a href="LICENSE">MIT-Lizenz</a>. Name und Logo sind davon ausgenommen. Abhängigkeit PyMuPDF steht unter AGPL-3.0.</sub></p>
