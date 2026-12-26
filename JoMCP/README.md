# JoMCP – lesender Statusausschnitt

Das vorhandene JoMCP-Statusformat `jomcp-status-v1` ist jetzt auch
öffentlich nutzbar. Es enthält nur Auftragszahlen nach Zustand aus
JoTasks und JoData, die Zahl aktiver oder noch zu widerrufender
Entwicklungsfreigaben, vier Dienstzustände und freien Speicher in MiB.
Keine Auftragsbeschreibungen, Dateinamen, Zugangsdaten oder Freigabedetails.

Ein vorhandener Statusbericht kann ohne Dienste, Netzwerk oder Datenbank
geprüft werden:

```sh
python3 -B -m JoMCP.status_snapshot validate status.json --as-of 1577880000
```

Der Referenzzeitpunkt ist ausdrücklich vorzugeben (Unix-Sekunden);
Zukunftszeitpunkte und Berichte ab 30 Sekunden Alter werden abgewiesen.
Das bisherige Anzeigezeitfenster von 600 Sekunden ist mit
`--max-age 600` wählbar. Ein akzeptierter Bericht ist formal gültig,
aber keine Authentifizierung des Absenders oder Bestätigung eines
tatsächlich laufenden Dienstes.

## Export aus vorhandenen lokalen Sicherungskopien

```sh
(umask 077; python3 -B -m JoMCP.status_snapshot export \
  eigene-jotasks-kopie.sqlite3 eigene-jodata-kopie.sqlite3 metadata.json > status.json)
```

Eine ausdrücklich bereitgestellte, konsistente, abgeschlossene
SQLite-Sicherung pro Datenbank verwenden (z. B. das Ergebnis eines
SQLite-Backup-Exports), keine Kopie einer noch schreibenden Datenbank
oder eine isolierte Hauptdatei aus einer WAL-Datenbank. Beide müssen
reguläre verschiedene Dateien ohne SQLite-Journalbegleitdateien sein.
Die Auswertung öffnet sie ausschließlich lesend; ein vorhandenes
Journal oder eine während des Lesens geänderte Datei wird abgewiesen.
Das Format selbst kann eine fehlende WAL-Datei nicht erkennen.
Die Abfragen entsprechen dem bestehenden Auftragsschema
(`jobs.status`, `jobs.state` und
`project_development_permissions.active/revoke_pending`).

Beispiel für **erfundene** begleitende Metadaten:

```json
{"observed_at":1577880000,"services":{"jotasks":"active","jocontrol":"active","health":"failed","jodata_timer":"inactive"},"free_mib":42}
```

Der gemeinsame Zeitstempel und die Metadaten werden vom Aufrufer
bereitgestellt, nicht vom Exporter am laufenden Host gemessen.
Unbekannte Zustände, unvollständiges Schema, ungültige Freigabeflags
und unplausible Zähler werden abgewiesen (Exit 2). Der Export und die
Formprüfung sind weder ein Nachweis synchroner Erfassung noch ein
Wiederherstellungsnachweis. Ein numerischer Freigabezähler ist keine
Ausführungsberechtigung.

Der resultierende Status bleibt privat, auch wenn der Programmcode
öffentlich ist. Keine Drive-Veröffentlichung, keine MCP-Server-
Installation, kein Timer, keine neue Auftragswarteschlange und
keine Änderung produktiver Systeme.
