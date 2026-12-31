# JoHealth: gespeicherte Systemzustände diagnostizieren

Die bestehende JoHealth-Auswertung für Systemzustände ist als reine
Offline-Funktion verfügbar. Sie vergleicht vorhandene
`health`-Messsätze ohne zusätzliche Systemabfragen, Dienste oder SMART-Tests.

```sh
python3 -B -m JoHealth.snapshot_diagnostics eigene-zustandskopie.json
```

Der Eingabedatensatz enthält `as_of` (Bezugszeit, Unix-Sekunden),
`current` (vorliegender JoHealth-Snapshot) und optional `previous`
(ein älterer Snapshot). Ein erfundenes minimales Beispiel:

```json
{"as_of":1060,"current":{"ts":1060,"mem_pct":94,"services":{"example.service":"failed"}}}
```

Der Bericht meldet die beiden bekannten Warnregeln (RAM ≥94 %,
Dienst nicht aktiv), kennzeichnet fehlende Messabschnitte als
unverfügbar und bestätigt keine Systemgesundheit. Zusätzlich
verwendet er die vorhandenen Diagnosegrenzen für Temperatursensoren
(70/80 °C), GPU (83 °C), belegten Speicher (90 %), gemeldete
Kernel-Ereignisse und SMART-Warnungen. Diese Grenzen sind
JoHealth-Diagnosehinweise, keine Herstellergrenzwerte.
Ein nicht verfügbarer Dienststatus ist unbekannt, nicht als
funktionierender oder definitiv ausgefallener Dienst bestätigt.
Ein leerer oder fehlender Abschnitt ist kein Nachweis, dass die
jeweilige Abfrage funktioniert oder keine Probleme vorliegen.
Alte Messungen können als historische Warnhinweise sichtbar bleiben;
`snapshot_recent` bezieht sich nur auf das Snapshot-Alter (≤180 s),
nicht auf den unabhängig zu prüfenden Zeitpunkt einzeln gecachter
SMART-/Kernelwerte.

Optional `same_counter_sources: true` **nur** wenn unabhängig bestätigt
wurde, dass vorheriger und aktueller Snapshot vom selben Boot und
denselben Zählerquellen stammen. Dann sind bei einem Abstand von 1
bis 600 Sekunden mittlere Disk-/Netzwerkraten in Bytes/s möglich.
Ein fehlender Wert, ein Zählerrückgang in einer der beiden Richtungen
oder ein ungeeigneter Zeitabstand unterbindet die betreffende
Berechnung. Null ist nur ein tatsächlich unveränderter Zähler,
nicht der Ersatz für einen fehlenden Wert. SMART-Zunahmen werden
nur bei älterem Vergleichssatz, gleicher angegebener
Laufwerksseriennummer und zwei gültigen, zeitlich ansteigenden
SMART-Cache-Zeitstempeln gemeldet. Der vorhandene Altersgrenzwert
von 3700 Sekunden gilt für den aktuellen und den Vergleichscache
(zur jeweiligen Bezugszeit). Fehlende oder alte Cache-Zeitstempel
kennzeichnen den SMART-Abschnitt als unverfügbar; ältere positive
Warnhinweise bleiben sichtbar. Ein Cache-Zeitstempel nach dem
maßgeblichen Snapshot verwirft dessen SMART-Angaben. Die Diagnose
bleibt ein Hinweis aus dem Bericht, kein neuer SMART-Test.

Maximal 4 MiB JSON, 1024 Einträge je ausgewerteter Zuordnung, explizite
Bezugszeit. Exit 0 bedeutet lesbare Auswertung, **nicht**, dass Systeme
gesund sind; Exit 2 bedeutet ungültige Eingabe. Originaldatei bleibt
unverändert, kein Netzwerk, keine Geräte- oder Systemänderung und
keine automatische Reparatur. Seriennummern werden nicht ausgegeben;
Geräte-, Schnittstellen-, Mount- und Dienstnamen können im privaten
Ergebnis stehen. Reale Daten und Berichte nicht veröffentlichen und
Ausgabe niemals in die Eingabedatei umleiten.

[Synthetische Tests](../tests/test_johealth_snapshot_diagnostics.py).
[MIT-Lizenz](../LICENSES/MIT.txt).

## Gespeicherte Systemverläufe auswerten

Der bestehende Dashboard-Verlaufsleser ist als lokale,
schreibfreie Auswertung der vorhandenen Health-Datenbank verfügbar:

```sh
python3 -B -m JoHealth.history eigene-health-kopie.sqlite3 --hours 24 --as-of 1700000000
```

Die Datei muss eine konsistente, separat erstellte SQLite-Sicherung
sein, nicht die laufende Datenbank; SQLite-Journaldateien sind nicht erlaubt.
`--as-of` ist die explizite Bezugszeit in Unix-Sekunden. Erlaubte Zeiträume
sind 1, 6, 24, 72 und 168 Stunden. Das Ergebnis enthält chronologische
Messpunkte für CPU/RAM, Temperaturen, GPU, gespeicherte Disk-/Netzwerkraten
und gemeldete Kernel-Ereignisse. Es enthält außerdem die Anzahl der
gespeicherten WARNING/CRITICAL-Ereignisse genau in diesem Zeitraum.
Keine Gerätenamen, privaten Rohdetails oder Seriennummern in der Ausgabe.
Die eigentlichen Messwerte bleiben dennoch privat.

Gegenüber dem früheren Leser werden fehlende bzw. unvollständig gemeldete
Raten nicht mehr als Null ausgegeben, und spätere oder außerhalb des
Zeitfensters liegende Daten ersetzen keine fehlenden Messungen.
Ungültige, zu große oder zeitlich widersprüchliche JSON-Messsätze bleiben
als explizite Lücken erhalten. Es gelangen höchstens 12.000 Messpunkte
und je 1 MiB Payload in die Verarbeitung; bei zu vielen Messpunkten
einen kürzeren Zeitraum auswählen statt stillschweigend abzuschneiden.
Raten sind Summen vollständig gemeldeter Einträge je Richtung, keine
nachträgliche Bestätigung der Vollständigkeit sämtlicher Host-Zähler.
`stale` kennzeichnet nur das Alter des letzten gespeicherten
Messsatzes (>180 s). Exit 0 bedeutet einen lesbaren Verlauf,
nicht Gesundheit des Systems; Exit 2 keine auswertbare Historie.
Keine Installation, neue Abfrage, Datenbankänderung oder automatische
Reparatur.

## Zustandsübergänge und vorhandene Raumklima-Historie schreiben

Die ursprünglichen, portablen Writer-Bausteine und ihre Verwendung
im bestehenden SQLite-Eigentümer sind in
[HEALTH_WRITER.md](HEALTH_WRITER.md) beschrieben. Keine eigene
Datenerfassung oder Geräteaktion; öffentliche Leser bleiben unverändert.

## Einmaligen Host-Snapshot lokal erfassen

Der ursprüngliche portable lokale Erfassungsadapter ist in
[HOST_TELEMETRY.md](HOST_TELEMETRY.md) beschrieben. Nur ausdrücklicher
Einzelabruf, keine zweite Überwachung oder automatische Installation.

## JoStage-Monitor-Kopie direkt aus dem vorhandenen Verlauf

Die bisher fehlende Original-Projektion aus `health_history.py` für
Laufwerks-, Speicher-, Dienst- und Warnungsanzeige ist als Option desselben
[Verlaufslesers](#gespeicherte-systemverläufe-auswerten) verfügbar:

```sh
python3 -B -m JoHealth.history eigene-health-kopie.sqlite3 --hours 24 --as-of 1700000000 --monitor-copy > neuer-monitor-export.json
```

Explizit eine konsistente abgeschlossene SQLite-Kopie und einen neuen
Ausgabepfad verwenden. Die Ausgabe in
`JoEnergy/snapshots/monitor/index.html` öffnen. Keine zweite Erfassung,
kein zweiter Datenbankleser, kein SMART-Refresh oder Systembefehl. Die
Dateiidentität wird vor und nach dem Lesen geprüft; veränderte Kopien
werden abgelehnt. Chronologie
und Zeitfenster entsprechen dem bestehenden Verlaufsbericht. Der letzte
Messsatz im gewählten Fenster liefert die aktuellen Karten für diesen
historischen Kopierstand, auch wenn dieser Eintrag fehlerhaft ist; kein
Rückgriff auf einen älteren scheinbar gesunden Zustand. Ungültige
Messsätze bleiben als explizite Lücken. Warnmeldungen werden für die exakt
vorangegangenen 24 Stunden aus derselben Kopie projiziert, unabhängig vom
gewählten Diagrammfenster. Nur gültige begrenzte Ereigniscodes,
keine privaten Detailtexte und keine Seriennummern. Lokale Laufwerks- und
Dienstbezeichnungen können dennoch privat sein.

Für SMART wird der vorhandene öffentliche Altersgrenzwert von 3700 Sekunden
wiederverwendet. Ohne plausiblen Zeitstempel bzw. bei veraltetem Cache
bestätigt eine gemeldete Null/False keine Fehlerfreiheit; ältere positive
Warnhinweise bleiben sichtbar. Widersprüchliche zukünftige Zeitstempel
verwerfen die betroffenen Angaben. Es wird kein neuer SMART-Test, kein
physischer Gesundheitsnachweis und keine Lösch- oder Freigabeentscheidung
abgeleitet. Unbekannte Dienste und Speicherwerte bleiben unbekannt.

Das Format ist auf je 5.000 Mess- bzw. Warnungszeilen und 2 MiB begrenzt;
bei zu vielen Daten ein kürzeres Messfenster wählen. Warnungen werden nie
stillschweigend abgeschnitten. Exit 0 bedeutet eine lesbare historische
Kopie; Exit 2 keine auswertbare Kopie. Original-Quellzuordnung in
[MONITOR_ORIGINS.json](MONITOR_ORIGINS.json). Neue Version und Erweiterung
EUPL-1.2; frühere MIT-Freigaben bleiben wirksam. Dokumentation CC-BY-SA-4.0.
