FROM debian:trixie-slim

# CUPS mit Filtern, die Bilder in das Druckerformat (PWG-Raster / URF) umwandeln
RUN apt-get update \
 && apt-get install -y --no-install-recommends cups cups-client cups-filters cups-ipp-utils ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY cupsd.conf /etc/cups/cupsd.conf
COPY start.sh /start.sh

EXPOSE 631
CMD ["sh", "/start.sh"]
