FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Sicherheitsupdates der Debian-Pakete einspielen, falls das Basis-Image
# noch nicht neu gebaut wurde (z. B. OpenSSL, zlib, zstd)
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*

# Gleiche UID wie der Benutzer tim auf dem Server, damit ./data beschreibbar ist
RUN useradd --uid 1000 --create-home app

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip setuptools \
 && pip install --no-cache-dir -r requirements.txt
COPY . .

USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["gunicorn", "--workers", "2", "--timeout", "120", "--bind", "0.0.0.0:8000", "--access-logfile", "-", "app:app"]
