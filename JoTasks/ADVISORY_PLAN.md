<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoTasks: Beratungsplan und beobachteter Fortschritt

Dieses Paket macht den vorhandenen Freitext-Planungsbaustein
`antigravity_planning.py` mit seinen ursprünglichen zwei festen
Testprofilen portabel. Darin enthalten sind:

- Erzeugung der ursprünglichen, exakt gebundenen Plananfrage;
  der freien Zieleingabe wird keine Ausführungsberechtigung entnommen.
- Prüfung einer bereits vorliegenden Modellantwort, geschlossene
  Plan-/Aufgabenschemata, erlaubte Testprofile, eindeutige IDs und
  Ziele, zyklusfreie Abhängigkeiten, deterministische
  Reihenfolge (zuerst ausführbare Abhängigkeiten, danach Priorität
  und ID).
- Beobachtungsansichten für einen gespeicherten privaten Plan
  und vorhandene Batch-Ergebnisbelege. Keine neue Owner-Queue,
  Datenbankverbindung, Modellabfrage, GitHub-Schreiboperation,
  Dienstinstallation oder Hardwareaktion.

## Verwendung ohne Anbieter oder Zugriff auf ein Repository

```python
from JoTasks.advisory_plan import planning_request, validate_plan

request = planning_request("Prüfe ungültige Archive.", "a" * 32)
assert request["execution_authorized"] is False
plan = validate_plan({
    "status": "ready", "reason": "",
    "tasks": [{
        "id": "t1",
        "title": "Archivprüfung",
        "objective": "Doppelte Einträge ablehnen.",
        "test_file": "tests/test_work_source_capsule.py",
        "priority": 50, "depends_on": []
    }]
})
assert plan["tasks"][0]["id"] == "t1"
```

Die beiden festen Profilnamen aus dem vorhandenen **historischen
Planungskontrakt** bleiben zur Kompatibilität seiner gespeicherten
Belege erhalten. Sie bezeichnen Testprofile des ursprünglichen
JoTasks-Quellbaumes, nicht ausführbare Pfade oder die Namen der
portierten öffentlichen Testdateien. Ein generisches Projekt,
ein beliebiger Dateipfad, ein Kommando oder ein nicht abgedecktes
Gesamtziel gehören nicht in diesen Plan. Das aktuelle separate
JoControl-/JoTasks-Projektintegrationsverfahren, seine freie
Auftragszerlegung und die vorhandene Owner-Autorisierung werden hier
nicht neu implementiert oder geändert.

Der vorhandene autorisierte Owner kann eine von ihm erhaltene
Antwort mit `decode_result(request, result, binding)` prüfen: die
exakte Anfrage muss unabhängig vorliegen; die Bindung enthält Schema
`jotasks-native-plan-binding-v1`, positive parent_id, index 0,
approval_id und request_id (je 32 Hex-Zeichen) sowie request_sha256.
Die Ergebnisstruktur enthält binding, stdout als Base64, returncode
und output_sha256. Abweichende Anfrage, Typen, Bindungen, Hashes,
doppelte JSON-Felder und zu große Antworten werden abgewiesen.
Eine passende Anfrage oder Selbstangabe des Modells ist keine
Authentifizierung; die Vertrauenswürdigkeit der Bindung bestimmt
weiterhin der unabhängig autorisierte Owner, **nicht dieser Leser**.
Kein Abruf beim Modell, keine Übernahme eines Vorschlags oder
erneuter Aufruf.

## Status und Belege anzeigen

`summary(raw)` akzeptiert das vorhandene private JSON-Planjournal
als beschränkte Eingabe; gibt Ziel, vorbereiteten Plan, feste Phasen
und überprüfte Formate der Issue-/PR-Zahlen zurück, jedoch kein
MAC, kein ungefiltertes Journal und keine Rohantwort. Die Ergebnisse
können private Freitextziele enthalten und bleiben lokal; nicht
öffentlich teilen. Vorbereitungsabsichten werden nicht als
geschriebene Issues oder PRs dargestellt.

`native_batch_summary(raw)` zeigt ausschließlich die bereits
gespeicherten Belege. `reported_completed` ist der vom Owner gespeicherte
Index; `completed` zählt eindeutige, formal passende PR/CI-Belegpaare
mit übereinstimmendem Commit-Head. Bei gemeldetem Ende ohne vollständige
Belegliste lautet die beobachtete Phase `done_unverified`. Keine
durchlaufende tatsächliche GitHub-Abfrage: diese Belege beweisen
weder eine unabhängige CI-Prüfung noch einen Merge. Die aktuell
autorisierten Liefer-/Mergepfade bleiben dafür zuständig.

## Prüfung und Herkunft

```sh
python3 -B -m unittest discover -s tests -p test_jotasks_advisory_plan.py
```

Nur synthetische Antworten und private Testjournal-Formate.
Die SHA256 der tatsächlichen vorhandenen Originalquellen wurde vor
der Portierung geprüft:

- `antigravity_planning.py`:
  `1bb076531cce2bfca9166e83f1b3015e106c607008aa2877decc9940e8c61932`;
- `native_systemd.py`, ursprüngliche Plananfrage-Zeilen 25–84:
  `18162c48aff3ccc912a3d1047ac4f76589ec402815ae1b70371eca46975b2d45`;
- `jocontrol_tasks.py`, ursprüngliche Batch-Anzeige-Zeilen 166–199:
  `b103467300bb19daf192788c13b3a2cff0ef54e917215a66f6bd36292c6fc097`;
- ursprüngliche Schema-/Darstellungstests
  `test_antigravity_planning.py`:
  `16bf6ed29b8918e45861dd75b896ae6417af46b125699a48dbc49321a1463030`.

Die ursprüngliche gültige synthetische Freitextanfrage liefert
weiter exakt den ursprünglichen Request- und Input-Hash. Die
separaten produktiven Owner-, Runner-, HMAC-, Login- und
Schreiboperationen wurden ausdrücklich nicht übernommen.

Eigene neue Software und Tests: [EUPL-1.2](../LICENSES/EUPL-1.2.txt).
Eigenständige Anleitung: [CC BY-SA 4.0](../LICENSES/CC-BY-SA-4.0.txt).
