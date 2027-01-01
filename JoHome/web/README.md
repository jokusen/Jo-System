<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoHome · geschützte lokale Smartphone-Oberfläche

Die ursprüngliche Oberfläche und der lesende Python-Webserver vom 22.12.2026
stehen hier als **portabler lokaler Quellstand**. Die drei Arbeitsbereiche
Haus/Energie, Heizungsbeobachtung und JoData, die Temperaturdiagramme,
Passwortanmeldung und installierbare App-Hülle sind enthalten.
Es handelt sich nicht um das Installationsabbild eines vorhandenen Hauses.

## Start auf einem eigenen POSIX-Rechner

Python 3.10+; keine zusätzlichen Python-Pakete. Im Repository-Hauptverzeichnis:

```sh
python3 -m JoHome.web.server --config "$HOME/.config/johome-local/password.json" --setup
python3 -m JoHome.web.server --config "$HOME/.config/johome-local/password.json" --listen
```

Danach lokal im Browser `http://localhost:8780` öffnen. Das Passwort wird
mit scrypt gehasht, die Konfiguration ausschließlich lokal mit Modus 0600
angelegt. Bestehende Dateien werden nicht überschrieben. Die App bindet
ausschließlich an IPv4-Loopback; sie ist **nicht** für LAN-, Internet-,
Reverse-Proxy- oder Fernzugriff freigegeben. Keine Portweiterleitung.
Für lokales HTTPS können ein geprüftes eigenes Zertifikat und privater
Schlüssel ausdrücklich über `--tls-cert` und `--tls-key` angegeben werden.
Kein automatisches Erstellen, Importieren oder Vertrauen von Zertifikaten.

### Vorhandene Datenquellen ausdrücklich anbinden

- `--joenergy-token /privater/pfad/token`: berechtigt ausschließlich
  lesende Anfragen an das bereits vorhandene lokale JoEnergy-API
  (`http://127.0.0.1:8766`). Kein Proxy, keine Redirects, kein Schreiben.
  Ohne Token findet kein JoEnergy-Netzwerkabruf statt. Mit
  `--heating-unit NUMMER` wird die für die eigene passive Heizungsquelle
  nachgewiesene Modbus-Geräteadresse angegeben. Keine Busverbindung.
- `--reports /privater/pfad/berichte`: vorhandene JoData-Berichte, gelesen
  über den bereits öffentlichen [JoData-Berichtsadapter](../JODATA_STATUS.md).
  Die Berechnung verwendet die ursprünglichen Berichte; keine zweite Queue.
- `--shelly-relay-config /privater/pfad/relay.json`: vorhandene lokale
  Shelly-BLE-Gateways ausdrücklich auswählen. Siehe Raumklima-Konfiguration
  unten. Keine Cloud-Verbindung, keine Registrierung, kein Pairing.
- `--history-copy /privater/pfad/health-kopie.sqlite3 --heating-key NUMMER`:
  vorhandene konsistente eigenständige Health-SQLite-Sicherung, ausschließlich
  lesend; keine aktive Datenbank und keine Journal-Dateien. Der Schlüssel muss
  zur eigenen dokumentierten Struktur passen.

Ohne konfigurierte oder valide Quelle zeigt JoHome keine erfundenen
Messwerte. Alte Werte werden bei einem fehlgeschlagenen Abruf nicht als
aktuell angezeigt. Echte Nullmessungen bleiben von fehlenden Werten
unterscheidbar. Unverifizierte Kalibrierung, falsche Wahrheitswerte und
veraltete Messwerte werden nicht als gültige Leistung ausgegeben.
Die Übersicht prüft zusätzlich die Statuszeit der lokalen Quelle, den
Beobachtungszeitpunkt und das gemeldete Alter gegeneinander. Echtzeitwerte
sind höchstens 60 Sekunden alt; die separat gekennzeichnete 15-Minuten-PV-
Stichprobe ist bis höchstens 930 Sekunden zulässig. Explizit fehlerhafte
Hash- oder Quellbindungsbelege führen zu keiner Leistungsanzeige. Ein
fehlender oder widersprüchlicher Zeitpunkt wird nicht als aktuell gewertet.
Der historische lokale Shelly-Raumklimaweg ist optional über den bestehenden
öffentlichen BLE-Relay-Leser verfügbar. Die installationsspezifischen Rettungs-
und Heizkurvenadapter bleiben nicht eingebunden; diese Ansichten melden
Datenquelle nicht verfügbar. Die vorhandenen eigenständigen
öffentlichen JoHome-Auswertungen bleiben unverändert.
Die Zeitnavigation der Temperaturdiagramme behält die tatsächlichen
Nachkommastellen der gespeicherten Beobachtungszeit. Ein Null-Lückenmarker
blendet keine gültige Beobachtung zum exakt gleichen Zeitpunkt aus; über
getrennte Lücken hinweg werden keine Werte erfunden. Unpassende oder
fehlerhafte Archivantworten werden verworfen statt angezeigt.

Keine privaten Berichte, Messdaten, Zertifikate, Zugangsdaten oder
Betriebskonfigurationen in dieses Repository kopieren. Die App-Hülle speichert
nur statische Ressourcen im Browser-Cache, keine API-Antworten. Die UI
enthält keine JoTasks-/Entwicklungsfreigaben, Gerätebefehle oder Löschfunktionen.

## Raumklima-Konfiguration (lokal)

Die Konfigurationsdatei muss dem eigenen Benutzer gehören und Modus 0600
haben. Die Adressen und Kennungen gehören ausschließlich in diese Datei
außerhalb des Repositorys. Struktur (Platzhalter, nicht direkt verwendbar):

    {
      "version": 1,
      "gateways": ["<lokale IPv4 eines bereits eingerichteten BLE-Relays>"],
      "sensors": [
        {"label": "Raum A", "mac": "<MAC des zugeordneten Sensors>", "outdoor": false}
      ]
    }

Der vorhandene JoHome.shelly_relay ruft ausschließlich
GET /rpc/BLE.CloudRelay.ListInfos auf (maximal fünf explizit konfigurierte
Gateways). Keine neue Geräteerkennung, kein Schreibzugriff, kein Cloud-Fallback.
Die zugeordneten Slots nutzen den bestehenden Decoder einschließlich
optionaler Paket-ID, Konflikt- und Frischeprüfung. Teilabdeckung wird getrennt
von vollständigem Ausfall angezeigt. Die ursprüngliche 30-Sekunden-
Zwischenspeicherung vermeidet parallele Wiederholungsabfragen; am Ende des
Caches oder bei geänderter Konfiguration wird ein neuer Abruf benötigt.
Das Alter jedes Empfangs wird auch bei einem Cache-Treffer erneut bewertet.
Es werden weder MACs, IPs noch unzugeordnete Sensorwerte in der Web-API
ausgegeben. Angezeigte Werte beweisen weder Sensoridentität, Kalibrierung
noch physische Abtastzeit. Die Einrichtung eines konkreten Geräts und die
praktische Abdeckung aller Räume bleiben separat zu prüfen.

## Nachweis

```sh
python3 -m unittest discover -s tests -p test_johome_web_app.py -v
python3 -m unittest discover -s tests -p test_johome_web_climate.py -v
node tests/test_johome_web_ui.js
node tests/test_johome_web_charts.js
```

Die Tests verwenden synthetische Quellen, echte Loopback-HTTP/HTTPS-Verbindungen
und einen isolierten DOM-Prüfstand. Die vollständige Smartphone-/Browser-
und vorhandene Hausinstallation-Abnahme bleibt separat erforderlich.

Software/App-Hülle, Manifest und Tests: EUPL-1.2; eigene Icons und diese
Anleitung: CC-BY-SA-4.0 (Jo-System / jokusen). Die vorhandenen unveränderten
JoHome-Datenadapter behalten ihre bisherigen Lizenzen.

Für eine bereits geschriebene lokale Raumhistorie ist zusätzlich
`--room-history-source local` möglich. Ohne dieses ausdrückliche Argument
bleibt die bisherige Cloud-Historie auswählbar. Beide nutzen dieselbe
bestehende geschützte Archivschnittstelle und zeigen die tatsächliche
Zeitbasis an. Der lokale Modus verwendet keine Cloud-Ersatzwerte; eine
physische Sensorzeit wird nicht behauptet. Kein automatischer Quellwechsel.

Im Temperaturverlauf lässt sich „Raumdaten“ zwischen Standard, lokalen
BLE-Gateway-Empfängen und Shelly-Cloud-Abfragen umschalten. Die Anmeldung
und bestehende Archivkopie bleiben unverändert. Eine ausdrückliche Auswahl
nutzt keine Ersatzquelle; ein nicht passender Antwortdatensatz leert die
Ansicht. Zeitbasis und Messlücken sind beschriftet. Der Umschalter steuert
weder die Datenerfassung noch die Geräte oder Cloud-Verbindung.
