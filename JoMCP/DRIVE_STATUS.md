<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoMCP: privater Statusübertragungs-Kandidat

Der bestehende Drive-Status-Pilot aus JoTasks umfasst drei Module:

- `drive_status`: nur das vorhandene aggregierte Statusformat, privates
  Einzelziel `status.json`, Dateikennung, Besitz-/Berechtigungsprüfung,
  Hash und unabhängiges Rücklesen. Keine Auftragsinhalte oder Freigaben.
- `drive_journal`: dauerhaftes lokales Belegjournal. Vor einem
  Übertragungsversuch wird der exakte Kandidatenhash atomar festgehalten.
  Ein unklarer Versuch bleibt pending, auch nach Prozessabbruch. Erst
  ein späterer lesender Hashabgleich kann den erfolgreichen Abschluss
  feststellen. Ein alter oder fremder Hash berechtigt nicht zur
  Wiederholung; `REVIEW_REQUIRED` ist kein Erfolg.
- `drive_budget`: optionaler Restzeitrahmen des vorhandenen JoData-Ticks,
  kein eigener Scheduler. Maximal 20 Sekunden Restzeit, Grundarbeit hat
  Vorrang, gemeinsame monotone Deadline und mindestens acht Sekunden
  Reserve vor der Übertragung. Die Zeitwerte stammen aus dem Pilotstand,
  nicht aus einer Laufzeitmessung der öffentlichen Demo.

Der ursprüngliche Code und seine Tests sind in
[DRIVE_STATUS_ORIGINS.json](DRIVE_STATUS_ORIGINS.json) mit SHA-256
referenziert. Für diese Veröffentlichung wird die bereits vorhandene
öffentliche Statusvalidierung verwendet. Neue Regressionen prüfen den
Berechtigungswechsel während des Belegschreibens, rückwärts springende
Uhren und den Umgang mit inaktiven temporären Dateien.

## Lokale, vollständig synthetische Prüfung

Im Wurzelverzeichnis des Repositories als normaler Linux-Nutzer:

```sh
python3 -B -m unittest discover -s tests -p 'test_jomcp_drive*.py' -v
```

Die Tests verwenden ein erfundenes In-Memory-Ziel, lokale temporäre
Verzeichnisse und simulierte rclone-Aufrufe. Die Statusdaten, IDs und
Adressen sind künstlich. Es gibt keinen Netzwerkzugriff, kein
Dienst-Setup, keine zweite Queue und keine Änderung der Jobdaten.
Die Tests prüfen auch den Prozessabbruch direkt nach dem dauerhaften
Beleg, den Fall eines erfolgreichen aber unbestätigten Transfers und
die Sperre gegen eine automatische Wiederholung.

## Grenzen

Der enthaltene ursprüngliche rclone-Adapter ist ein
Integrationsbaustein, kein aktiver Dienst oder Installationsbefehl. Er
ist auf die explizit übergebene Ordner-ID, die konfigurierte
Remote-Bezeichnung `jodata-drive:` und `status.json` begrenzt.
Es werden weder ein Remote noch Zugangsdaten bereitgestellt. Kein
CLI-Einstieg und kein automatischer Aufruf. Ausführende Instanz und
Konfiguration müssen separat autorisiert sowie vertrauenswürdig sein.
Der Betreiber muss vor einer tatsächlichen Nutzung insbesondere
Ressourcengrenzen, Kontobesitz, das private Ziel und die reale
rclone-Metadatenkompatibilität abnehmen. Nur ein kooperierender
Schreiber in einem dedizierten Besitzerverzeichnis (0700) ist zulässig.

Die beiden Remote-Prüfungen sind **kein atomarer Compare-and-Swap**
der Drive-API. Ein anderer Prozess oder eine nach dem letzten Check
geänderte Freigabe kann nicht zuverlässig ausgeschlossen werden.
Keine produktive Nutzung ohne bestätigte exklusive Zielverantwortung.
Der private Status bleibt privat, auch wenn der Quellcode öffentlich
ist. Kein tatsächlicher Upload, keine Freigabe externer Daten, keine
Installation oder Live-Abnahme durch dieses Paket.

Software und neue Softwaretests: EUPL-1.2. Diese Anleitung und die
neue Quellenzuordnung: CC-BY-SA-4.0. Vorhandene Lizenzrechte bleiben
gemäß der [Lizenzübersicht](../LICENSE.md) bestehen.
