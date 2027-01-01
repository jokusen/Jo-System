# JoHome

JoHome ist die Oberfläche für lokale Haus- und Energieübersichten. Die [ursprüngliche passwortgeschützte Web-Oberfläche](web/README.md) kann lokal auf Loopback gestartet und mit ausdrücklich konfigurierten lesenden Datenquellen verbunden werden. Eine vollständige produktive Hausinstallation ist nicht enthalten. Neben dem Temperaturbeispiel steht der vorhandene lesende Verlaufsbaustein für lokale Health-Datenbankkopien zur Verfügung.

## Temperaturbeispiel ausprobieren

Im Hauptordner des Repositorys mit Python 3.10 oder neuer ausführen:

~~~sh
python3 -m JoHome.temperature_demo
~~~

Unter Windows mit installiertem Python-Launcher geht auch:

~~~powershell
py -3 -m JoHome.temperature_demo
~~~

Es sind keine zusätzlichen Pakete nötig. Die Ausgabe zeigt fünf erfundene Zeitpunkte. Um 10:00 Uhr steht **[Messlücke]** statt 0 °C oder eines geschätzten Werts. Das Beispiel ruft keine Daten ab und steuert keine Anlage.

Python-Code: [MIT](../LICENSES/MIT.txt). Erfundene Beispielwerte: [CC0 1.0](../LICENSES/CC0-1.0.txt).

Verwandt: [Messdatenqualität](../JoEnergy/README.md), [Testlaufvergleich](../JoControl/README.md).

## Eigene Temperaturhistorie aus einer Health-Kopie lesen

Der bestehende JoHome-Verlaufsbaustein kann als eigenständige Python-Auswertung
verwendet werden. Er liest eine **konsistente, unveränderliche SQLite-Sicherung**,
nicht die laufend beschriebene Datenbank. Die Sicherung muss mit einem geeigneten
SQLite-Backupverfahren erstellt worden sein; eine bloße Kopie einer aktiven
WAL-Datenbank ist nicht ausreichend. Keine WAL-, SHM- oder Journal-Begleitdateien
dürfen neben der Eingabe liegen. Die Auswertung öffnet die Datei ausschließlich
mit `mode=ro&immutable=1`; keine Verbindung zu Cloud, Sensoren oder Heizung.

~~~sh
python3 -m JoHome.temperature_history "eigene-health-kopie.sqlite3" --heating-key 7 --window 24h
~~~

`7` ist ein fiktiver Schlüssel und muss durch den passenden numerischen
`joenergy`-Schlüssel der eigenen Health-Kopie ersetzt werden. Die Abfrage
erwartet die vorhandene Struktur `samples(ts, payload)` (Unix-Sekunden und
JSON), `room_climate` mit Schema `joenergy-room-cloud-v1` sowie
`joenergy.<key>.temperatures`. Sie liefert ausschließlich die erlaubten
Raumtemperaturen sowie Vorlauf-, Rücklauf-, Heizkreis-Soll- und Außentemperatur
als JSON-Serien in °C. Keine anderen Payload-Felder werden ausgegeben.
Verfügbare Zeitfenster: 6h, 24h, 7d; optional `--at` mit dem gewünschten
Endzeitpunkt in Unix-Sekunden. Maximal 12.000 Quellenzeilen werden ausgewertet;
bei Überschreitung wird kein Teilbericht ausgegeben.

Messwerte mit ungültiger Qualität, nicht plausibler Temperatur oder
veraltetem Zeitstempel werden nicht als gültige Temperatur gewertet.
`null` markiert in vorhandenen Quellenzeilen eine erkannte Messlücke;
`not_due` ist kein Raum-Messfehler. Vollständig fehlende Quellenzeilen
werden nicht rekonstruiert. Raumwerte verwenden den Cloud-Abfragezeitpunkt,
nicht einen bestätigten physischen Sensorzeitpunkt. Heizwerte verwenden den
passiv beobachteten Registerzeitpunkt. Vorlauf/Rücklauf, Sollwert und
Außentemperatur verwenden die jeweiligen bestehenden Plausibilitätsgrenzen
des Health-Writers (−30…90, 0…90 bzw. −60…80 °C). Ein ausdrücklich
unfrischer oder ungültiger Gerätebefund bleibt eine Lücke, keine Messung.
Ältere Verlaufskopien ohne das Gerätefeld `fresh` bleiben lesbar;
die 14-Tage-Abdeckung erfordert weiterhin ausdrücklich `fresh: true`.
Die Ausgabe belegt keine
Wärmepumpen-Regelwirkung und ändert keine Einstellungen.

Der JSON-Export geht auf die lokale Standardausgabe und kann persönliche
Temperaturverläufe enthalten. Ausschließlich privat speichern, nie in die
Eingabedatei umleiten, keine echten Messdaten veröffentlichen. Die Tests
verwenden künstliche SQLite-Dateien und prüfen unter anderem die unveränderte
Eingabe, Quellenauswahl, Messlücken, Bereichsgrenzen und Fehlerfälle.

~~~sh
python3 -m unittest discover -s tests -p test_johome_temperature_history.py -v
~~~

## Temperaturkurven im Browser öffnen

Die vorhandene interaktive JoHome-Kurvenansicht steht auch als lokale, serverlose HTML-Ansicht bereit.

1. Den oben beschriebenen Temperaturverlauf in eine **neue** JSON-Datei exportieren, beispielsweise unter Linux:
   ```sh
   # set -C verhindert das Überschreiben bereits vorhandener Dateien.
   (set -C; python3 -B -m JoHome.temperature_history eigene-health-kopie.sqlite3 --heating-key 7 --window 24h > neuer-verlauf.json)
   ```
   Die Nummer 7 ist ein erfundenes Beispiel. Bei Fehler nicht die leere Ausgabedatei als Verlauf verwenden.
2. Im lokal heruntergeladenen Repository `JoHome/temperature-charts.html` in einem aktuellen Browser öffnen. Die danebenliegenden JS- und CSS-Dateien müssen vorhanden bleiben.
3. Die JSON-Datei mit der Dateiauswahl öffnen. Kurven lassen sich ein- und ausblenden; mit dem Zeitregler und den Pfeilen können gespeicherte Messpunkte betrachtet werden.

Der gespeicherte Zeitbereich (6 h, 24 h oder 7 Tage) wird nicht nachträglich erweitert. Die Zeitausgabe verwendet die Ortszeit des Browsers. Bei der Raumkurve ist der Zeitpunkt der Shelly-Cloud-Abfrage, bei der Wärmepumpenkurve der passive Registerbeobachtungszeitpunkt dargestellt. Das ist keine unabhängige Bestätigung des physischen Sensorzeitpunkts. Explizite Null-Lücken und größere zeitliche Abstände unterbrechen die Linien; es werden keine Werte interpoliert. Die Detailanzeige nennt den tatsächlichen Zeitstempel des nahen gespeicherten Wertes, sofern vorhanden.

Die Ansicht akzeptiert nur das dokumentierte Ausgabeformat bis 8 MiB und höchstens 12.000 Punkte je Kurve. Ungültige Dateien werden zurückgewiesen, die alte Ansicht wird dabei gelöscht. Keine Verbindung zu JoHome oder sonstigen Diensten, keine Speicherung im Browser, kein Upload, kein Steuerbefehl. Die tatsächliche Verlaufsdatei bleibt privat. JavaScript: [MIT](../LICENSES/MIT.txt).

## 14-Tage-Abdeckung der Heizungsmessungen prüfen

Der vorhandene Auswertungskern aus der Heizungs-Historie unterscheidet Tage mit Shelly-Cloud-Abfragen von Tagen mit explizit dokumentierten physischen Sensorzeitstempeln. Für die Wärmepumpe zählt ein 24-Stunden-Abschnitt nur mit mindestens einem passiv beobachteten Satz plausibler Vorlauf-, Rücklauf- und Außenwerte desselben Abschnitts. Ein Sollwert allein ersetzt keinen dieser Messwerte.

```sh
python3 -B -m JoHome.heating_coverage eigene-health-kopie.sqlite3 --heating-key 7
```

Dasselbe Format und dieselbe Anforderung an eine **konsistente, unveränderliche SQLite-Sicherung** wie beim Verlaufsleser oben. Keine laufende Datenbank oder Kopie mit Begleitjournal öffnen. Die Nummer 7 ist ein fiktiver Schlüssel; optional `--at` für einen historischen Bewertungszeitpunkt in Unix-Sekunden. Höchstens 40.000 Quellenzeilen werden ausgewertet, einschließlich angrenzender Quellenzeilen, die wegen erlaubter Zeitstempelversätze Messwerte im Fenster enthalten können. Historische Bewertung erfolgt rückblickend aus der vorliegenden Sicherung; später eingetragene Beobachtungen können dem früheren Messzeitpunkt zugeordnet werden. Das belegt nicht, dass die Daten am Bewertungszeitpunkt schon vorlagen. Bei Überschreitung wird kein Teilbefund ausgegeben.

- `room_cloud_days`: Anzahl der relativen 24-Stunden-Abschnitte mit mindestens einer eingetragenen gültigen Cloud-Abfrage, nicht mit physisch bestätigtem Sensorzeitpunkt.
- `room_verified_days`: Tage mit vom zukünftigen ausdrücklich versionierten Schema `joenergy-room-verified-v1` als individuell datiert und qualitätsgeprüft ausgewiesenen Messungen. Der Leser prüft die Felder und Zeitgrenzen; er beweist weder Herkunft noch physische Messqualität unabhängig.
- `lg_valid_days`: Tage mit mindestens einem gültigen passiven Messwertsatz; gezählt nach Beobachtungszeitstempeln, nicht bloß Datenbankzeilen.

Die 14 Abschnitte enden am Bewertungszeitpunkt und sind keine Kalendertage. Raumkurven und Abdeckungsprüfung verwenden dieselben Plausibilitätsgrenzen wie der bestehende Health-Raumklimaschreiber: innen −30 bis 55 °C, außen −40 bis 65 °C. Werte außerhalb bleiben Lücken, keine Messnachweise. Auch 14/14 bedeuten nicht durchgängige Messdaten, ausreichende Messdichte oder 14 Tage kontinuierlichen Betrieb. Die Ausgabe ist keine Heizkurvenbewertung, kein Einsparnachweis und keine Freigabe zur Regelung: `control_enabled` bleibt false, `recommended_shift_k` bleibt null. `archive_readable` gibt an, ob die beschränkte Abfrage vollständig durchgeführt werden konnte (Code 0); Code 2 bedeutet nicht auswertbar. Kein Zugriff auf Modbus, Cloud oder Heizung, keine Änderungen. Die Daten und Ergebnisse bleiben privat.

Die vorhandene JoHome-Installation kann dieselbe Berechnung über
`history_evidence_from_connection(connection, heating_key=..., now=...)`
verwenden: ausdrücklich vom lokalen Betreiber bereitgestellte SQLite-Verbindung
`mode=ro` mit `query_only=ON` und `trusted_schema=OFF` (bei laufendem
Health-Owner **nicht** `immutable=1`). Ein begrenzter SELECT liest die
konsistente SQLite-Sicht; die Funktion öffnet keine Datei, verändert die
Verbindung nicht und schließt lediglich ihren eigenen Cursor. Damit bleiben
lokale Gateway-Empfangstage, Cloud-Abfragetage und physisch bestätigte
Messungen auch in der produktiven Oberfläche getrennt. Die CLI akzeptiert
weiterhin nur eigenständige Archivkopien. Keine neue Erfassung oder Steuerung.

## Gespeicherte Shelly-BLE-Gateway-Beobachtungen auswerten

Der tatsächliche BTHome-Dekoder und die passive Geräteübersicht aus JoHome
sind jetzt auch als eigenständige Offline-Auswertung verfügbar. Es werden
nur die dokumentierten, unverschlüsselten BTHome-v2-Klimasensorfelder
(optionale Paketnummer, Batterie, Luftfeuchtigkeit und Temperatur) unterstützt.
Periodische Messpakete ohne Paketnummer sowie Messpakete mit Button-Event
werden erkannt; das Button-Feld wird nicht als Aktion verarbeitet.
Siehe [Shelly BLU H&T ZB](https://shelly-api-docs.shelly.cloud/docs-ble/Devices/BLU_ZB/ht_ZB/)
und [BTHome v2](https://bthome.io/format/).

```sh
python3 -B -m JoHome.shelly_inventory eigene-relay-kopie.json
```

Die private Eingabedatei enthält eine explizite historische Referenzzeit
in Unix-Sekunden (`as_of`), eine Liste vollständiger gespeicherter Antworten
von `BLE.CloudRelay.ListInfos` (eine pro Gateway, keine IP-Adresse) und die
optionale Zuordnung bereits bekannter Sensoren (leere Liste möglich).
Beispiel mit fiktiven Daten:

```json
{
  "as_of": 1700000000,
  "pages": [{
    "ts": 1700000000,
    "count": 1,
    "total": 1,
    "offset": 0,
    "devices": [{
      "02:00:00:00:00:01": {
        "last_seen": 1699999995,
        "sdata": {"fcd2": "QAABAVkuLUXgAA=="}
      }
    }]
  }],
  "sensors": [{"mac": "02:00:00:00:00:01", "outdoor": false}]
}
```

Der streng geprüfte Decoder erkennt hier 22,4 °C. Mehrere Beobachtungen
derselben BLE-Adresse werden zusammengefasst. Widersprüche bei gleicher
Empfangszeit (abweichende Messwerte oder verschiedene vorhandene Paketnummern;
eine fehlende Nummer allein ist kein Widerspruch), alte Werte (über 600 Sekunden), zukünftige Empfangszeit oder
unplausible Werte ergeben keine aktuelle Temperatur. Bei zugeordneten
Innensensoren gilt zusätzlich der ursprüngliche Innenbereich −30 bis 55 °C.
Die Seiten müssen vollständig sein; Gateway-Uhrzeit maximal 120 Sekunden
abweichend von der gewählten Referenzzeit. Für die Frische gilt konservativ
das größere Alter aus Gateway-Seitenzeit minus Empfangszeit und Host-
Referenzzeit minus Empfangszeit. Bei mehreren gleichzeitigen Belegen gilt
das größte Alter unabhängig von der Seitenreihenfolge. Ein Empfang in der
Zukunft einer der beiden Uhren gilt nicht als aktuell. Das angezeigte
`gateway_age_seconds` ist somit eine vorsichtige Empfangsalter-Schätzung,
kein bestätigter physischer Messzeitpunkt; die bestehende Web-Kopie rechnet
das seit dem Abruf verstrichene Alter zusätzlich an. Eingabe maximal 384 KiB, ein bis
fünf Seiten mit je höchstens 30 Geräten, bis zu 30 Zuordnungen; höchstens
20 nicht zugeordnete Einträge in der Ausgabe. `gateways_valid` trennt lesbare
Seiten von fehlenden oder ungültigen. Gespeicherte und direkt erfasste
Relay-Seiten melden einheitlich `ok` bei allen gültigen Seiten, `partial`
bei einem Teilausfall und `gateways_unavailable` ohne gültige Seite.
Exit 0 bedeutet mindestens eine gültige Seite, nicht fehlerfreie Sensoren
oder vollständige Abdeckung. Exit 2 bedeutet keine gültige Seite oder kein
auswertbarer Eingang. Die Heizungsübersicht erkennt ältere gespeicherte
Inventare mit `ok` und weniger gültigen als angefragten Seiten anhand ihrer
Zähler als `partial`; widersprüchliche Zähler/Status werden abgewiesen.
Gültige Werte der übrigen Gateways bleiben dabei erhalten.
`decode_rejected_receipts` zählt nicht dekodierbare FCD2-Einträge aus gültigen
Seiten mit plausiblem Empfangszeitstempel und gültiger BLE-Adresse, insgesamt
und je ausgegebenem Sensor. Das sind Relay-Beobachtungen, keine eindeutigen
Funkpakete; fehlende FCD2-Felder und ungültige Seiten zählen nicht dazu. Ein
zugeordneter Sensor ohne gültige Dekodierung (oder mit einem mindestens ebenso
neuen abgewiesenen Eintrag) meldet `decode_rejected` statt einen älteren Wert
als aktuell auszugeben; erkannte gleichzeitige Widersprüche bleiben `conflict`.
Eine neuere gültige Beobachtung kann wieder Werte liefern. Unbekannte Adressen
ohne gültige Dekodierung werden nicht einzeln aufgeführt. `not_seen` bedeutet
keinen auswertbaren FCD2-Eintrag, nicht nachgewiesenen Funkverlust. Es gibt
keine Aussage über die Anzahl physischer Messungen oder Empfangsabdeckung.

`Sensor N` bezeichnet nur die Position in der eigenen Zuordnung,
`Gateway N` die Position der Seite. Keine BLE-Adressen, Paket-IDs, Netzadressen
oder Rohdaten in der Ausgabe. Auch historische Empfangszeiten sind keine
bestätigten physischen Messzeiten; das Modell und die Identität des Sensors
sind ungeprüft. Keine Netzabfrage, Kopplung, Heizungseinstellung oder
Geräteänderung. Ein- und Ausgabedaten gehören nicht ins öffentliche Repository.

## Gespeicherte Shelly-Cloud-Klimadaten auf Frische prüfen

Der vorhandene JoHome-Auswertungskern für GBLE-Shelly-BLU-H&T
(SBHT-203C/SBHT-003C) steht auch ohne Cloud-Verbindung zur Verfügung.
Er liest eine private Kopie der Statusantwort, keine Zugangsdaten:

```sh
python3 -B -m JoHome.shelly_cloud_status eigene-cloud-kopie.json
```

Beispiel mit einem erfundenen Sensor und einer festen Referenzzeit:

```json
{
  "as_of": 1700000000,
  "device_ids": ["EXAMPLE01"],
  "rows": [{
    "id": "EXAMPLE01", "online": 1, "gen": "GBLE", "code": "SBHT-203C",
    "status": {
      "_updated": "2023-11-14 22:13:10",
      "packetid:0": {"id": 0, "pid": 50},
      "temperature:0": {"tC": 22.7},
      "humidity:0": {"rh": 34},
      "devicepower:0": {"battery": {"percent": 100}}
    }
  }]
}
```

Der Bericht enthält hier 22,7 °C, 34 % Luftfeuchtigkeit und 100 % Batterie.
`as_of` ist der bekannte Abfragezeitpunkt der gespeicherten Antwort in
Unix-Sekunden. Er wird nicht automatisch aus der aktuellen Uhr ermittelt.
Die Liste `device_ids` enthält ein bis vier erwartete IDs; `rows` ist die
gespeicherte Liste aus der Statusantwort, nicht eine Konfiguration.
Fehlende, offline gemeldete, unbekannte oder nicht ausreichend aktuelle
Sensoren ergeben keine gültigen Messwerte. Beim Anbieterstatus wird ein
Alter von mehr als 600 Sekunden nicht mehr als frisch eingestuft, auch
wenn das Gerät als online gemeldet ist. Bis zu fünf Sekunden Abweichung
in die Zukunft werden wie im ursprünglichen Reader toleriert.
Die Zeitangabe ohne Zeitzone im bekannten Cloud-Format wird als UTC
interpretiert; auch eine plausible Anbieterzeit ist **kein physisch
bestätigter Sensorzeitpunkt**. `status_recent` beschreibt nur diese
historische Statusprüfung, nicht die tatsächliche Online-Verfügbarkeit
oder vollständige Messdaten. Ungültige einzelne Messwerte bleiben null.

Maximal 200.000 Byte lokale JSON-Eingabe; doppelte JSON-Schlüssel sowie
doppelte oder unerwartete Geräte-IDs werden abgelehnt. Exit 0 bedeutet
auswertbare Antwort, nicht gesunde Sensoren; Exit 2 bedeutet ungültige
Eingabe. Ausgegeben werden Positionsnamen (`Sensor 1` usw.) statt IDs,
keine Paketnummer, keine Rohantwort und keine Zugangsdaten. Die Ergebnisse
enthalten dennoch private Klimadaten. Diese lokal behalten, nicht in
die Eingabedatei umleiten und keine echten Daten ins Repository laden.
Keine Abfrage, Speicherung, Regelung oder Geräteänderung; `control_enabled`
bleibt false.

### Lokale BLE-Gateways direkt abfragen

Der vorhandene JoHome-Relay-Leser und das korrigierte BTHome-Inventar
werden gemeinsam nutzbar: `python3 -B -m JoHome.shelly_relay private-relay-config.json`.
Die Konfiguration enthält genau `version: 1`, `gateways` (Liste von ein
bis fünf explizit bekannten lokalen IPv4-Adressen, optional mit Port)
und `sensors` (die bereits beim Inventar verwendete Liste aus
`mac` und booleschem `outdoor`). Keine fest hinterlegten IPs, Räume,
Geräte oder Zugangsdaten. Konfigurationsdateien privat halten.

Die einmalige Abfrage verwendet ausschließlich den bestehenden
`BLE.CloudRelay.ListInfos`-Lesepfad (HTTP GET). Sie setzt voraus, dass
die Geräte bereits als Relay empfangen werden; weder neue Registrierung
noch Geräteerkennung im Netzwerk, Konfigurationsänderung, Cloud-Zugriff
oder Schaltbefehle. Der Socket-Timeout gilt pro blockierender Operation.
Authentifizierte Endpunkte bleiben unverändert und werden bei
fehlender Berechtigung als nicht erreichbar behandelt.

Das Ergebnis verwendet dasselbe JoHome-Inventarformat und ergänzt
`gateway_results` in Konfigurationsreihenfolge: `valid`,
`transport_unavailable`, `invalid_response` oder `invalid_page`.
Bei einem Teilausfall lautet der Gesamtstatus `partial`; fehlende
oder veraltete Sensordaten bleiben null und sind kein Nachweis eines
Geräteausfalls. Unvollständige Seiten werden nicht als gültige leere
Antwort behandelt; keine automatische Seitennavigation oder Wiederholung.
Exit 0 bedeutet mindestens eine auswertbare Gatewayseite, Exit 2 keine
auswertbare Antwort oder eine ungültige Konfiguration.
Ausgegeben werden Positionsnamen, keine MAC-/IP-Adressen. Die Messdaten
bleiben dennoch privat. Der Empfangszeitpunkt eines Gateway-Pakets
ist nicht der verifizierte physische Messzeitpunkt. LAN-Identität und
Gateway-Uhr sind nicht authentifiziert. Die Funktion ist lokal lesend,
kein Dauerbetrieb und keine Thermondo-Anbindung.

### Gemeinsame Heizungsübersicht mit lokalen und Cloud-Sensorwerten

Die vorhandene Heizungsübersicht verbindet jetzt die schon veröffentlichten
JoEnergy-Registerdecoder sowie lokale und Cloud-Shelly-Auswertungen.
Damit können Raumtemperaturen und der Unterschied zwischen beiden
Messwegen nebeneinander geprüft werden, ohne in die Heizung einzugreifen.

```sh
python3 -B -m JoHome.heating_overview eigene-uebersicht.json
```

Der lokale JSON-Eingang enthält:
- `as_of`: gemeinsamer historischer Referenzzeitpunkt mit Zeitzone.
- `registers`: Rohregister wie bei `JoEnergy.heating_snapshot`, dazu
  `heating_unit` und `meter_unit` (explizite Modbus-Gerätenummern).
- `local`: Ergebnis von `JoHome.shelly_inventory` oder
  `JoHome.shelly_relay`, beziehungsweise null.
- `cloud`: Ergebnis von `JoHome.shelly_cloud_status`, beziehungsweise null.
- `rooms`: Liste eigener Zuordnungen, beispielsweise
  `{"name":"Raum A","target_c":21,"local_slot":"Sensor 1","cloud_slot":"Sensor 2"}`.
  Nicht vorhandene Zuordnungen sind null; für Außensensoren ist
  `target_c` null. Dieselbe Slotnummer darf nicht mehreren Räumen
  zugeordnet werden. Die Nummern in beiden Berichten sind unabhängig
  voneinander! Die Zuordnung zum selben physischen Sensor muss der
  Aufrufer vorab prüfen.

Die Ansicht rechnet das jeweilige berichtete Alter bis zum gemeinsamen
Zeitpunkt fort; vergangene Berichte werden nicht als neue Messung
ausgegeben. Nur Werte innerhalb des bestehenden 600-Sekunden-Fensters
und intern plausible Werte werden verglichen. Cloud-Zeitstempel und
berichtetes Alter müssen zusammenpassen. Lokale Teilausfälle bleiben
sichtbar. Veraltete, fehlende oder widersprüchliche Werte liefern null.
Die Temperaturgrenzen entsprechen der lokalen Inventur (innen -30 bis
55 °C, außen -40 bis 65 °C). `room_coverage` zählt alle konfigurierten
Raumzuordnungen einschließlich Außensensoren und fehlender Zuordnungen:
`total`, `local_mapped`, `cloud_mapped`, `local_recent`, `cloud_recent`,
`both_recent`, `local_only`, `cloud_only`, `neither`. Die letzten vier
Kategorien sind disjunkt; echte Nullwerte zählen, Gateway-Anzahlen nicht.
Der HTML-Bericht zeigt diese Momentaufnahme und die Quellenzustände.
Sie belegt keine dauerhafte Abdeckung oder Freigabe zur Cloud-Abschaltung.
Die Temperaturunterschiede sind Anhaltspunkte, kein Beleg synchroner
Abtastung, Geräteidentität oder Kalibrierung. Die aktuellen LG-Werte
werden mit der gemeinsamen Register-Frische- und Plausibilitätsprüfung
von JoEnergy und JoHealth ausgegeben, wie im Temperaturverlauf.

Keine hinterlegten echten Raumziele, Adressen oder Heizkurven;
keine Steuerempfehlung oder neue Geräteanfrage. Das Ergebnis enthält
die eigenen Raumbezeichnungen und Messwerte und bleibt deshalb privat.
Maximal 5 MiB JSON; Exit 2 bei ungültiger Eingabe. Keine externe
Weitergabe, keine Thermondo-Anbindung und keine Änderung des laufenden
Heizungsbetriebs.

### Lokaler Heizungsbericht: Raumvergleich und Statusverlauf

Die bestehende JoHome-Diagnoseansicht (vier Statuszeilen, Zeitabdeckung
und beobachtete Zustandswechsel) steht als eigenständiger HTML-Bericht
zur Verfügung. Sie verwendet die bereits vorhandenen Auswertungen,
ohne zusätzliche Datenabfrage oder eine zweite Datenhaltung.

```sh
# Private Eingaben und Ausgabe im eigenen geschützten Verzeichnis halten.
(umask 077; python3 -B -m JoHome.heating_report eigene-uebersicht.json \
  eigene-rx-kopie --window 24h > heizungsbericht.html)
```

Der Eingang ist derselbe wie bei `JoHome.heating_overview`; der
Zeitpunkt muss auf eine ganze Sekunde fallen und dient zugleich als
Ende des passiven Modbus-Zeitfensters (6h, 24h oder 7d). Die täglichen
RX-Kopien entsprechen `JoEnergy.heating_timeline`. Im Browser sind
Raumvergleich, LG-Register, Abdeckung, die vier Statuszeilen (EIN/AUS
als Schätzung, Lücken ohne Balken) und die letzten beobachteten
Zustandswechsel sichtbar. Die Zeiten sind UTC. Keine physisch
bestätigte Laufzeit, keine neue Messung, keine Steuerempfehlung.
Keine Scripts, Netzwerkzugriffe oder automatische Veröffentlichung
der persönlichen Messwerte. Die HTML-Datei bleibt privat.

### Historische Heizkurve rechnerisch vergleichen

Die bestehende Heizkurvenansicht steht auch als lokaler HTML-Bericht
zur Verfügung. Zwei selbst dokumentierte, nicht live verifizierte
Menü-Eckpunkte liefern die lineare Interpolation. Eine hypothetische
Verschiebung (in Kelvin) wird daneben visualisiert. Außerhalb der
dokumentierten Außentemperaturspanne erfolgt keine Extrapolation.

Beispiel einer **rein erfundenen** Referenzdatei:

```json
{"status":"historical_menu_record_unverified","recorded_on":"2000-01-01",
 "points":[{"outdoor_c":-10,"flow_target_c":50},
           {"outdoor_c":10,"flow_target_c":30}]}
```

```sh
(umask 077; python3 -B -m JoHome.heating_curve eigene-eckpunkte.json --shift-k 2 > heizkurve.html)
```

Öffne die erzeugte Datei im Browser; es werden keine Scripts oder
Netzwerkzugriffe benötigt. Die Verschiebung (-10 bis +10 K, rein
illustrativ) ist **keine Freigabe, Empfehlung oder Einstellung**. Die
tatsächliche Herstellerkurve, deren Grenzen und Betriebsarten können
abweichen. Keine Gerätekommunikation, keine Thermondo-Anbindung,
keine Heizungsänderung. Eigene Referenzdaten und Ergebnisse privat halten.

### Lokale Netzwerkbestandsaufnahme

Der ursprüngliche eigenständige Linux-Netzwerkcheck aus den JoHome-Unterlagen
steht als `network_inventory.py` zur Verfügung (MIT). Erfasst werden die
vorhandenen Interface-, Routing- und Nachbartabellen. Standardmäßig gibt es
**keine aktiven Netzwerkabfragen**. Benötigt werden Python 3.10+ und `ip`
(iproute2), kein Root.

```sh
python3 -B -m JoHome.network_inventory --out neuer-privater-netzwerkbericht.json
```

Optionale Zusatzbeobachtungen nur im eigenen oder ausdrücklich autorisierten
Netz: `--scan-subnet` nimmt höchstens zwei einzeln angegebene kanonische
private IPv4-/24-Netze an. Es gibt keine vorkonfigurierten Netze. Für jedes
muss genau eine aktive, passend adressierte lokale Schnittstelle vorhanden
sein; andernfalls wird keine Ping-Runde gestartet. Maximal ein ICMP-Versuch
pro Host, an die jeweilige Schnittstelle gebunden, 16 gleichzeitig, keine
Wiederholungen. `--mdns` aktiviert separat eine kurze lokale Dienstsuche
(Avahi). Sie kann Discovery-Anfragen senden. Beide Optionen sind standardmäßig
aus; kein automatischer Dauerbetrieb, kein Portscan, keine HTTP-/Modbus-
Abfragen und keine Gerätekonfiguration. Die optionalen Programme `ping`
und `avahi-browse` müssen vorhanden sein.

Exit 0 bedeutet, dass die angeforderten Beobachtungsschritte ohne erkannte
Ausführungsfehler abgeschlossen wurden, **nicht**, dass alle Geräte
gefunden oder online sind. Exit 1 kennzeichnet einen gespeicherten
Teilbericht; Exit 2 einen ungültigen Aufruf oder nicht speicherbaren Bericht.
Fehlende ICMP- oder mDNS-Antworten beweisen keinen Geräteausfall. Die
Schnittstellenzuordnung ist eine lokale Momentaufnahme, keine
Netzwerkidentitäts- oder Vollständigkeitsprüfung.

Die neue JSON-Datei wird exklusiv mit Modus 0600 in einem vorhandenen
Verzeichnis angelegt. Sie enthält private Netzadressen, Hostnamen,
Nachbar- und Diensteinformationen. Immer lokal behalten; keine echten
Berichte ins öffentliche Repository übernehmen. Die bisherigen
standortspezifischen Standardnetze wurden aus dem Quellcode entfernt.
Die Tests prüfen künstliche Tabellen und simulierte ICMP-/mDNS-Aufrufe;
keine tatsächliche Netzwerksuche auf einem JoSystem-Host.

Bei lokalen Zugriffsrestriktionen (etwa fehlendem Netlink-Zugriff in
einer Sandbox) wird ein Teilbericht mit den jeweiligen Fehlern erzeugt.
Ein solcher lokaler Test ist kein Nachweis erfolgreicher Netzinventur
auf dem Zielrechner. Der eigenständige CLI-Ablauf inklusive exklusiver
Ausgabe wird außerdem gegen ein künstliches `ip`-Programm getestet.

## Lokale Raumhistorie (cloudfrei, ausdrücklich wählen)

Der vorhandene Health-Schreiber kann bereits empfangene, ausdrücklich
zugeordnete JoHome-Relay-Snapshots mit `source="local"` im normalen
`room_climate`-Feld oder zur Parallelabnahme zusätzlich im selben JSON-Payload
als `room_climate_local` (siehe [Health-Writer](../JoHealth/HEALTH_WRITER.md)).
Der Verlauf liest ausschließlich aus der vorhandenen konsistenten Kopie:

```sh
python3 -B -m JoHome.temperature_history eigene-health-kopie.sqlite3 --heating-key 7 --window 24h --room-source local
```

Dieser Modus verwendet nur `joenergy-room-local-v1`; keine Cloud-Ersatzwerte.
Wenn das Schattenfeld vorhanden ist, gilt ausschließlich dieses auch bei
fehlendem/ungültigem Inhalt. Ohne Schattenfeld bleiben bisherige lokale
Zeilen im `room_climate`-Feld lesbar. Cloud und lokale Historie können dadurch
auf derselben bestehenden Datenbankkopie getrennt verglichen werden.
Die Browseransicht kennzeichnet `local_gateway_receipt` als ungefähren
Gateway-Empfang, nicht als physischen Sensorzeitpunkt. Die 14-Tage-Auswertung
zählt lokale Empfangstage separat in `room_local_gateway_days`, ohne sie als
Cloud-Tage oder verifizierte Sensorproben zu werten. Der bisherige Cloud-Modus
bleibt Standard, bis der Betreiber den lokalen Weg separat abgenommen hat.
Keine Gerätekonfiguration, Netzabfrage, Heizungssteuerung oder Cloud-Abschaltung.

### Lokale Empfangs- und Cloud-Abdeckung vergleichen

Für die Parallelabnahme gibt es eine begrenzte, rein lesende Auswertung
derselben konsistenten Health-Datenbankkopie:

```sh
python3 -B -m JoHome.room_source_comparison eigene-health-kopie.sqlite3 --start 1700000000 --end 1700086400
```

Das Zeitfenster ist maximal 24 Stunden, die Unix-Zeitwerte sind nur Beispiele.
Die Auswertung zählt Abfrageversuche ohne `not_due`, gültige Werte und
**unterschiedliche** lokale Gateway-Empfangszeiten pro Raum, Stunden mit
mindestens einem Empfang und Lücken bis zu den gewählten Fenstergrenzen. Später gespeicherte Zeilen innerhalb der
beschränkten Nachlaufzeit können einen Empfang im historischen Fenster
nachweisen; Abfrageversuche zählen ausschließlich im gewählten Intervall.
Widersprüchliche Werte für denselben Zeitstempel werden ausgeschlossen.
Cloud-Abfragezeiten bleiben getrennt. Eine chronologische Eins-zu-eins-
Zuordnung im Abstand von höchstens 300 Sekunden ergibt nur aggregierte
Temperaturdifferenzen, keinen Nachweis von Kalibrierung, physischem
Messzeitpunkt oder vollständiger Abdeckung. Einzelne Temperaturwerte werden
nicht exportiert. Keine Geräte-/Cloud-Abfrage und keine Abschaltfreigabe.

Mit `--environment` werden im selben begrenzten Durchlauf zusätzlich die
bereits gespeicherten Luftfeuchte- und Batterie-Prozentwerte verglichen.
Die Standardausgabe der Temperaturauswertung bleibt unverändert. Jede
Messgröße hat eigene Gültigkeits-, Konflikt-, Lücken- und Paarzähler;
fehlende oder ungültige Prozentwerte zählen nicht als Null. Unterschiede
der Prozentwerte werden in **Prozentpunkten** angegeben, nicht als
relativer Prozentfehler. Cloud-Umweltwerte benötigen die dokumentierte
Cloud-Abfragequalität, lokale Umweltwerte dieselbe bereits geprüfte
Gateway-Empfangszeit wie die Temperatur. Auch dieser Bericht enthält nur
Aggregate und belegt weder physische Messzeit noch Kalibrierung.
