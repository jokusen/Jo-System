# JoData: Prüfsummen vergleichen

`manifest_compare.compare` ist ein kleines eigenständiges Beispiel nach dem JoData-Prinzip: zwei vorliegende Prüfsummen-Verzeichnisse im Speicher vergleichen, ohne Dateien zu bewegen. Identische, abweichende, fehlende und zusätzliche Einträge bleiben getrennt.

Die Demo ist kein Datenrettungsprogramm und kein Nachweis einer vollständigen Sicherung. Sie greift nicht auf Laufwerke zu. Der produktive Katalog, Rettungsdaten und Laufwerksregeln gehören nicht zu diesem Repository.

## Offline-Demo starten

Mit Python 3.10 oder neuer im Hauptordner des Repositorys:

```sh
python3 -m JoData.demo
```

Unter Windows geht bei installiertem Python-Launcher auch `py -3 -m JoData.demo`. Es sind keine Zusatzpakete nötig. Die Demo erzeugt ihre Prüfsummen im Speicher und zeigt je einen erfundenen Eintrag in vier Gruppen: `matching` (identisch), `mismatched` (abweichend), `missing` (fehlt) und `extra` (zusätzlich). Sie liest keine Nutzerdaten und verschiebt oder löscht nichts.

Lizenz: [MIT für Python-Code](../LICENSES/MIT.txt).

## Eigene Ordner vergleichen

Dieser Befehl vergleicht **echte Dateien** in zwei lokalen Ordnern. Er liest die Dateien in Blöcken und prüft ihren Inhalt anhand von SHA-256, nicht nur Name oder Größe. Er schreibt, kopiert und löscht keine Nutzerdaten. Starte im Hauptordner des Repositorys:

```sh
python3 -B -m JoData.folder_compare "/pfad/zur/quelle" "/pfad/zur/kopie"
```

Für Windows mit Python-Launcher:

```powershell
py -3 -B -m JoData.folder_compare "C:\Daten\Quelle" "D:\Sicherung\Kopie"
```

Die JSON-Ausgabe enthält die relativen Dateipfade unter `matching`, `mismatched`, `missing` und `extra` (immer aus Sicht der Quelle). Rückgabecode **0**: keine Dateiunterschiede; **1**: Unterschiede; **2**: Vergleich abgebrochen, etwa wegen Lesefehlern oder Links. Der Bericht kann private Dateinamen enthalten; vor dem Teilen bereinigen.

Am besten mit einem kleinen Ordner anfangen und beide Ordner während des Vergleichs unverändert lassen. Große Ordner werden vollständig gelesen.
Nach beiden Prüfsummenläufen werden die beim Lesen erfassten Datei- und
Ordneridentitäten nochmals geprüft. Erkannte nachträgliche Änderungen
(auch ein neuer Eintrag in einem bereits gelesenen Unterordner) brechen
ohne Teilbericht mit Rückgabecode 2 ab. Dafür werden nur Dateimetadaten
erneut abgefragt, nicht alle Inhalte ein zweites Mal. Dies ist keine
atomare Dateisystem-Momentaufnahme; während der Prüfung weiter veränderte
Ordner sind als Sicherungsnachweis ungeeignet. Geprüft werden Dateiinhalte und relative Pfade, nicht etwa Berechtigungen, Zeitstempel, leere Ordner, die Unabhängigkeit des Sicherungsdatenträgers oder ein Wiederherstellungsvorgang.

## Große Sicherungsmanifeste prüfen (experimentell)

`manifest_segments` überführt die Metadaten eines vorhandenen JoData-CAS-Manifests in kleine, einzeln per SHA-256 gebundene Abschnitte und rekonstruiert sie anschließend im Speicher. Python 3.10+, keine Zusatzpakete.

```sh
python3 -B -m JoData.manifest_segments "/pfad/zum/manifest.json"
```

Das Eingabeformat ist ein JSON-Objekt mit `schema: "jodata-project-cas-v1"`, `files` (nichtleere Liste aus `path`, `size`, `sha256`) und `omissions` (Liste aus `path`, `reason`). Weitere JSON-Metadaten bleiben erhalten. Die Eingabe und das Gesamtergebnis sind auf 12 MiB begrenzt; ein Abschnitt oder das Hauptmanifest auf 4 MiB, ein Abschnitt auf 1.024 Einträge und jede Liste auf 30.000 Einträge. Bei Fehlern gibt der Befehl Status 2 zurück, ohne einen Teilbericht auszugeben.

Für Integrationen: `split_manifest(raw_bytes)` liefert Hauptmanifest und geordnete Abschnittsbytes, `restore_manifest(root, segments, root_sha256)` rekonstruiert das Manifest. Die vertrauenswürdige SHA-256-Prüfsumme des Hauptmanifests muss separat aufbewahrt werden. Fehlende, vertauschte, zusätzliche oder geänderte Abschnitte werden abgelehnt.

Der CLI-Test erzeugt keine Sicherungsdateien, verwendet keine Cloud und liest keine in der Eingabe referenzierten Nutzdateien. Er prüft lediglich den Metadaten-Rundlauf. Der in diesem Test selbst berechnete Hauptmanifest-Hash ist kein unabhängiger Sicherungsnachweis. Das experimentelle Format ist nicht als produktives JoData-Archivformat freigegeben. Keine Lösch- oder Wiederherstellungsfreigabe. Private Manifeste nicht in öffentliche Issues hochladen.

## Archivteile planen (experimentell)

`archive_layout.plan_manifest(parent_raw, recipe_raw)` baut auf dem Manifestmodul auf. Die Funktion verarbeitet ausschließlich JSON-Bytes und liefert Hauptmanifest, geordnete Manifestabschnitte, geordnete Teilmanifeste sowie einen Prüfindex. Jeder Teil ist auf 1.024 Dateieinträge, 2.048 Verzeichnisvorfahren und 32 MiB logische Quelldaten begrenzt. Für größere Dateien sind bereits separat ermittelte Chunk-Rezepte mit Pfad, Größe und SHA-256 erforderlich. Diese Funktion erzeugt und prüft keine Chunk-Inhalte. Der Generationsindex bindet die Teilmanifeste und Rezepte per SHA-256; er ist kein unabhängiger Sicherungsbeleg.

Die Eingabe verwendet zusätzlich `project` und `generation` (32 kleine Hexadezimalzeichen). Die Rezepte sind eine JSON-Liste mit je `path`, `size`, `sha256` und `chunks`; eine leere Liste genügt bei Dateien bis 32 MiB. Teilmanifeste sind auf je 4 MiB und zusammen 64 MiB begrenzt, höchstens 4.096 Teile. Die Funktion verwendet ein kooperatives Zeitbudget und bricht bei unzulässigen Metadaten oder überschrittenen Grenzen ab. Das Ergebnis dient ausschließlich der Offline-Planung. Keine Archivdateien, Übertragung, Löschung, produktive Freigabe oder bestätigte Wiederherstellung. Bestehende Generationen bleiben unverändert.

## Archivplanung unabhängig gegenprüfen

`archive_layout_verify.verify_layout(index_raw, index_sha256, root, segments, recipe_raw, parts)` prüft die vollständige geordnete Manifeststruktur gegen eine separat vertrauenswürdig aufbewahrte SHA-256-Prüfsumme des Index. Das ursprüngliche Quellmanifest ist nicht erforderlich. Der Prüfer rekonstruiert es aus den gebundenen Abschnitten, verwendet den vorhandenen Archivplaner und vergleicht sämtliche Teilmanifeste. Fehlende, zusätzliche, vertauschte oder manipulierte Teile führen zum Abbruch. Die Rezeptliste wird in kanonischer JSON-Darstellung gebunden. Abschnitts- und Teilmanifestbytes können als Iteratoren übergeben werden; die erwartete Planung bleibt innerhalb der dokumentierten Metadatenbudgets im Speicher. Ein kooperatives Zeitbudget begrenzt die Arbeit.

Die Funktion liefert ausschließlich einen Metadatenbefund. Sie liest keine Nutzdateien oder Archive und prüft keine Cloud, keinen unabhängigen Datenträger und keine Dateiwiederherstellung. Eine aus dem zu prüfenden Paket selbst berechnete Index-Prüfsumme ersetzt keinen vertrauenswürdigen externen Anker. Keine produktive Freigabe und keine Löschberechtigung.

## JoData weiterentwickeln

Der [eigenständige JoData-Kern](https://github.com/jokusen/JoData) enthält portable Module und Tests mit synthetischen Daten. Für die Tests reichen Python 3.11 oder neuer und die Standardbibliothek. Die Tests sind keine Freigabe zur Installation oder Bereinigung produktiver Laufwerke. Der lesende Ordnervergleich oben bleibt der direkte Einstieg für eigene Daten.

## Musikkatalog und Metadaten

Der [Musikkatalog-Abgleich](music_catalog/README.md) enthält den vorhandenen
Originalansatz zur lokalen Kandidatensuche, den privaten MusicBrainz-Cache
und manuell prüfbare Community-Entwürfe. Er arbeitet auf ausdrücklich
gewählten Katalogkopien und ändert keine Musikdatei, keinen produktiven
JoData-Auftrag und keine Sicherungsfreigabe.
