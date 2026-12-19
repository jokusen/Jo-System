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

Am besten mit einem kleinen Ordner anfangen und beide Ordner während des Vergleichs unverändert lassen. Große Ordner werden vollständig gelesen. Geprüft werden Dateiinhalte und relative Pfade, nicht etwa Berechtigungen, Zeitstempel, leere Ordner, die Unabhängigkeit des Sicherungsdatenträgers oder ein Wiederherstellungsvorgang.

## Große Sicherungsmanifeste prüfen (experimentell)

`manifest_segments` überführt die Metadaten eines vorhandenen JoData-CAS-Manifests in kleine, einzeln per SHA-256 gebundene Abschnitte und rekonstruiert sie anschließend im Speicher. Python 3.10+, keine Zusatzpakete.

```sh
python3 -B -m JoData.manifest_segments "/pfad/zum/manifest.json"
```

Das Eingabeformat ist ein JSON-Objekt mit `schema: "jodata-project-cas-v1"`, `files` (nichtleere Liste aus `path`, `size`, `sha256`) und `omissions` (Liste aus `path`, `reason`). Weitere JSON-Metadaten bleiben erhalten. Die Eingabe und das Gesamtergebnis sind auf 12 MiB begrenzt; ein Abschnitt oder das Hauptmanifest auf 4 MiB, ein Abschnitt auf 1.024 Einträge und jede Liste auf 30.000 Einträge. Bei Fehlern gibt der Befehl Status 2 zurück, ohne einen Teilbericht auszugeben.

Für Integrationen: `split_manifest(raw_bytes)` liefert Hauptmanifest und geordnete Abschnittsbytes, `restore_manifest(root, segments, root_sha256)` rekonstruiert das Manifest. Die vertrauenswürdige SHA-256-Prüfsumme des Hauptmanifests muss separat aufbewahrt werden. Fehlende, vertauschte, zusätzliche oder geänderte Abschnitte werden abgelehnt.

Der CLI-Test erzeugt keine Sicherungsdateien, verwendet keine Cloud und liest keine in der Eingabe referenzierten Nutzdateien. Er prüft lediglich den Metadaten-Rundlauf. Der in diesem Test selbst berechnete Hauptmanifest-Hash ist kein unabhängiger Sicherungsnachweis. Das experimentelle Format ist nicht als produktives JoData-Archivformat freigegeben. Keine Lösch- oder Wiederherstellungsfreigabe. Private Manifeste nicht in öffentliche Issues hochladen.
