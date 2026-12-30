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
- `--history-copy /privater/pfad/health-kopie.sqlite3 --heating-key NUMMER`:
  vorhandene konsistente eigenständige Health-SQLite-Sicherung, ausschließlich
  lesend; keine aktive Datenbank und keine Journal-Dateien. Der Schlüssel muss
  zur eigenen dokumentierten Struktur passen.

Ohne konfigurierte oder valide Quelle zeigt JoHome keine erfundenen
Messwerte. Alte Werte werden bei einem fehlgeschlagenen Abruf nicht als
aktuell angezeigt. Echte Nullmessungen bleiben von fehlenden Werten
unterscheidbar. Unverifizierte Kalibrierung, falsche Wahrheitswerte und
veraltete Messwerte werden nicht als gültige Leistung ausgegeben.
Die historischen installationsspezifischen Shelly-, Rettungs- und
Heizkurvenadapter sind hier nicht automatisch eingebunden; die entsprechenden
Ansichten melden Datenquelle nicht verfügbar. Die vorhandenen eigenständigen
öffentlichen JoHome-Auswertungen bleiben unverändert.

Keine privaten Berichte, Messdaten, Zertifikate, Zugangsdaten oder
Betriebskonfigurationen in dieses Repository kopieren. Die App-Hülle speichert
nur statische Ressourcen im Browser-Cache, keine API-Antworten. Die UI
enthält keine JoTasks-/Entwicklungsfreigaben, Gerätebefehle oder Löschfunktionen.

## Nachweis

```sh
python3 -m unittest discover -s tests -p test_johome_web_app.py -v
node tests/test_johome_web_ui.js
node tests/test_johome_web_charts.js
```

Die Tests verwenden synthetische Quellen, echte Loopback-HTTP/HTTPS-Verbindungen
und einen isolierten DOM-Prüfstand. Die vollständige Smartphone-/Browser-
und vorhandene Hausinstallation-Abnahme bleibt separat erforderlich.

Software/App-Hülle, Manifest und Tests: EUPL-1.2; eigene Icons und diese
Anleitung: CC-BY-SA-4.0 (Jo-System / jokusen). Die vorhandenen unveränderten
JoHome-Datenadapter behalten ihre bisherigen Lizenzen.
