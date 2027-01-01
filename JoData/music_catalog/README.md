<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoData – Musikkatalog abgleichen und Metadaten vorbereiten

Dieses eigenständig nutzbare Paket basiert auf dem bestehenden JoData-
Musikabgleich: Dateiname, bekannte Metadaten, erweiterter Kandidatenabgleich,
MusicBrainz-Kandidaten, lokaler Nachschlagecache und geprüfte Beitragsentwürfe.
Zwölf Originaldateien (acht Quellen und vier Testdateien) wurden im
Entwicklungsbestand bytegenau gegen SHA-256 abgeglichen; siehe
[ORIGINAL_SOURCES.json](ORIGINAL_SOURCES.json). Die öffentlichen Fassungen
entfernen private Standardpfade, fassen die Original-SQL-Abfragen zusammen
und ergänzen Fehlerprüfungen. Kein neuer Produktivdienst oder Auftragsowner.

## 1. Kataloge offline abgleichen

Erforderlich sind ausdrücklich ausgewählte **geschlossene stabile lokale
SQLite-Kopien**: nicht die gerade geöffnete Datenbank eines laufenden
Dienstes und keine unvollständige Kopie einer WAL-Datenbank. Quelle und
Referenz werden nur lesend geöffnet. Die Ausgabe ist eine **neue** private
SQLite-Datei; eine bereits vorhandene Datei wird nicht überschrieben.

```sh
python -B -m JoData.music_catalog.reconcile kopie-inventar.sqlite kopie-referenz.sqlite neuer-abgleich.sqlite
```

Die JoData-Kopie enthält die bestehenden Tabellen `files`, `scopes`,
`dauer_content`, `dauer_fts`; der Referenzkatalog die Tabelle
`tracks(uri,artist,title)`. Es wird kein Spotify-Dienst abgefragt, kein
Spotify-Konto vorausgesetzt und keine Musikdatei geöffnet. Die
Originalabfragen werden mit lokalem Referenzmaterial benutzt; bei
Metadatentreffern müssen Dateigröße und Änderungszeit des Index übereinstimmen.
Kandidaten nach Dateiname, akzentgefaltetem/umgekehrtem Dateinamen, den
ersten zwei nichtleeren unbeschrifteten Tag-Werten und ungeordneten
gefalteten Tag-Werten bleiben mit Methode und Scope-Zustand getrennt.
Der vorhandene JoData-Index speichert FFprobe-Ausgaben ohne Feldnamen
(`default=nw=1:nk=1`); Reihenfolge und Feldrollen sind nicht belegt.
`first_two_unlabelled_tag_candidate` ersetzt deshalb die irreführende
Bezeichnung `metadata_exact` bei neu erzeugten Abgleichen. Beide
Tag-Heuristiken bleiben Kandidaten, nicht ein Nachweis für Titel/Künstler;
`metadata_tag_roles_verified` ist false. Vorhandene Ergebnisdatenbanken
werden nicht verändert. Ältere oder unbekannte Inventargenerationen werden ausdrücklich
angezeigt. Der Konsolenbericht enthält nur Anzahlen; Pfade und Referenz-IDs
in der lokalen Kandidatendatenbank sind privat.

Mehrere Kandidaten, fehlende Alben und unterschiedliche Versionen werden
nicht zu einer Aufnahmeidentität erklärt. `match_keys.classify` unterscheidet
wie das Original zwischen exaktem Metadatenvergleich, Versionsprüfung,
möglichem Treffer und keinem Treffer. Weder Qualität noch Aufnahmeidentität
noch die Freigabe zur Löschung werden hier festgestellt. Die bestehenden
JoData-Qualitäts- und Sicherungsprüfungen bleiben maßgeblich.

## 2. MusicBrainz-Metadaten bewusst nachschlagen

Alle Funktionen arbeiten ohne Netzwerkanfrage, solange nicht ausdrücklich
`enabled=True` an `fetch` bzw. `tick` übergeben wird. Nachschlagen kann
gewählte private Künstler-/Titeldaten an den jeweiligen Dienst übergeben.
Nur selbst ausgewählte, zur Übermittlung bestimmte Metadaten einreihen;
lokale Pfade, Hörverläufe und Audiodateien gehören nicht in die Warteschlange.
Die vorhandene Cache-Datenbank bleibt privat, z. B. in einem nur für den
Benutzer zugänglichen Verzeichnis.

```python
import sqlite3
from JoData.music_catalog import music_identity, identity_cache

with sqlite3.connect(":memory:") as db:
    identity_cache.setup(db)
    music_identity.enqueue(db, "Example Artist", "Example Track")
    print(identity_cache.tick(db, "maintainer@example.invalid"))  # DISABLED
```

Erst nach Prüfung der ausgewählten Daten und mit eigenen gültigen
Betreiberkontaktangaben den vorhandenen Cache-Tick einschalten.
Eine persistente Cache-Datenbank verwenden und nicht parallel weitere
MusicBrainz-Clients über denselben Prozess betreiben. Der ursprüngliche
1,2-Sekunden-Abstand, persistente Wiederholungsfrist, Retry-After und
60-Sekunden-Reservierung bleiben; veraltete Reservierungsergebnisse können
eine neuere Reservierung nicht mehr überschreiben. Ein nicht erreichbarer
Dienst oder eine ungültige Antwort gilt nicht als fehlender Kandidat.
Die Anfrage ist auf die beiden Leseschnittstellen begrenzt; Weiterleitungen
werden abgelehnt. Beim AcoustID-Nachschlagen werden nur ausdrücklich
bereitgestellte Chromaprint-Daten und gültige eigene Schlüssel verwendet;
es wird kein Fingerprint generiert oder eingereicht. Keine Live-Provider-
Abnahme oder API-Schlüssel enthalten.

Offizielle Referenzen: [MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API),
[Rate Limiting](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting),
[AcoustID Web Service](https://acoustid.org/webservice).

## 3. Fehlende öffentliche Release-Metadaten vorbereiten

`community_drafts.seed/save/review/export_form` übernimmt den ursprünglichen
Release-Entwurf mit Platten/Tracks/Künstlern und belegbarer Quelle
(CD-Booklet, Verpackung, offizielle Künstler-/Labelseite).
Unbekannte Felder, private Netz-/Datei-URLs und unbestätigte Entwürfe
werden abgelehnt. Die Quellenangabe muss der Nutzer anhand echter,
öffentlich belegbarer Informationen prüfen; die Software verifiziert
nicht automatisch das Eigentum oder den Inhalt einer URL. Vor dem
Review prüft der Nutzer auch, ob das Release bereits existiert. Freigabe
und Export sind an den SHA-256 des gespeicherten Inhalts gebunden.

Der lokale HTML-Entwurf zeigt die Angaben sichtbar und enthält keine
automatisch geladenen Ressourcen oder Skripte. Nur ein ausdrücklicher
Klick übergibt die angezeigten Daten an den MusicBrainz-Release-Editor;
die tatsächliche Veröffentlichung dort muss separat überprüft und durch
den Nutzer ausgelöst werden. Kein automatischer Community-Upload.

Offizielle Referenz: [Release Editor Seeding](https://musicbrainz.org/doc/Development/Seeding/Release_Editor).

## Tests und Lizenz

```sh
python -B -m unittest discover -s tests -p 'test_jodata_catalog_*.py' -v
```

Tests verwenden nur erfundene Metadaten und temporäre Datenbankkopien,
einschließlich tatsächlichem CLI-Aufruf und simuliertem Anbieter mit
lokalem Zeitgeber. Keine persönlichen Musikdaten, Audiodateien,
Fingerprint-Datenbanken, Zugangsdaten, API-Antworten, produktive
Installation oder Speicherlöschung.

Eigene Software und Tests: EUPL-1.2. Dokumentation und
Quellenzuordnung: CC-BY-SA-4.0, Namensnennung Jo-System / jokusen.
