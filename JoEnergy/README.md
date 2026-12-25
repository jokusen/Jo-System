# JoEnergy: Messdatenqualität

`energy_quality.evaluate` prüft bereits vorliegende Messwerte auf fehlende, alte oder nicht plausible Angaben. Der öffentliche Ausschnitt erfasst keine Daten, verbindet keine Geräte und trifft keine Steuerentscheidungen.

Der [Offline-Test](../tests/test_offline_modules.py) verwendet ausschließlich erfundene Werte.

## Eigenes PV-Protokoll auswerten

Mit Python 3.10 oder neuer im Hauptordner starten. Am besten eine abgeschlossene oder lokal kopierte JSONL-Datei verwenden:

```sh
python3 -B -m JoEnergy.pv_log "/pfad/zum/pv-protokoll.jsonl"
```

Unter Windows mit installiertem Python-Launcher geht auch `py -3 -B -m JoEnergy.pv_log "D:\Messungen\pv-protokoll.jsonl"`.

Pro Zeile erwartet das Programm ein JSON-Objekt mit `observed_at_utc` (ISO-Zeitstempel mit Zeitzone) und `ac_power_w` (Watt oder `null`). Andere Felder werden ignoriert. Dieses Beispiel ist erfunden:

```jsonl
{"observed_at_utc":"2026-01-01T10:00:00Z","ac_power_w":null}
{"observed_at_utc":"2026-01-01T10:15:00Z","ac_power_w":0}
{"observed_at_utc":"2026-01-01T10:30:00Z","ac_power_w":42.5}
```

Die Ausgabe trennt gültige Werte, echte 0 W und ausdrücklich fehlende Werte. Sie zeigt die höchste gemessene Leistung und den letzten gültigen Wert mit Zeitstempel. Nicht aufgezeichnete Zeitpunkte werden nicht ergänzt; das Programm berechnet keine kWh. Fehlerhafte Zeilen und doppelte oder rückwärts laufende Zeitstempel brechen mit Rückgabecode 2 ohne Teilausgabe ab.

Die Datei bleibt unverändert. Es gibt keinen Netzwerk- oder Gerätezugriff. Reale Protokolle nicht in öffentliche Issues hochladen. Python-Code: [MIT](../LICENSES/MIT.txt).

## Datenfrische und Störungsverlauf prüfen

Aus dem bestehenden JoHealth-/JoHome-Statusleser übernommen. Unter Linux mit Python 3.10+ auf **vertrauenswürdigen, abgeschlossenen lokalen Kopien** ausführen:

```sh
python3 -B -m JoEnergy.health_status eigene-statuskopie.json --heating-unit 7 --meter-unit 8 --database eigene-health-kopie.sqlite3
```

Die Nummern 7 und 8 sind erfundene Beispiele; die tatsächlichen Schlüssel des eigenen Monitors müssen angegeben werden. Die Datenbank ist optional und muss eine konsistente, eigenständige SQLite-Sicherung ohne WAL-, SHM- oder Journal-Dateien sein. Keine aktive Datenbank mit immutable-Modus öffnen. Der Leser erwartet das bestehende Statusformat: Unix-Zeitstempel `ts`, darunter `joenergy` mit numerischen Geräteschlüsseln und den Feldern `fresh`, `alarm_active`, `phase`. Ein Beispiel (Zeitstempel muss für einen aktuellen Test höchstens 180 Sekunden alt sein):

```json
{"ts": 1767225600, "joenergy": {"7": {"fresh": true, "alarm_active": false, "phase": "healthy"}, "8": {"fresh": false, "alarm_active": true, "phase": "alarm"}}}
```

Alte oder fehlende Monitorzustände werden als unbekannt ausgegeben, nicht als gesund. Aktive Alarme, noch laufende Prüfungen und gemeldete gesunde Zustände bleiben getrennt. Falls vorhanden, werden höchstens acht passende Verlust-/Wiederherstellungsereignisse aus der Tabelle `alerts` gelesen; private Detailtexte werden nicht ausgegeben. Ein nicht verfügbarer Verlauf wird gesondert kenntlich gemacht. Rückgabecode 0 bedeutet einen frischen, lesbaren Monitorzustand, **nicht**, dass alle Geräte gesund sind; Code 2 bedeutet nicht verfügbar oder ungültige Aufrufparameter. Die Ausgabe basiert auf den Angaben des Monitors, nicht auf einer unabhängigen Live-Geräteprüfung. Kein Netzwerk, keine Steuerbefehle und keine Änderung der Kopien. Tatsächliche Statusdaten und Ergebnisse bleiben privat.

## Netzbezug, Einspeisung und 5-Minuten-Lastprofil auswerten

Die vorhandenen reinen JoEnergy-Auswertungskerne für saldierte Netzleistung
stehen jetzt als lokale Offline-Auswertung zur Verfügung. Benötigt werden
bereits phasenweise korrekt vorverarbeitete **Netz-Gesamtleistungswerte in Watt**:
positiv = Bezug, negativ = Einspeisung, null = fehlend. Keine elektrische
Kalibrierung, Vorzeichenkorrektur oder Geräteabfrage durch den Leser. Die
PV-Erzeugungsprotokolle oben sind dafür nicht direkt geeignet.

```sh
python3 -B -m JoEnergy.grid_summary eigene-netzleistung.json
```

Erfundenes Beispiel für einen 60-Sekunden-Abschnitt mit Wechsel zwischen
Bezug und Einspeisung:

```json
{
  "start": "2020-01-01T00:00:00Z",
  "end": "2020-01-01T00:01:00Z",
  "samples": [
    {"ts": "2020-01-01T00:00:00Z", "power_w": 3600},
    {"ts": "2020-01-01T00:01:00Z", "power_w": -3600}
  ],
  "cutovers": []
}
```

Die Ausgabe enthält 0,015 kWh geschätzten Netzbezug und 0,015 kWh
geschätzte Einspeisung. Der saldierte Wert ist 0 kWh, aber die beiden
Richtungen bleiben getrennt. Die Berechnung verwendet lineare
Interpolation ausschließlich zwischen gültigen benachbarten Messwerten
im ausgewählten Zeitraum. Bei einem Vorzeichenwechsel wird am
Nulldurchgang geteilt. Ungültige oder fehlende Werte, zu große Abstände
und die expliziten Zeitpunkte von Kalibrierungswechseln (`cutovers`)
unterbrechen die Integration. Kein Überbrücken von Lücken oder
Extrapolieren über die vorhandenen Messwerte hinaus. Ohne gültiges
Intervall bleiben die kWh-Felder null. `complete` bedeutet mindestens
95 % rechnerisch abgedeckte Zeit, nicht vollständig beobachtete Daten.

Die zweite Ausgabe enthält die vorhandene 5-Minuten-Auswertung:
Minimum, Maximum, Median und auffällige Bezugsspitzen (erst ab sechs
gültigen Zeitabschnitten). Nur vollständige, an UTC ausgerichtete
Zeitabschnitte im gewählten Fenster zählen; mindestens 240 von
300 Sekunden müssen aus gültigen Intervallen bestehen und es darf keine
in diesen Abschnitt fallende explizite Lücke oder einen angegebenen
Kalibrierungswechsel geben, auch wenn keine zwei Messpunkte diesen
Wechsel einschließen. Werte unter null
bleiben Einspeisung, nicht Grundlast. Der Abdeckungswert zählt die
beobachteten Sekunden in nicht durch Störungen markierten
5-Minuten-Abschnitten; auch ein noch nicht hinreichend abgedeckter
Abschnitt kann zu diesem Zeitwert beitragen. Gerätelaufzeiten können
daraus nicht abgeleitet werden.

Zeitangaben mit expliziter Zeitzone, streng chronologisch nach UTC
(auch über Sommer-/Winterzeit hinweg). Doppelte und rückwärts laufende
Zeitstempel führen zur Ablehnung statt zu überlappender Integration.
Optional `max_gap_seconds` (1 bis 300 Sekunden, Standard 60);
größere gewählte Abstände sind keine bestätigte Messdichte.
Maximal 31 Tage pro Auswertung, 500.000 Messpunkte, 4.096
Kalibrierungswechsel, 32 MiB JSON-Eingabe. Nichtnumerische,
nichtendliche oder betragsmäßig über 1 GW liegende Leistungswerte sind
ungültige Messwerte. Literal NaN/Infinity sowie doppelte JSON-Schlüssel
sind kein zulässiges Eingabeformat. Exit 0 bedeutet gültiger Bericht,
nicht vollständige Messdaten; Exit 2 bedeutet ungültige Eingabe.
Nur geschätzte kWh, **keine abrechnungsgeeigneten Zählerstände oder
Verbrauchs-/Einsparnachweise**. Keine Steuerung, kein Netzwerkzugriff;
Eingabe bleibt unverändert. Ausgabe auf Standardausgabe privat halten,
niemals in die Eingabedatei umleiten, keine echten Messdaten veröffentlichen.
