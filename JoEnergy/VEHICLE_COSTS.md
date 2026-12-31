<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Fahrzeugkosten aus lokalen Kopien vergleichen

Der ursprüngliche JoEnergy-Auswertungskern für E-Auto-Ladeenergie,
Volltankmethode und monatlichen Kilometerstand ist lokal nutzbar:

```sh
python3 -B -m JoEnergy.vehicle_costs eigene-fahrzeugkopie.json eigene-zaehlerkopie --tariff 0.25 --timezone Europe/Berlin
```

Der Tarif ist ein frei erfundener Beispielwert in EUR/kWh; er muss
ausdrücklich angegeben werden. Der Ordner enthält nur die abgeschlossenen
Tagesdateien **eines unabhängig zugeordneten Ladezählers** mit UTC-Datum
als Dateinamen (`2026-01-01.jsonl`). Für eine reproduzierbare Monatsanzeige
optional `--as-of 2026-01-01T10:00:00Z` angeben. Eine IANA-Zeitzonendatenbank
muss verfügbar sein.

Beispiel für das bestehende JSON-Schema, ausschließlich erfundene Angaben:

```json
{
  "schema": "joenergy.vehicles/v1",
  "ev_odometer": [
    {"id":"a","timestamp_utc":"2026-01-01T10:00:00Z","odometer_km":10000},
    {"id":"b","timestamp_utc":"2026-01-01T10:10:00Z","odometer_km":10100}
  ],
  "clio_fuel": [
    {"id":"c","date":"2026-01-01","odometer_km":20000,"liters":40,"price_eur_l":1.5,"full_tank":true},
    {"id":"d","date":"2026-01-02","odometer_km":20400,"liters":30,"price_eur_l":1.5,"full_tank":true}
  ]
}
```

Synthetische Datei `2026-01-01.jsonl` im Zählerordner:

```jsonl
{"schema":"jolight.power-telemetry/v1","observed_at_utc":"2026-01-01T10:00:00Z","online":true,"metrics":{"energy_import_wh":10000}}
{"schema":"jolight.power-telemetry/v1","observed_at_utc":"2026-01-01T10:10:00Z","online":true,"metrics":{"energy_import_wh":15000}}
```

- E-Auto: 5 kWh Differenz, 5 kWh/100 km, 1,25 EUR/100 km bei den Beispielwerten.
  Das ist eine Zählerdifferenz nahe den Kilometerständen (jeweils letzter
  Messpunkt höchstens 90 Sekunden davor), nicht am Fahrzeug gemessener
  Verbrauch. Die konkreten verwendeten Zählerzeitpunkte stehen im Bericht.
  Dieselbe Messung darf nicht beide Grenzen ersetzen; echte Null erfordert
  zwei unterschiedliche gültige Messpunkte.
- Der Beispielabstand von zehn Minuten ist `has_gaps`: Zählerreset und
  Datenausfall zwischen Beobachtungen lassen sich nicht ausschließen.
  Explizit ungültige Messpunkte, unerlaubte Reihenfolge, erkannte
  Zählerrücksetzung oder beschädigtes Eingabeformat ergeben keine Schätzung.
  Vorhandene Qualitätsangaben müssen `raw` sein; ein Fehler- oder
  abgeleiteter Wert zählt auch bei vorhandener Zahl nicht. Bei älteren,
  quellfreien Kopien ohne Qualitätsfeld bleibt die explizite Zuordnung
  durch den Aufrufer erforderlich. Moderne JoPower-Zeilen werden anhand
  ihres Zeilen-Hashes und einer unveränderten read-only-`EV_CHARGING`-
  Quellenbeschreibung (Shelly EM oder Switch) geprüft; unvollständige,
  beschädigte oder im selben Intervall gemischte Formate/Quellen werden
  abgewiesen. Das Datum der Zeile muss zur UTC-Tagesdatei passen. Diese
  Prüfungen bestätigen nicht die physische Identität oder Kalibrierung.
  Nicht bewertbare Intervalle und Intervalle mit Lücken werden gesondert
  gezählt; die Gesamtwerte enthalten nur Strecken mit bewertbarer
  Zählerdifferenz. Ein konstantes Preis-Modell berücksichtigt weder
  Fremdladung noch wechselnde Tarife oder Grundkosten.
- Verbrenner: 30 l ab dem ersten Volltank für 400 km, 7,5 l/100 km,
  11,25 EUR/100 km. Teilbetankungen zwischen zwei Volltank-Einträgen werden
  mitgerechnet; die Ausgangsbetankung und noch nicht abgeschlossene
  Volltankabschnitte zählen nicht. Der bisherige Schlüssel `clio_fuel`
  bleibt aus Formatkompatibilität erhalten.
- Monatlicher Kilometerstand: lokale Kalendermonate statt 30-Tage-Frist,
  Uhrzeitfehler getrennt. Nur Berichtszustand, keine automatische Nachricht.
- Höchstens 1 MiB Fahrzeugdaten, 3000 Einträge je Fahrzeug, 366 Tage pro
  Ladeintervall, 32 MiB je Zählertag, 128 KiB pro Zeile und 500.000
  Beobachtungen je Intervall. Kilometer und Zeit müssen in den Listen
  monoton steigen (Tanktage dürfen gleich sein).

Der CLI-Leser verändert keine Dateien und startet keine Dienste, ruft
keine Fahrzeuge oder Zähler ab und gibt den Bericht lokal auf stdout aus.
Exit 0 bedeutet einen lesbaren Bericht, **nicht** vollständige Messdaten.
Exit 2 bedeutet ungültige/ein nicht lesbares Fahrzeugdatenformat,
ungültige Parameter oder nicht darstellbaren Bericht. Ungültige
Zählerintervalle werden mit Grund im ansonsten lesbaren Bericht gezeigt.
Die ursprünglichen Funktionen zum Bearbeiten der Einträge im Speicher
sind verfügbar; der private schreibende Dashboard-Adapter, gespeicherte
Daten, Zugang und standortgebundene Einstellungen sind nicht enthalten.
Reale Details und Berichte bleiben privat. Ausgabe nicht in eine
Eingabedatei umleiten.

Quelle: [Originaldateien und Prüfsummen](VEHICLE_COSTS_ORIGINS.json).
Neuer öffentlicher Code EUPL-1.2, Dokumentation CC-BY-SA-4.0.

## Historische Browseransicht

Mit `--view-copy`, ausdrücklich gesetztem `--as-of` und `--timezone`
erstellt die CLI einen lokalen Bericht für die
[Fahrzeugkostenansicht](snapshots/README.md#fahrzeugkostenansicht).
Zukünftige Einträge relativ zum Berichtszeitpunkt bzw. lokalen Tankdatum
werden abgelehnt. Die bestehende Auswertung und das Standardformat ohne
diese Option bleiben unverändert. Die Ansicht zeigt die bewerteten und
nicht bewertbaren Intervalle, den Monatsstatus und überlieferte Einträge;
keine Schreibfunktion, kein Live-Zugriff und keine Benachrichtigung.
