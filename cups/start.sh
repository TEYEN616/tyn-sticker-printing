#!/bin/sh
# Startet CUPS und legt die Druckerwarteschlange an (IPP Everywhere, ohne Herstellertreiber).
# Ist der Drucker beim Start aus, wird im Hintergrund weiter versucht (30 s, dann
# laenger bis 10 min), bis er antwortet - ein Neustart des Containers ist nicht noetig.
: "${PRINTER_NAME:=Laser}"
: "${PRINTER_URI:?PRINTER_URI fehlt}"

cupsd -f &
CUPSD=$!

# warten, bis CUPS antwortet
i=0
until lpstat -r >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 30 ] && { echo "cups: startet nicht"; exit 1; }
  sleep 1
done

# Fertig ist die Warteschlange erst, wenn CUPS die Druckerbeschreibung (PPD) vom
# Drucker geholt hat. Ohne PPD wuerden Bilder unverarbeitet gesendet.
queue_ready() {
  [ -s "/etc/cups/ppd/$PRINTER_NAME.ppd" ]
}

setup_queue() {
  lpadmin -h localhost:631 -p "$PRINTER_NAME" -E -v "$PRINTER_URI" -m everywhere \
    -o media=iso_a4_210x297mm -o printer-error-policy=retry-job >/dev/null 2>&1 \
  && queue_ready \
  && lpadmin -h localhost:631 -d "$PRINTER_NAME"
}

(
  delay=30
  first=1
  until setup_queue; do
    # halb angelegte Warteschlange ohne PPD wieder entfernen
    queue_ready || lpadmin -h localhost:631 -x "$PRINTER_NAME" >/dev/null 2>&1
    if [ $first -eq 1 ]; then
      echo "cups: Drucker unter $PRINTER_URI nicht erreichbar - versuche es im Hintergrund weiter"
      first=0
    fi
    sleep $delay
    delay=$((delay * 2)); [ $delay -gt 600 ] && delay=600
  done
  echo "cups: Warteschlange $PRINTER_NAME -> $PRINTER_URI bereit"
) &

wait $CUPSD
