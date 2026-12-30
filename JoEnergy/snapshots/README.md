<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoEnergy-Display und JoStage-Monitor

Zwei ursprüngliche Bedienoberflächen aus JoEnergy stehen als **historische
lokale Dateiansichten** bereit. Öffne `display/index.html` bzw.
`monitor/index.html` direkt im Browser; wähle dann eine JSON-Kopie aus und
klicke auf Öffnen. Keine Installation oder Server erforderlich. Die Beispiele
in `examples/` enthalten ausschließlich erfundene Werte.

- Display: Netzbezug/Einspeisung, PV-AC, Ladeleistung, Tageswerte,
  Zeitreihe, elektrische Wärmepumpenleistung und Quellenzustände wie in
  der ursprünglichen Tabletansicht. Die Eigenverbrauchsrechnung bleibt
  mangels unabhängiger Topologieprüfung aus. Ein Tarif und eine
  PV-Bezugsleistung für den Ring sind optional; ohne Tarif kein
  Kostenschätzwert, ohne Bezugsleistung kein relativer Ring.
- Monitor: CPU/RAM, Temperaturen, GPU-Leistung, SMART, Speicherdaten,
  Dienstzustände und Warnungsprotokoll. Die Warnungsfrist von 24 Stunden
  und Zeitfilter beziehen sich auf den Kopierstand statt auf die heutige
  Uhrzeit. Unbekannte Zustandsbereiche werden nicht als gesund bezeichnet.
  Die historische Diagrammachse ist 0–100; Werte außerhalb davon sind
  nicht dargestellt, die Zahlenfelder zeigen gelieferte Werte weiterhin.

## Kopie aufbauen

Vorhandene vertrauenswürdige, abgeschlossene JoEnergy-Berichte als JSON
lokal zusammenstellen; kein Abrufskript oder Zugangsschlüssel erforderlich.
Das Beispiel `energy-copy.json` zeigt den Umschlag
`joenergy.display-copy/v1` mit `as_of` (ISO-Zeit mit Zeitzone) und den
vier ursprünglichen Berichtsobjekten `status`, `solar`, `history`,
`heating`. Optional `pv_rated_w` und in `status`
`tariff_eur_per_kwh` angeben. Die Verläufe müssen streng chronologisch
sein. Die Display-Zeitbeschriftung verwendet Europe/Berlin; der
Kopierstand wird zusätzlich als ISO-UTC angegeben.

Das Monitor-Beispiel `monitor-copy.json` nutzt
`jostage.monitor-copy/v1`, ebenfalls mit `as_of`, und das ursprüngliche
Berichtsobjekt `health` (Unix-Sekunden in Messzeilen;
`available` muss ausdrücklich wahr sein). Ein unbekannter Wert bleibt
unbekannt; leere/nicht vorhandene Zustandsbereiche erlauben keine
Gesundheitsaussage. Die Zeitbeschriftung verwendet die lokale Zeitzone
des Browsers. Beide Seiten zeigen den Kopierstand ausdrücklich, niemals
einen Live-Status. Herkunft, Messdatenqualität und Zeitbezug müssen bei
der Erstellung der Kopie geprüft werden; die Anzeige vertraut den
übergebenen Angaben und bestätigt sie nicht unabhängig.

Maximal 2 MiB je Eingabedatei, maximal 5.000 Zeilen je Verlauf oder
Listenbereich. Bei nicht lesbarer/inkonsistenter neuer Kopie wird die alte
Anzeige verborgen. Die Dateien werden nur im Speicher des Browsers
gelesen; keine Verbindung, Speicherung, Schreib- oder Geräteaktion.
Es gibt absichtlich keinen produktiven Authentifizierungsweg,
Service Worker, Hintergrundabruf oder private Gerätekonfiguration.

Nicht mit den echten Live-Dashboards verwechseln. Reale Berichte können
private Anlagen-, Fahrzeug- und Hostdaten enthalten; nicht öffentlich
hochladen. Lizenz: JS, HTML und CSS EUPL-1.2; Anleitung und Beispiele CC-BY-SA-4.0.
[Originalquellen](ORIGINAL_SOURCES.json). Beispiele sind synthetisch.

## Display-Kopie direkt aus lokalen Rohdaten erzeugen

Der ursprüngliche Dashboard-Quellenstatus, Fünf-Minuten-Verlauf und
Tagesbericht können jetzt direkt aus **abgeschlossenen lokalen Kopien**
zusammengestellt werden. Keine Anmeldung oder laufender Server nötig.

```sh
python3 -B -m JoEnergy.snapshots.export_copy \
  --house kopie-haus.jsonl --house-id beispiel-haus \
  --calibration kalibrierung.json \
  --ev kopie-auto.jsonl --ev-id beispiel-auto \
  --pv kopie-pv.jsonl --pv-source-id beispiel-pv \
  --as-of 2024-01-02T18:00:00+01:00 --tariff 0.30 \
  --output display-neu.json
```

Alle Angaben sind erfunden. Die Ausgabe ist eine neu erstellte private
Datei (keine vorhandene Datei wird überschrieben). Im Display öffnen wie
oben beschrieben. Die Berliner Kalendertagesgrenzen und 24 Stunden
UTC-Verlauf sind wie im ursprünglichen Dashboard festgelegt. Tarif und
PV-Nennleistung (`--pv-rated-w`) sind rein optional.

- Haus, EV und Labor (`--lab`, `--lab-id`) sind separat auswählbar.
  Moderne Dateien müssen die ausgewählte read-only Quellrolle
  HOUSE_MAIN, EV_CHARGING bzw. JOLAB_POWER und den expliziten Quellnamen
  enthalten; Zeilenhash und unveränderte vollständige Quellenbeschreibung
  werden geprüft. Keine Vermengung von Quellen oder Zählern.
  Für den Hauszähler ist das [historische Kalibrierungsformat](../GRID_CALENDAR.md)
  zwingend. Nur für gesondert ausgewählte alte Haus-Rohkopien ohne
  Quellmetadaten ist `--legacy-house-copy` statt `--house-id` möglich.
  Deren physische Herkunft bleibt unbelegt.
- PV-AC-Daten werden nie aus dem Hausnetzzähler errechnet. Die
  normalisierte PV-JSONL-Datei muss eine explizit gewählte Quellkennung
  haben. Nur ausdrücklich gewählte reine unbeschriebene PV-Kopien sind
  mit `--pv-unlabelled-copy` möglich. Bei dokumentierten
  900-Sekunden-Intervallen ist die letzte periodische Messung gesondert
  (bis 930 Sekunden), niemals als aktuelle Leistung, sichtbar. Lange
  Intervalle werden nur zwischen zwei so gekennzeichneten Messungen
  bis 930 Sekunden integriert; die übrigen Abstände sind auf höchstens
  60 Sekunden begrenzt. Keine Hochrechnung.
- Die jüngste Beobachtung am oder vor dem Kopierstand gilt, auch wenn sie
  offline ist. Zukunftsdaten oder ältere gültige Werte ersetzen sie nicht.
  Fünf-Minuten-Mittel im 24-Stunden-Fenster werden nur aus vorhandenen
  Werten gebildet. Ungültige Messwerte, bekannte Lücken und
  Konfigurations-/Kalibrierungswechsel trennen den Verlauf.
  Hausnetzenergie folgt der vorhandenen saldierten Tagesintegration.
  Die getrennten EV-/Labor-Zählerdifferenzen sind nur zwischen
  mindestens zwei beobachteten gültigen, nicht rückwärts laufenden
  Zählerständen verfügbar. Bezugs- und Einspeisezähler werden unabhängig
  ausgewertet, mit separatem Beobachtungszeitraum; widersprüchliche Zähler,
  Offline-Zeilen und Konfigurationswechsel werden nicht übersprungen.
- Optional `--heating-report` mit einem bereits erstellten
  [passiven Heizungsmitschnitt-Bericht](../MODBUS_PASSIVE.md) zum exakt
  gleichen Referenzzeitpunkt. Unbestätigte Eastron-Registerwerte bleiben
  unbestätigt, selbst wenn sie frisch sind; keine falsche bestätigte
  Heizungsleistung und keine automatische COP-Steuerung.
- Unbekannte oder nicht gewählte Messbereiche bleiben unbekannt.
  Keine Live-Diagnose, keine Aussage zur tatsächlichen Zählerverdrahtung,
  keine Eigenverbrauchsrechnung (unbestätigte Topologie).
  Grenzen: insgesamt höchstens 500.000 Roh-Messzeilen der drei
  Zählerrollen, maximal 32 Dateien je Rolle mit den bereits geltenden
  Einzeldateigrenzen; PV bis 16 MiB/100.000 Zeilen insgesamt.
  Die Ausgabedatei ist auf 2 MiB begrenzt. Keine Quellkennungen,
  lokalen Pfade oder Geräteinformationen in der Ausgabe; historische
  Messwerte selbst können dennoch privat sein.

[Herkunft der Exportfunktionen](EXPORT_ORIGINS.json). Neue Software
und Tests EUPL-1.2; neue standalone Anleitung CC BY-SA 4.0.

## PC-Status und dokumentierte Ubuntu-Paketupdates

Die ursprüngliche PC-Registerkarte (`pc/index.html`) zeigt CPU, RAM,
Laufzeit, Temperaturen, Dateisysteme, Netzwerkzähler, Dienstzustände und
Update-/Neustarthinweise aus einer **lokalen Zustandskopie** an. Sie ergänzt
den Monitor um die ursprüngliche Paketupdate-Ansicht und verwendet denselben
Dateileser; es gibt keinen weiteren Erfassungsdienst. `examples/pc-copy.json`
zeigt ausschließlich erfundene Werte.

Aus einer vorhandenen, abgeschlossenen Kopie der früheren PC-Status-JSON
(`as_of`, `cpu_percent`, `memory`, `temperatures`, `volumes`, `interfaces`,
`services`, `updates`) oder der bereits öffentlichen JoHealth-Einzelaufnahme:

```sh
python3 -B -m JoEnergy.pc_status vorhandene-pc-kopie.json --output pc-neu.json
python3 -B -m JoEnergy.pc_status vorhandene-johealth-kopie.json --source johealth \
  --update-evidence eigene-update-kopie.json --output pc-neu.json
```

Die zweite Variante verwendet die vorhandenen `JoHealth.host_telemetry`-
Felder und `extra`-Beobachtungen statt neue Sensor-, Mount-, Netzwerk- oder
Dienstabfragen auszuführen. Ein optionaler Updatebeleg ist ein eigenes JSON
mit folgenden Feldern (alle optional):

```json
{
  "settings": "APT::Periodic::Unattended-Upgrade \"1\";",
  "config": "Unattended-Upgrade::Automatic-Reboot \"false\";",
  "log": "2026-01-01 06:00:00 INFO Starting unattended upgrades script\n2026-01-01 06:01:00 INFO All upgrades installed\n",
  "reboot_required": false
}
```

Die Werte sind rein synthetisch. Es werden nur eindeutige wörtliche
`0`/`1`- und `true`/`false`-Zuweisungen interpretiert; fehlende oder
widersprüchliche Belege bleiben unbekannt. Die bekannten deutschen und
englischen Logmeldungen werden getrennt nach Start und Ergebnis ausgegeben,
in ihrer ursprünglichen lokalen Protokollzeit, ohne erfundenen Zeitbezug
zur Messkopie. Eine frühere Ergebnismeldung bestätigt keinen späteren Start.
Legacy-Werte werden als früher gemeldet gekennzeichnet, ohne den
ursprünglichen Null-/False-Status als unabhängig geprüfte Konfiguration zu
interpretieren. Keine Aussage zur effektiven APT-Konfiguration, zu
installierten Aktualisierungen oder zu einem aktuell erforderlichen Neustart.

Die Original-Warnschwellen (CPU 90 %, CPU-Temperatur 85 °C, RAM 92 %, belegtes
Dateisystem 90 %) werden nur bei tatsächlichen numerischen Beobachtungen
angewandt. Unbekannte Zustände und leere Listen bleiben unbekannt; es wird
kein Gesamt-Gesundheitsnachweis erzeugt. Hostname und ursprüngliche separate
Pfad-/Dienst-ID-Felder werden nicht exportiert. Ausgewählte Mountnamen und
andere lokale Bezeichnungen können dennoch persönliche Informationen
enthalten: Kopien privat halten. JSON-Eingaben bis 2 MiB, Ausgabe exklusiv
neu, keine Änderung der Quellen. Die Oberfläche arbeitet ausschließlich
mit der ausgewählten lokalen Kopie, ohne Internet, Geräte oder Authentisierung.
[Originalquellen](PC_ORIGINS.json). Neue Software/Tests EUPL-1.2,
Dokumentation und synthetisches Beispiel CC-BY-SA-4.0.

Die Monitor-Kopie kann auch direkt aus einer konsistenten, abgeschlossenen
JoHealth-SQLite-Sicherung erstellt werden: siehe
[JoHealth – Monitor-Kopie](../../JoHealth/README.md#jostage-monitor-kopie-direkt-aus-dem-vorhandenen-verlauf).
Die ursprüngliche aktuelle Laufwerks-/Speicher-/Dienst-/Warnungsprojektion
wird aus derselben historischen Lesung erzeugt. Veraltete oder nicht
zeitlich belegte unauffällige SMART-Werte gelten nicht als Entwarnung.

## Technische Heizungsregisteransicht

Die ursprüngliche JoEnergy-Heizungsregisterkarte `heating/index.html`
ergänzt die vorhandene JoHome-Raum-/Heizkurvenübersicht um Rohregister,
Funktionscode-/Gerätefilter, zusätzlich beobachtete Abfragegruppen,
Mitschnittqualitätszähler, interne elektrische/thermische Kandidaten, den
separaten Zähler und die ausdrücklich unbestätigte COP-Näherung.
`examples/heating-copy.json` ist ein vollständig synthetisch ausgewerteter
Mitschnitt mit einem Antwort-Timeout und einer COP-Näherung von 2,32.

Die bestehenden lokalen Auswerter können die Kopie ohne erneute Analyse im
Browser und ohne weitere Abfrage direkt erstellen. Die Rollen werden beim
Auswerten gebunden; die folgenden Unit-IDs sind frei erfunden:

```sh
python3 -B -m JoEnergy.heating_capture --source private-mitschnittkopie \
  --as-of 2020-01-01T10:00:20Z --heating-unit 7 --meter-unit 8 \
  --view-copy --output neuer-heizungsbericht.json
python3 -B -m JoEnergy.heating_snapshot eigene-registerkopie.json \
  --heating-unit 7 --meter-unit 8 --view-copy > neuer-heizungsbericht.json
```

Die Datei zum verwendeten Auswertekontext enthält, wie bisher, die
historische Zeit, Registerwerte, Frische, Rohwerte, Schätzwerte und (nur
beim Mitschnitt) Qualitätszähler sowie Anfragen. Es werden keine
Rollen nachträglich erraten. Öffne `heating/index.html` und wähle die
mit `--view-copy` erzeugte Kopie. Ohne diese Option bleibt das bisherige
JSON-Format der Auswerter unverändert.

- `fresh` und `current` beziehen sich nur auf den expliziten Kopierstand.
  Alte/ungültige Werte verschwinden aus den Momentan-Karten, bleiben als
  historische Rohwerte mit Beobachtungszeit und Grund in der Tabelle.
  Echtes `0`/`false` ist nicht fehlend. Keine Anzeige als Live-Zustand.
- Register, Statusbits, elektrische/thermische Zählerwerte und COP sind
  weiterhin **nicht unabhängig bestätigt**; weder Abrechnungs- noch
  Steuerungsnachweis. Ein separater Messkreis darf nicht mit internen
  Verbrauchszählern addiert werden. Die COP-Schätzung bleibt ausschließlich
  die bestehende wasserseitige Rechnung (Wasser ohne Glykolkorrektur).
- Eine bloße Registerkopie besitzt keine dokumentierten Anfragen oder
  Mitschnitt-Qualitätszähler; das wird getrennt von tatsächlichen Nullwerten
  angezeigt. Die Abfragetabelle hat keinen aktiven Modbus-Client.
- Höchstens 5.000 Register bzw. Anfragedatensätze, 2 MiB Ausgabe. Bei zu
  großer Datei den historischen Mitschnitt eingrenzen; keine stillschweigende
  Kürzung. Keine Eingabekopien, private Gerätekennungen oder Rohprotokolle
  veröffentlichen. Browser lädt nur lokale Dateien.

[Originalquellen](HEATING_VIEW_ORIGINS.json); neue Software/Tests EUPL-1.2,
Dokumentation und synthetisches Beispiel CC-BY-SA-4.0. Vorherige MIT-Freigaben
für den Registerauswerter bleiben wirksam.

## Fahrzeugkostenansicht

Die ursprüngliche Vergleichskarte, Monatserinnerung und Eintragslisten sind
in `vehicles/index.html` für eine ausdrückliche historische Kopie verfügbar.
`examples/vehicle-copy.json` enthält ausschließlich synthetische Daten.

```sh
python3 -B -m JoEnergy.vehicle_costs eigene-fahrzeugkopie.json eigene-zaehlerkopie \
  --tariff 0.25 --timezone Europe/Berlin --as-of 2026-02-01T01:00:00Z \
  --view-copy > neuer-fahrzeugbericht.json
```

Wähle die erzeugte Datei in der Ansicht. Ohne `--view-copy` bleibt das
bisherige Berichtsformat unverändert. Der Tarif oben ist ein Beispiel.
Zeitpunkt und IANA-Zeitzone müssen ausdrücklich angegeben sein;
Kilometerstände nach dem Zeitpunkt und Tanktage nach dem lokalen Datum
werden abgelehnt, bevor der Zähler gelesen wird. Die bestehende Berechnung
bleibt unverändert. Fehlende und lückenhafte Intervalle bleiben erkennbar;
Null ist nur ein tatsächlich ausgewerteter Nullwert. Kosten sind keine
Gesamtbetriebskosten; externe Ladungen sowie Änderungen des Akkustands
sind nicht erfasst. Der Erinnerungsstatus gilt zum Kopierzeitpunkt, ohne
Benachrichtigung. Keine Bearbeitung, Löschung oder Netzwerkverbindung.
Private Berichte und Eingabedateien nicht veröffentlichen; Ausgabe niemals
in die Eingabedatei umleiten. Größe höchstens 2 MiB.

[Originalquellen](VEHICLE_VIEW_ORIGINS.json); Software/Tests EUPL-1.2,
Dokumentation und synthetisches Beispiel CC-BY-SA-4.0.

## Monats-, Wochen- und Lastprofilansicht

Die ursprünglichen Dashboard-Karten zum aktuellen Kalendermonat, zu den
letzten sieben lokalen Tagen und zum 24-Stunden-Lastprofil stehen unter
`analytics/index.html` als historische Dateiansicht bereit. Erzeuge
eine Kopie aus **einem** ausdrücklich gewählten Haushalts-Netzmessarchiv,
mit zugehöriger Kalibrierung, Zeitpunkt und IANA-Zeitzone.

```sh
python3 -B -m JoEnergy.snapshots.analytics_copy eigene-hauskopie.jsonl \
  --legacy-house-copy --calibration eigene-kalibrierkopie.json \
  --as-of 2026-02-01T10:00:00Z --timezone Europe/Berlin --tariff 0.25 \
  --output neuer-netzbericht.json
```

Für quellidentifizierte Archive statt `--legacy-house-copy` das vorhandene
`--source-id` mit der eigenen Kennung verwenden. Der Tarif ist optional
und oben nur ein Beispiel; ohne Tarif kein Kostenschätzwert. Der
historische Referenzzeitpunkt liegt fest. Spätere Zeilen beeinflussen die
Auswertung nicht. Der Bericht enthält keine Quelle-ID oder privaten Pfade;
reale Werte bleiben trotzdem privat. Die Ausgabe muss neu sein (keine
Überschreibung). `examples/analytics-copy.json` enthält eine vollständig
synthetische, mit den echten Auswertern erzeugte Reihe.

- Monats- und Wochenwerte verwenden unverändert `grid_calendar`, inklusive
  Zeitumstellung, Kalibrierungsgrenzen und Nettoleistungsintegration.
  Die Abdeckung bezieht sich auf die bis zum Kopierstand verstrichene Zeit,
  nicht den vollständigen Monat. Keine Messintervalle ≠ 0 kWh.
- Die Lastanalyse verwendet unverändert `load_insights.analyze_load`:
  letzte 24 Stunden, auswertbare UTC-Fünf-Minuten-Blöcke, Median/Min/Max
  und bis zu drei Spitzen. Negative Werte bedeuten Einspeisung;
  die Spitzen identifizieren kein einzelnes Gerät. Keine Hochrechnung,
  Abrechnung oder Live-Diagnose.
- Für den ursprünglichen Monats-CSV-Export den bereits vorhandenen
  `python3 -B -m JoEnergy.grid_calendar` mit denselben Quell- und
  Zeitparametern, `--period month --csv neuer-monat.csv` verwenden; bei
  geändertem Tarif/Lückengrenzwert auch diese identisch setzen. Die Ansicht
  startet keinen Server und überträgt keine Berichtsdatei.
- Ungültige oder widersprüchliche Kopien werden nicht angezeigt, die
  ursprüngliche Berechnung wird im Browser nicht wiederholt. Keine
  unabhängige Bestätigung der Messung oder Herkunft.

[Originalquellen](ANALYTICS_VIEW_ORIGINS.json); EUPL-1.2 für neuen eigenen
Code/Tests, CC-BY-SA-4.0 für Anleitung und synthetisches Beispiel.

## Monitor-Hardwaredetails

Die ursprüngliche Hardwaredetailansicht (CPU-Takt und logische Kerne,
Prozesse, GPU-Takt/Lüfter/VRAM, Temperatur-/Drehzahl-/Spannungssensoren,
Netzwerk-Leseraten/Fehler, Datenträger-I/O und Dateisysteme) ist nun in
`monitor/index.html` enthalten, ohne zweite Oberfläche. Die bestehende
`JoHealth.history --monitor-copy`-Auswertung erzeugt die Detailwerte aus
**derselben** letzten gültigen bzw. ausdrücklich unbekannten Messzeile;
kein Rückfall auf eine ältere Messung bei einem ungültigen letzten Eintrag.
Ältere Kopien ohne `details` bleiben lesbar. Das neue Beispiel
`examples/monitor-detail-copy.json` ist aus einer synthetischen
SQLite-Kopie erzeugt.

Die Detailmessung wird zeitlich gebunden und bei veralteter Messung so
gekennzeichnet. Nullwerte bleiben Null, fehlende/ungültige Werte bleiben
unbekannt. I/O-Raten werden übernommen, nicht neu berechnet. Private
Pfade, Adressen, Seriennummern und Rohpayloads werden nicht in die neuen
Detailfelder übernommen; konventionelle Gerätenamen bzw. generische
Bezeichnungen und begrenzte Sensorlabels dienen zur Orientierung.
Die GPU-Leistung misst nicht den vollständigen PC-Verbrauch.
Lüfter- und Netzverbrauchs-Messgeräte-Status sind keine Steuerfunktionen.
Keine Live- oder Geräteaktion; reale Kopien bleiben privat.
[Originalquellen](../../JoHealth/HARDWARE_DETAIL_ORIGINS.json); neuer
eigener Code/Tests EUPL-1.2, Anleitung/Beispiel CC-BY-SA-4.0.
