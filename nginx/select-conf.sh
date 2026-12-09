#!/bin/sh
# Laeuft beim Start des nginx-Containers (/docker-entrypoint.d/).
# Mit Zertifikat -> HTTPS-Konfiguration, sonst nur HTTP (fuer die erste Zertifikatsanfrage).
set -e
CONF=/etc/nginx/conf.d/default.conf
cp /etc/nginx/sites/common.conf /etc/nginx/conf.d/00-common.conf
if [ -n "$DOMAIN" ] && [ -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]; then
    sed "s/__DOMAIN__/$DOMAIN/g" /etc/nginx/sites/https.conf > "$CONF"
    echo "select-conf: HTTPS fuer $DOMAIN"
else
    cp /etc/nginx/sites/http-only.conf "$CONF"
    echo "select-conf: nur HTTP (noch kein Zertifikat fuer '${DOMAIN}')"
fi
