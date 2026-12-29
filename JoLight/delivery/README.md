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

## Read-only GitHub and delivery diagnosis

The original JoStage advisory evaluator and GitHub preflight are published
together with their regression tests. They complement the local capsule and
bundle inspection above; they do not create a queue, worker, additional
approval requirement, or operational limit for JoTasks.

Check an explicitly selected repository, branch, workflow and required jobs:

```sh
python3 -B -m JoLight.delivery.github_preflight \
  --repository jokusen/Jo-System --branch main \
  --workflow .github/workflows/offline.yml --job offline-checks
```

For a still-open same-repository pull request, also supply `--pr NUMBER` and
`--expected-base main` (or its exact intended target). For multiple required
matrix jobs, repeat `--job`. The collector independently reads the branch,
workflow runs, exact run attempt and jobs, then rechecks the run, branch and
PR association. It rejects incomplete pagination and duplicate required jobs.
Only GET requests to the GitHub API are supported; redirects are rejected.
Public queries use no token by default. For a pre-authorized private read,
`--use-github-token` explicitly uses an existing process's `GITHUB_TOKEN`.
Never paste access tokens or private output into public issues.
See the official [workflow runs](https://docs.github.com/en/rest/actions/workflow-runs)
and [workflow jobs](https://docs.github.com/en/rest/actions/workflow-jobs) APIs.

The returned CI result is a point-in-time observation of the specified
workflow/jobs, **not** proof of code review, changed-file scope, provenance,
delivery, installation or authorisation. It deliberately exits 2 even when
CI is green. Do not use it as an automatic merge condition.

The original `automation_gate.py` consumes a caller-supplied snapshot and the
historical `state-machine.json` policy. It labels missing/stale evidence,
scope/parent mismatches, failed substeps, CI, review and duplicate claims.
Its output is advisory only, even when every supplied field claims success;
it never performs an action or proves the snapshot came from GitHub.
The historic policy's fields describe a legacy data contract, not current
development quotas or operator approval rules. It is not automatically
loaded by JoControl or JoTasks.

```sh
python3 -B -m unittest discover -s tests -p test_delivery_github_preflight.py
python3 -B -m unittest discover -s tests -p test_delivery_automation_gate.py
```

The tests use synthetic repositories and identities. Private project branches,
review IDs, credentials and historical operating records are not included.
