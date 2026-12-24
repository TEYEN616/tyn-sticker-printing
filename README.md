<div align="center">

<img src="app/static/logo.png" width="96" alt="">

# TYN Sticker Printing

**Freunde laden ein Bild hoch, ich gebe es frei, mein Laserdrucker macht einen Sticker daraus.**

<img alt="Python" src="https://img.shields.io/badge/Python-C21D15?style=for-the-badge&logo=python&logoColor=white">
<img alt="Flask" src="https://img.shields.io/badge/Flask-C21D15?style=for-the-badge&logo=flask&logoColor=white">
<img alt="Docker Compose" src="https://img.shields.io/badge/Docker_Compose-C21D15?style=for-the-badge&logo=docker&logoColor=white">
<img alt="nginx" src="https://img.shields.io/badge/nginx-C21D15?style=for-the-badge&logo=nginx&logoColor=white">
<img alt="CUPS" src="https://img.shields.io/badge/CUPS-C21D15?style=for-the-badge">

<br><br>

<img src="docs/kopf.png" width="100%" alt="Bild hochladen, Status im Sticker-Buch, fertiger Etikettenbogen">

</div>

**Mein Gedanke:** So klein wie möglich. Vier Container auf einem alten Mini-PC mit 4 GB RAM, Kubernetes wäre dafür nur Ballast.

- **Nur mit Einladung:** Einmal-Link, 3 Bilder pro Woche
- **Nichts ohne Freigabe:** Ich sehe jedes Bild, bevor es gedruckt wird
- **Getestet:** 33 automatische Tests

## Ablauf

```mermaid
stateDiagram-v2
    direction TB
    [*] --> wartet: Freund lädt hoch
    wartet --> freigegeben: ich gebe frei
    wartet --> abgelehnt: ich lehne ab
    freigegeben --> gedruckt: Bogen drucken
    gedruckt --> freigegeben: nochmal drucken
```

## Aufbau

```mermaid
flowchart TB
    F["Browser der Freunde"] -->|HTTPS| N
    subgraph S["Mini-PC mit Docker Compose"]
        N["nginx<br/>HTTPS, Login-Drosselung"] --> A["Flask-App<br/>Regeln und Freigabe"]
        A --> D[("SQLite<br/>und Bilder")]
        A -->|Druckauftrag| C["CUPS<br/>Druckdienst"]
        Z["certbot<br/>erneuert das Zertifikat"] -.-> N
    end
    C -->|IPP| P["Laserdrucker"]
```

<details>
<summary><b>Datenmodell, vereinfacht</b></summary>

```mermaid
erDiagram
    users ||--o{ uploads : "lädt hoch"
    users |o--o| invites : "registriert sich mit"
    users ||--o{ password_resets : "setzt Passwort zurück mit"
    users {
        int id PK
        text username
        text pw_hash "scrypt"
        bool is_admin
    }
    uploads {
        int id PK
        int user_id FK
        text filename
        text status "wartet, freigegeben, abgelehnt, gedruckt"
        int queue_pos "Platz auf dem Bogen"
    }
    invites {
        text code PK
        text expires_at
        int used_by FK
    }
    password_resets {
        text token_hash PK "nur SHA-256"
        int user_id FK
        text expires_at
    }
```

</details>

<details>
<summary><b>Sicherheit</b></summary>

| | |
| :--- | :--- |
| 🔒 **Zugang** | Passwörter als scrypt-Hash, Reset per Einmal-Link (Token nur als SHA-256 gespeichert), CSRF-Schutz, gleiche Antwortzeit bei falschem Namen |
| 🧱 **Container** | App read-only, `cap_drop: ALL`, `no-new-privileges`, CUPS ohne Port nach außen |
| 🌐 **Netz** | HTTPS mit HSTS, Content-Security-Policy ohne Inline-JS, Login-Drosselung pro echter IP |
| 🖼️ **Uploads** | Format- und Größenprüfung, Neu-Kodierung als PNG ohne Metadaten |
| 🔄 **Betrieb** | Images wöchentlich und nach dem Hochfahren neu gebaut, Trivy-Scan ohne kritische Funde |

</details>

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

<sub>Die Motive im Bild sind Demos (Symbole: Tabler Icons). Code unter [MIT-Lizenz](LICENSE), Name und Logo ausgenommen. PyMuPDF steht unter AGPL-3.0.</sub>
