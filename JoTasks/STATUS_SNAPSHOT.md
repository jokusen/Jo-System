# JoControl: Auftragsübersicht aus einer Datenbankkopie

Dieses Paket veröffentlicht die bestehenden JoControl-Abfragen für
Auftragszahlen, Filter, Seiten, gespeicherten GitHub-Rückmeldungsstatus,
Testverlauf und dessen Vergleich. Es ist **keine zweite Entwicklungszentrale**.
Die bisherige Owner-Datenbank und ihre Arbeit bleiben unverändert.

Für eine nachvollziehbare Momentaufnahme eine separat angefertigte,
abgeschlossene, konsistente SQLite-Kopie im Rollback-Journal-Modus angeben. Nicht die laufende
Datenbank öffnen. Bei vorhandenen WAL-, SHM- oder Journal-Dateien wird der
Aufruf abgelehnt; ein aus dem WAL-Modus kopierter Hauptdatei-Header wird ebenfalls abgelehnt. Dieselbe Prüfung verwendet die bestehende Planervorschau. Fehlende Tabellen, ungültige Daten oder eine während des
Lesens veränderte Kopie sind kein Erfolg.

```sh
python3 -m JoTasks.jocontrol_view /eigener/pfad/jobs-kopie.sqlite status.html --filter queued
```

Der neu erzeugte, private lokale HTML-Bericht ist skriptfrei und enthält
keine Aktionen, Formulare oder externen Links. Ein vorhandener Bericht
wird nicht überschrieben; keine neuen Dienste, kein Upload.
Die Filter `all`, `queued`, `paused`, `failed`, `done`, `cancelled`
und Seitenbegrenzung entsprechen der vorhandenen JoControl-Übersicht.
Aktuelle Auftragsnummer, Titel (begrenzt), Typ, Status und Priorität sind
lokale Metadaten; Rohresultate, Auftragsreferenzen, private Repository-Links,
Korrekturentwürfe und Owner-Freigaben werden nicht exportiert.
Den Bericht daher als private Datei behandeln.

`jocontrol_trends.summarize` trennt Altberichte, Baseline, vergleichbare
Fehlerübergänge und Laufzeit-Hinweise. Der bereits veröffentlichte JoControl-Trendvergleich wird wiederverwendet. Übereinstimmende Testsuite-Signaturen
und plausible Messwerte sind Voraussetzung für den Vergleich. Laufzeitänderung
ist kein Nachweis einer Code-Regression. Fehlende GitHub-Synchronisationsdaten
zeigen keine Null-Warteschlange.

`jocontrol_provider_health.project_status` ist der vorhandene kleine,
zeitgebundene Extraktor aus einer ausdrücklich übergebenen JoData-Statuskopie.
Es erfolgt kein HTTP-Aufruf; die Beobachtung ist kein Nachweis aktueller
Verfügbarkeit oder Zulassung zur automatischen Entwicklung.

Quellcode (MIT), Dokumentation (CC BY 4.0). Keine produktiven Daten oder
laufenden Dienste in den Tests; nur temporäre synthetische SQLite-Kopien.
