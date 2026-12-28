# JoLight / JoStage – überprüfbare Softwareübergabe

Die ursprünglichen V1-Quellmodule für die Softwareübergabe sind hier
als zusammenhängende, rein lokale Prüfwerkzeuge verfügbar. Sie benötigen
Python 3.11+ und für die optionalen Git-Prüfungen ein normales, lokales,
vertrauenswürdiges Git-Repository mit vollständig vorhandenen Objekten.
Keine weiteren Python-Pakete, keine Anmeldung, kein Hardwarezugriff.

Ein `jolight-delivery-v1`-Paket enthält den Zielzweig, den exakten
Elterncommit, den Auftragsbereich, vollständige UTF-8-Dateiinhalte mit
SHA-256 und Dateimodus sowie deklarierte Testergebnisse. Das Format
erlaubt auch Löschvorschläge, aber die Werkzeuge **führen keine
Dateilöschungen, Änderungen am Index, Commits oder Pushes aus**.
Die optionale Patch-Angabe prüft lediglich die angegebenen Dateipfade;
maßgeblich sind die vollständigen Inhalte, nicht der Patch.

Die drei Funktionen der öffentlichen Prüfstrecke:

- `validate_delivery_bundle`: Format, Inhalte, Prüfsummen, erwartete
  Repository-/Branch-/Auftrags-/Parent-Identität, optional die tatsächlichen
  Dateitypen und Aktionen im exakten lokalen Elternbaum.
- `delivery_capsule`: Originalformat gzip+Base64 mit Größen- und
  Hashprüfung; lokale, deterministische Kodierung, Rückgewinnung und
  Metadatenanzeige. Ein explizit angegebener Ausgabepfad wird ausschließlich
  neu angelegt. Ohne Ausgabepfad werden die unveränderten Bytes ausgegeben.
- `verify-index`: Vergleich eines bereits von einem anderen,
  autorisierten Werkzeug vorbereiteten Git-Index mit dem vollständigen
  Manifest, exaktem `HEAD`, Pfaden, Dateimodi und Blob-Prüfsummen.
  Der Index bleibt unverändert.

## Verwendung

Vom Repository-Stamm aus, mit einem selbst erstellten Paket `bundle.json`:

```bash
python3 -B -m JoLight.delivery.validate_delivery_bundle bundle.json
python3 -B -m JoLight.delivery.delivery_capsule encode bundle.json > capsule.txt
python3 -B -m JoLight.delivery.delivery_capsule decode --comment-file capsule.txt --output recovered.json
python3 -B -m JoLight.delivery.delivery_capsule metadata recovered.json
```

Die erwarteten Werte müssen von einem unabhängigen Auftrag stammen,
nicht aus dem erhaltenen Paket. Für die strengere Prüfung können
`--repository`, `--expected-parent`, `--target-branch`, `--expected-scope`
und `--parent-repo-root` hinzugefügt werden. Bei der Dekodierung kann
`--expected-sha256` den unabhängig bekannten Paket-Hash binden.

Wenn in einem vertrauenswürdigen Checkout bereits die erwarteten Änderungen
im Index stehen, lässt sich dieser zusätzlich prüfen:

```bash
python3 -B -m JoLight.delivery.delivery_capsule verify-index recovered.json --root /path/to/checkout
python3 -B -m unittest discover -s tests -p 'test_jolight_delivery*.py'
```

Ein positives Resultat ist **keine Ausführungsberechtigung** und kein
Nachweis, dass deklarierte Tests tatsächlich gelaufen sind, dass der
Remote-Branch noch aktuell ist oder dass eine Datei keine privaten Daten
enthält. Der Aufrufer muss GitHub/CI, Autorisierung, Datenschutz und
den exakten Auftragsumfang separat prüfen; während der lokalen Prüfung
darf kein anderer Prozess Checkout oder Index verändern. Die Kapsel
ist keine Verschlüsselung, Signatur oder Authentifizierung. Niemals
private Inhalte oder Zugangsdaten in öffentliche Kommentare übernehmen.

Die produktive Zustellung/Anwendung, Escrow, Workflows und Owner-Queue
bleiben außerhalb dieses Pakets. Es wird kein zweiter Entwicklungsdienst
eingeführt. Das ursprüngliche Format und die beiden Quellmodule wurden für
die öffentliche, lesende Nutzung übernommen; die produktiven Schreibpfade
sind bewusst nicht enthalten. Die Tests verwenden ausschließlich
synthetische Inhalte und temporäre Test-Repositories.

Code und Schema: MIT; diese Dokumentation: CC BY 4.0, Jo-System / jokusen.
