<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoEnergy: Netzleistung aus vorhandenen lokalen Messprotokollen auswerten

Der bisherige JoEnergy-Dashboard-Rechenkern für die zeitabhängige
L2-Vorzeichenkorrektur sowie Tages-, Wochen- und Monatsauswertung steht
jetzt ohne Dashboard, Zugangsdaten, Geräteabfrage oder produktive
Installation zur Verfügung.

## Praktischer Einsatz

Python 3.10+ im Repository-Hauptverzeichnis. Eine IANA-Zeitzonendatenbank
(z. B. das Paket tzdata unter Windows) muss verfügbar sein. Ausschließlich
abgeschlossene, vertrauenswürdige lokale Kopien und die dazugehörige
tatsächliche Kalibrierung auswählen. Kein automatischer Dateisuchlauf.
Bei mehreren JSONL-Dateien diese in aufsteigender Zeitreihenfolge angeben.

```sh
python3 -B -m JoEnergy.grid_calendar kopie-01.jsonl kopie-02.jsonl \
  --source-id beispiel-hauszaehler --calibration kalibrierung.json \
  --as-of 2024-01-02T18:00:00+01:00 --timezone Europe/Berlin \
  --period month --tariff 0.30 --csv auswertung-neu.csv
```

Alle Beispielwerte sind erfunden. Der Tarif in EUR/kWh ist optional,
nicht fest vorgegeben. `day` ist der lokale Stichtag, `week` die letzten
sieben Kalendertage einschließlich Stichtag, `month` der laufende
Kalendermonat bis zur angegebenen Uhrzeit. Der CSV-Export ist optional,
UTF-8 mit BOM, Semikolon und Dezimalkomma. Er erzeugt nur eine neue Datei
und überschreibt keine bestehende Datei.

## Kalibrierung und Quellen

Das ursprüngliche Kalibrierungsformat bleibt erhalten. Beispiel einer
historischen Korrektur, kein Vorschlag zur Kalibrierung einer echten Anlage:

```json
{
  "schema": "joenergy.calibration/v1",
  "default_house_l2_reverse": false,
  "events": [
    {"effective_from_utc": "2024-01-02T12:00:00Z", "house_l2_reverse": true}
  ]
}
```

Die Zeitpunkte sind UTC-aware und streng aufsteigend. Die jeweils zum
Messzeitpunkt gültige Einstellung gilt, nicht die heutige. Es gibt keine
vermutete Standardeinstellung und keine Änderung der Kalibrierungsdatei.
Eine fehlende oder ungültige L2-Messung liefert bei aktiver Korrektur
keine korrigierte Gesamtleistung. Die Netzleistung wird aus dem
vorhandenen Rohwert und dem doppelten vorzeichenbehafteten L2-Rohwert
berechnet; ursprüngliche Daten bleiben unverändert. Auch die Energiezähler
der L2-Import-/Exportrichtung werden beim reinen Korrekturschritt
umgerechnet; fehlende oder widersprüchliche Zähler bleiben unbekannt.
Die Kalenderberechnung selbst integriert Leistung, nicht Zählerdifferenzen.

Moderne Dateien stammen aus dem bestehenden
[JoPower-Telemetrieformat](../JoPower/README.md): eine explizit gewählte
`HOUSE_MAIN`-Quelle mit Backend `shelly_em` und Kennzeichnung read-only.
Die vollständige Quellenbeschreibung muss über alle Dateien übereinstimmen;
die gespeicherten Zeilen-Hashes werden geprüft. Das ist keine unabhängige
Bestätigung der Echtheit oder der physischen Zuordnung des Zählers.
Abgeleitete/korrigierte Messungen dürfen nicht erneut als Rohwerte
eingelesen werden. Änderungen des Konfigurationsfingerabdrucks brechen
wie Kalibrierungswechsel die Integration.

Für das ursprüngliche, noch nicht quellbeschriebene Dashboard-Archivformat
ist stattdessen `--legacy-house-copy` möglich, aber nur wenn die ausgewählte
Kopie nachweislich ausschließlich Rohdaten desselben Hauszählers enthält.
Das Ergebnis weist ausdrücklich auf die nicht nachprüfbare Herkunft hin.
Die alten Zeilen haben `schema`, `observed_at_utc`, `online`, `metrics`
und optional `quality`. Alte und neue Formate dürfen nicht zusammen
ausgewertet werden. Keine PV-, Wärmepumpen-, Wallbox- oder HEMS-Messungen
als Hausnetzleistung deklarieren. Keine Rohdaten oder privaten
Kalibrierungsinformationen in öffentliche Issues hochladen.

## Aussagekraft

- Positive saldierte Leistung bedeutet Netzbezug, negative Einspeisung;
  die vorhandene `integrate_grid`-Funktion berechnet beide getrennt.
- Bei modernen, eindeutig zugeordneten Shelly-EM-Messungen ist ausschließlich
  `total_active_power_w` die Wirkleistung; bei Shelly Switch ist es
  `active_power_w`. Ein fremdes Feld ersetzt keinen fehlenden Messwert,
  auch nicht bei der historischen L2-Korrektur oder in der Display-Kopie.
  Nur ausdrücklich gewählte ältere quellfreie Haushaltskopien behalten
  die bisherige Feldalias-Regel.
- Fehlende/ungültige Messwerte, Offline-Zeilen, zu große Messabstände
  (Standard 60 s, explizit bis 300 s) und Kalibrierungs-/Konfigurationswechsel
  unterbrechen die Integration. Kein Überbrücken oder Hochrechnen.
- Ein Tag ist die tatsächliche lokale Zeitspanne zwischen den
  Mitternachten, bei Sommerzeitwechsel auch 23 bzw. 25 Stunden. Am
  laufenden Tag endet die Analyse an der angegebenen Uhrzeit. Ohne
  gültiges Messintervall stehen kWh und Bezugskosten auf null (JSON
  `null`, im CSV leer), nicht auf gemessenen 0 kWh.
- Die Tagesintegration nutzt nur Messpunkte innerhalb des Tages.
  Genau an Mitternacht vorhandene Punkte dürfen als gemeinsamer
  Randpunkt für beide Tage dienen. Ohne solchen Messpunkt wird ein
  Intervall über die Tagesgrenze nicht aufgeteilt oder geschätzt.
- Die Summe folgt den gerundeten Tageswerten und enthält nur die
  erfassten Intervalle. Die Abdeckung über mehrere Tage ist aus den
  Tagesminuten näherungsweise gewichtet; Grenzwerte und Tageswerte
  sind kein Abrechnungsnachweis. `complete` bedeutet mindestens
  95 % Zeitabdeckung an jedem bereits begonnenen Tag. Es ist kein
  Nachweis der physischen Messgenauigkeit.
- Keine Netz- oder Gerätezugriffe, keine Steuerbefehle und keine
  Änderung von Eingabedateien. Die Eingaben sind beschränkt (maximal
  32 reguläre Dateien, je 16 MiB bzw. 100.000 Zeilen,
  zusammen maximal 500.000 Messzeilen); doppelte/rückwärts laufende
  Zeitstempel, gemischte Quellen und defekte Zeilen führen zum
  Abbruch ohne Bericht. Eine während des Lesens veränderte Datei
  wird nicht akzeptiert. Nur private lokale Arbeitskopien verwenden.

Software und neue Tests: [EUPL-1.2](../LICENSES/EUPL-1.2.txt).
Neue Anleitung: [CC BY-SA 4.0](../LICENSES/CC-BY-SA-4.0.txt).
Herkunft der eigenen Ausgangsquellen: [Manifest](GRID_CALENDAR_ORIGINS.json).
