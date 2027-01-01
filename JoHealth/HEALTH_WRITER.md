<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoHealth: Messdaten-Ausfall und Raumklima-Verlauf

Zwei bestehende Module des Health-Writers stehen als portable
Bibliothek zur Verfügung. Sie verwenden die vorhandene SQLite-Transaktion
und die gleichen Datenfelder wie die bereits veröffentlichten lesenden
JoHome-/JoEnergy-Ansichten. Es startet kein neuer Dienst, keine Verbindung
zum Modbus, keine Cloud-Anmeldung und kein automatischer Gerätebefehl.

* `device_freshness.py`: getrennte Gültigkeit von Wärmegerät und
  Energiezähler, spätestens nach 35 Sekunden ist eine Messung nicht mehr
  frisch. Eine bestätigte Unterbrechung bzw. Wiederherstellung benötigt
  mindestens 60 Sekunden beobachtete Zustandskontinuität. Bei einer
  Überwachungslücke über 120 Sekunden beginnt die noch nicht bestätigte
  Phase neu; ein existierender Alarm bleibt bestehen. Alte Alarm-IDs
  werden nach der Aufbewahrungsbereinigung nicht erneut vergeben.
* `room_history_writer.py`: kompatible Normalisierung **bereits erhaltener**
  Raumklima-Cloud-Berichte (`joenergy-room-cloud-v1`), damit historische
  Messreihen weiter lesbar bleiben. Der 300-Sekunden-Takt verhindert
  wiederholte Abfragen des übergebenen Readers. Empfangszeit ist keine
  physische Sensorzeit; fehlende Werte bleiben fehlend. Keine neue
  Cloud-Abhängigkeit, kein externer Zugriff ohne den ausdrücklich
  übergebenen Reader. Für neue lokale Sensoren weiterhin die bestehenden
  lokalen JoHome-Adapter verwenden.

## Einbindung

Der Aufrufer liefert ausschließlich einen vertrauenswürdigen Bericht
seines bereits vorhandenen passiven Decoders. Das Metadatenfeld
`source.provenance = "passive_hems_capture"` und
`source.own_modbus_requests = false` ist eine notwendige Quellenangabe,
**kein eigenständiger Nachweis** der Herkunft. Ein generisches Offline-
Rechenergebnis ohne bestätigte Herkunft (etwa aus
`JoEnergy.heating_snapshot.evaluate`) darf nicht nachträglich als echte
Messung etikettiert werden.

```python
from JoHealth import device_freshness, room_history_writer

# now: explizite Bezugszeit in Unix-Sekunden; report: vertrauenswürdiger
# bereits vorhandener passiver Bericht; connection: vorhandene private
# Health-Writer-Transaktion (Tabellen meta und alerts).
observations = device_freshness.read_devices(
    now, report, heating_unit=17, meter_unit=42)  # fiktive IDs
state = device_freshness.check(connection, now, observations,
                               heating_unit=17, meter_unit=42)
# state entspricht dem Feld "joenergy" in der Health-Stichprobe.
# Optional: bereits erhaltenes Cloud-Resultat aus bestehendem Reader:
room = room_history_writer.collect(connection, now, reader=lambda: saved_result)
# room entspricht bei vorhandenem Wert dem Feld "room_climate".
# Der Aufrufer speichert die Health-Stichprobe und committet oder rollt
# alles zusammen zurück. Kein eigenständiger Commit in den Modulen.
```

Der passive Bericht führt Register mit unit, fc, address0, quality,
fresh, value und observed_at mit Zeitzone. Temperaturregister haben
Einheit °C, aktive Leistung W. Langsame Energiezählerstände oder bloße
TCP-Verbindung zählen nicht als frischer Messwert. Doppelte Register,
unbekannte Qualität, ungültige Zahlen und zukünftige Zeitstempel werden
nicht als gültige Messungen akzeptiert. Nur ausgewählte Felder werden
übernommen. Die Geräte-IDs sind lokal festzulegen, die Beispielwerte
sind erfunden. Der Reader für Raumklima liefert das bestehende Format
mit `state`, `last_cloud_poll` und `readings`; ohne expliziten Reader
bleibt der Adapter deaktiviert. Optionaler `clock` ist die vertrauenswürdige
lokale Bezugsuhr für die Beendigung einer Reader-Abfrage. Das öffentliche
JoHome-Verlaufsschema verwendet die vier vorhandenen generischen
Raumkategorien; individuelle Sensorkennungen gehören nicht hinein.

Die bestehenden Tabellen (privater Writer, genau ein Eigentümer):
```sql
CREATE TABLE meta (key TEXT PRIMARY KEY, val TEXT);
CREATE TABLE alerts (ts INTEGER, level TEXT, code TEXT, detail TEXT);
```
Für einen unabhängigen Test ist eine temporäre Kopie oder in-memory SQLite
ausreichend. Die Modulfunktionen schreiben ausschließlich in die explizit
übergebene Transaktion; kein automatischer Datenbankpfad, Löschen alter
Stichproben oder Start einer produktiven Überwachung. Die öffentliche
Anzeige liest wie bisher eine konsistente Kopie.

```sh
python3 -B -m unittest discover -s tests -p 'test_johealth*.py'
```

Die Tests verwenden ausschließlich synthetische Register und Raumwerte
und temporäre SQLite-Datenbanken. Zwei Integrationsprüfungen lesen die
erzeugten Daten tatsächlich mit dem vorhandenen öffentlichen Health-
und Temperaturverlauf-Leser zurück. Kein Live-Gerät, keine realen Daten,
kein externer Versand.

Quelle: aktuelle eigene Health-Writer-Originaldateien `joenergy_health.py`
(SHA256 `45547f4f5a3f568e667f0ef56ffc3946721d7cb493102cf4b5272dd4cf959cee`)
und `room_climate_history.py`
(SHA256 `8fccd4961fae7d964dca046b467b46e760682beb8e728be499f0f9a1ccacd6bf`).
Zwei ursprüngliche Testdateien wurden ebenfalls anhand ihrer SHA256
geprüft und auf die portable Schnittstelle umgestellt. Private
Installationspfade, implizites Laden lokalen Python-Codes und
anbieterbezogene Konfiguration wurden nicht übernommen. Die
historische Cloud-Zeitsemantik bleibt erhalten; ein späterer echter
lokaler Sensorzeitstempel wird damit nicht behauptet.

Eigene neue Software und Tests: [EUPL-1.2](../LICENSES/EUPL-1.2.txt);
dieser Leitfaden: [CC BY-SA 4.0](../LICENSES/CC-BY-SA-4.0.txt).

## Lokale Raumhistorie ohne Cloud

Der bestehende Health-Writer kann ausdrücklich `source="local"` wählen und
seinen bereits autorisierten lokalen JoHome-Relay-Reader übergeben. Er
verwendet dieselbe bestehende Transaktion und die vorhandene Stichprobe;
Cloud- und lokale Abfrageintervalle sind getrennt. Es wird kein zweiter
Collector gestartet und keine Cloud-Abfrage ausgelöst:

```python
room = room_history_writer.collect(connection, now,
    reader=lambda: existing_local_snapshot, source="local")
# Während der Parallelabnahme im selben samples-Payload zusätzlich
# unter "room_climate_local" speichern; "room_climate" bleibt Cloud.
```

Das Format `joenergy-room-local-v1` speichert nur vier kanonische Raumslots,
gültige lokale Gateway-Empfangszeit, Temperatur, Feuchte und Batterie. Der
Gateway-Empfang ist eine ungefähre lokale Beobachtung, **kein physisch
verifizierter Sensorzeitpunkt**. Fehlende, alte, widersprüchliche oder
uneindeutige Daten werden nicht als Werte übernommen. Originale Cloud-Zeilen
bleiben lesbar; es wird kein Altbestand überschrieben. Bis zur Abnahme bleibt die Cloud-Aufnahme im bisherigen Feld `room_climate`.
Der Leser behandelt ein vorhandenes `room_climate_local` als maßgeblich;
ein explizit fehlender/ungültiger Schattenbefund fällt nicht auf Cloud oder
ältere Daten zurück. Nach späterer Freigabe ist die lokale Aufnahme auch
im bisherigen `room_climate`-Feld lesbar, wenn kein Schattenfeld existiert.
Konkrete Einbindung in den vorhandenen produktiven Health-Writer und 24-Stunden-Abdeckung sind
separat lokal abzunehmen.
