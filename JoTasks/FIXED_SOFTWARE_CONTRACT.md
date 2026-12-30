<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoTasks: vorhandener gebundener Software-Testvertrag

Dieses Paket veröffentlicht einen **bestehenden fest begrenzten
Testfall** der JoTasks-Entwicklung: Python-`merge_intervals`, die
Prüfung der zugehörigen Kandidaten und den vorhandenen Korrekturentwurf
nach bestätigtem Testfehler. Es ist kein neuer Testauftrag, kein
generischer Entwicklungsagent, keine zusätzliche Kontingentregel
und kein Ersatz des aktuellen JoTasks-Owners.

## Kandidat prüfen, ohne Code auszuführen

```python
import json
from JoTasks import ai_software_contract as ai

request = ai.request("a" * 32, "b" * 40)  # fiktive IDs
reply = {
    "task_id": request["task_id"],
    "parent_sha": request["parent_sha"],
    "spec_sha256": request["spec_sha256"],
    "path": "intervals.py",
    "content": "def merge_intervals(intervals): return []"
}
candidate = ai.candidate(json.dumps(reply), request)
assert candidate["syntax_checked"]
assert candidate["functional_tests"] == "NOT_RUN"
assert candidate["delivery_status"] == "NOT_DELIVERED"
```

Dieser absichtlich unvollständige Kandidat ist syntaktisch zulässig,
aber fachlich falsch. Ein syntaktischer Kandidat ist **kein**
funktionsfähiges Ergebnis. Der Originalvertrag bindet die Eingabe
an Auftrag, Parent-Commit, Spezifikation und die feste Datei; er
verdichtet und erhält die exakten Quellbytes. Abweichende Inhalte,
Typen, Hashes, Doppelfelder und zusätzliche Dateipfade werden
abgewiesen. Das Parsen/Kompilieren führt die Kandidatenfunktion
nicht aus. Der Quelltext bleibt privat bis zur getrennten Prüfung
und ausdrücklich autorisierten Veröffentlichung.

Numerische Limits in diesem historischen Beispiel sind Bestandteil
des ursprünglichen fest abgegrenzten Testvertrags. Diese Bibliothek
setzt keine realen Modell-/Abonnement-Kontingente, Laufzeiten oder
Kostenbegrenzungen durch; sie startet keinen Anbieter. Die offline
Blockadeanzeige `unavailable()` meldet keine festgestellte
Anbieter-/Kontingentlage.

## Korrekturentwurf

Der bestehende Owner kann nach einem **unabhängig** erhaltenen
passenden fehlgeschlagenen funktionalen Beleg
`correction_draft(...)` prüfen. Der Entwurf enthält die ursprüngliche
Auftrags-ID, Quellen- und Verifier-Prüfsumme, zugelassenen Dateinamen
und erforderliche Testprofile. Keine Rohfehler, Originalquellen oder
Zugangsdaten werden im Entwurf weitergegeben. Der darauffolgende
`correction_plan(draft)` und `correction_candidate(raw, draft)`
binden die manuelle Kandidateneinreichung an diesen Vertrag. Ein
selbst errechneter Hash ist kein Freigabebeleg; der Entwurf muss im
tatsächlichen autorisierten Owner unabhängig registriert und
verifiziert sein. Gleichbleibende Quellbytes werden zurückgewiesen.
Der korrigierte Kandidat bleibt ungeprüft, nicht ausgeführt und
nicht geliefert.

Die genannte ursprüngliche Verifier-SHA identifiziert den damals
geprüften **Original-Verifier**; sie bezeichnet nicht die portable
Fixture-Oracle-Datei dieses Pakets.

## Originaler 157-Fall-Testoracle

`interval_fixture_oracle.audit(source)` prüft die ursprüngliche
begrenzte Syntaxform und kompiliert sie **ohne Ausführung**. Dies ist
keine allgemeine Python-Sicherheitsprüfung oder Sandbox.

`interval_fixture_oracle.verify_fixture(fn)` läuft den tatsächlich
vorhandenen Original-Fallkatalog ab, ausschließlich auf einer
separat erstellten, bereits vertrauenswürdigen lokalen
Testfunktion. 8 Handfälle, 2 Maximalgrößenfälle, 128 deterministische
Zufallsfälle mit unabhängigem Mengenoracle sowie 19 ungültige
Eingaben: insgesamt 157 Prüfungen. Eingabemutation, Alias-Rückgaben,
Typfehler und unecht erfolgreiche Ergebnisse werden zurückgewiesen,
auch in Python mit `-O`.

**Keine generierten oder fremden Kandidaten mit diesem Helfer
ausführen.** Der öffentliche Helfer stellt keine OS-Sandbox und kein
Startprogramm für fremden Quelltext bereit. Die aktuelle unabhängige
Owner-/Sandbox-Prüfung, CI und Review sind separate Aufgaben. Der
portable Bericht `AUTHORED_FIXTURE_ONLY` bestätigt kein geprüftes
Modellresultat, führt absichtlich keinen Quellhash als
Ausführungsbeleg und gibt keinerlei Rechte.

```sh
python3 -B -m unittest discover -s tests -p test_jotasks_ai_software_contract.py
python3 -B -m unittest discover -s tests -p test_jotasks_interval_fixture_oracle.py
```

Bytegenau überprüfte eigene Originale:

- `ai_software.py` SHA256
  `3c4e027fd3bfce9bef21804e0bec10d3976df168975263020be3f376581700a2`;
- `ops/local_ai/interval_verifier.py` SHA256
  `7b5d2d35897083ab2aeeead09f0ed692074b12631ca91714144ef62039efb991`;
- `tests/test_ai_software.py` SHA256
  `c005fc05ff023e2551b4dffe5f9fe31adead118e5e3872b80a95dcab6e085d49`;
- `ops/local_ai/test_interval_verifier.py` SHA256
  `0f81e45a3ffe23e916be327cf12304ad774aea2aee130069613784b0a898beed`.

Die gültige synthetische ursprüngliche Anfrage bleibt bytegenau
kompatibel (Prompt-SHA256
`761a7ed3766b1daaf8a1a7152b8368cac91b498e9987d6fc1e54bd5e08ba1e1e`).
Die tatsächlichen Originalfälle wurden an eine direkt im Test
definierte vertrauenswürdige Funktion übergeben, der alte
`exec`-Pfad und CLI für unbekannte Kandidaten wurden nicht übernommen.

Eigene neue Software und Tests: [EUPL-1.2](../LICENSES/EUPL-1.2.txt);
eigenständige Anleitung: [CC BY-SA 4.0](../LICENSES/CC-BY-SA-4.0.txt).
