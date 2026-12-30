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

## Lokaler lesender MCP-Server über stdio

Die vorhandene schmale JoMCP-Schnittstelle steht zusätzlich als
MCP-Server mit genau einem Werkzeug zur Verfügung. Benötigt werden
Linux/POSIX mit unterstützten Dateirechten und Node.js ab 22.12
(getestet unter Node 24). Das bestehende SDK der v1-Reihe ist mit
Version 1.32.3 samt Abhängigkeiten festgeschrieben.

```sh
cd JoMCP
npm ci --ignore-scripts --no-audit --no-fund
node --test test_status_server.mjs
# Start durch einen eigenen, ausdrücklich autorisierten lokalen MCP-Client:
node status_server.mjs /pfad/zur/privaten/status.json
```

Der lokale Startprozess legt die einzige lesbare Datei fest; die
MCP-Anfrage darf weder Pfad noch andere Parameter vorgeben.
`get_system_status` liefert ausschließlich den oben beschriebenen
aggregierten Status. Der Server erwartet kanonisches kompaktes,
sortiertes JSON aus dem vorhandenen Exporter (optional mit einem
Zeilenumbruch am Ende), eine reguläre Datei mit Rechten 0600 im
Besitz des ausführenden Nutzers, keine Verknüpfungen, maximal 4096
Bytes. Ab einem berichteten Alter von 120 Sekunden sowie bei
Zukunftszeitpunkten, ungültigen Daten oder einem Leseproblem wird
kein veralteter Ersatzstatus geliefert.

Der Server aktualisiert die Statusdatei nicht, überwacht keine
Geräte, startet keine Aufträge und öffnet keinen Netzwerkport.
Die Zeitangabe bleibt die Angabe des ursprünglichen Erfassers.
Nur einen vertrauenswürdigen Client verbinden: Dieser erhält die
privaten aggregierten Betriebsdaten und kann sie selbst weitergeben.
Keine automatische Installation, Freigabe an externe Dienste oder
Änderung der laufenden Entwicklungszentrale.

## Statusdatei einmalig und atomar aktualisieren

Die vorhandene lokale Refresh-Funktion kann einen gerade erfassten,
gültigen Status in das eigene, vom MCP-Server gelesene Statusverzeichnis
übernehmen. Quelle und Ziel müssen ausdrücklich gewählt werden und
der Status bleibt auf dem Rechner. Auf Linux/POSIX als normaler Nutzer:

```sh
# Beide vorhandenen Verzeichnisse gehören dem Nutzer und haben Modus 0700,
# die bereits erzeugte private Statusdatei Modus 0600.
python3 -B -m JoMCP.status_refresh /privat/quelle/kandidat.json /privat/status
# Der Server wird mit /privat/status/status.json gestartet.
```

Der Kandidat muss jünger als fünf Sekunden sein. Die bestehende
Statusdatei wird höchstens entsprechend dem vorhandenen
Fünf-Sekunden-Intervall erneuert. Bei `NOT_DUE` bleibt sie unverändert,
bei `UPDATED` wurde die neue kanonische Datei atomar aus einer
exklusiv neu angelegten temporären Datei übernommen und zurückgelesen.
Uhr-Rücksprünge, widersprüchliche gleiche Zeitstempel, ältere Kandidaten,
fremde Dateitypen und ungültige vorherige Dateien werden abgewiesen.
Eine Verzeichnissperre verhindert konkurrierende Aktualisierungen durch
diesen Helfer. Ausschließlich ein dediziertes Vertrauensverzeichnis und
diesen einzigen Schreiber verwenden; die Sperre schützt nicht vor
beliebigen anderen Prozessen desselben Nutzers. Nach einem Abbruch
übriggebliebene temporäre Dateien sind inaktiv, blockieren nicht und
werden nicht automatisch gelöscht. Nach einem Fehler beim finalen
Zurücklesen muss der lokale Zustand überprüft werden; kein Erfolg
und kein automatischer erneuter Versuch.

Die Funktion erfasst selbst keine neuen Daten, verändert keine
Messzeit, startet keine Dienste und sendet nichts über das Netzwerk.
Der tatsächliche Erfassungszeitpunkt bleibt eine Angabe des
vorherigen Erfassers. Es wird kein vorhandener JoData- oder
JoTasks-Auftrag gestartet oder verändert.

## Einmaliger lokaler Status aus den laufenden Datenbanken

Auf einem eigenen Linux-System mit den bereits eingerichteten
JoTasks-/JoData-Diensten kann der ursprüngliche lokale Status-Erfasser
einmalig explizit aufgerufen werden. Der normale Dienstnutzer (nicht
root) gibt die zwei tatsächlich zugehörigen Datenbankdateien an.

```sh
# Private, neu benannte Ausgabedatei; kein automatischer Timer:
(umask 077; python3 -B -m JoMCP.live_status /eigene/jotasks.sqlite3 /eigene/jodata.sqlite3 > kandidat.json)
```

Der Erfasser liest die vorhandenen, fest definierten Zähler mit
SQLite `mode=ro` und `query_only`, einschließlich bereits bestätigter
WAL-Transaktionen. Er fragt ausschließlich vier bekannte systemd-
Benutzereinheiten über `systemctl --user show` ab und erfasst
freien Speicher des Root-Dateisystems. Kein Start, Neustart,
Provider-Aufruf, Änderungsbefehl oder Schreibzugriff auf Auftragsdaten.
SQLite kann an normaler WAL-/SHM-Koordination teilnehmen; das ist
kein garantiert schreibfreier forensischer Zugriff. Für solche Zwecke
ausschließlich die abgeschlossene Sicherungskopie verwenden.

Die Abfragen sind getrennte Lesetransaktionen, keine atomare
Mehrquellenmessung. Der Zeitstempel bezeichnet den Beginn der
Statusaufnahme; er wird für die Aktualisierung nicht nachträglich
verjüngt. Vertrauenswürdige lokale Verzeichnisse und unveränderte
Dateipfade vorausgesetzt. Besitzer, Dateityp und Identität werden
geprüft; konkurrierende Datenbankaktivität ist grundsätzlich möglich.
Fehlende Dienste, Sperren, unvollständiges Schema oder veraltete
Erfassung führen zu Exit 2 statt einem scheinbar gültigen Ersatzstatus.
Die Ausgabe entspricht dem bisherigen Statusformat und kann bei
ausreichender Frische an den vorhandenen atomaren Refresh übergeben
werden. Nur der explizite Aufruf erfasst Daten; keine Installation,
kein neuer Zeitplan, keine Weitergabe. Reale Host-Abnahme separat.

## Privater Statusübertragungs-Kandidat

Der vorhandene Drive-Status-Pilot ist separat in [DRIVE_STATUS.md](DRIVE_STATUS.md) dokumentiert. Kein aktiver Upload oder neuer Zeitplan.
