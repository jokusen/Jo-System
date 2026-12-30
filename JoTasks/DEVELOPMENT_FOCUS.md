<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Aktueller Entwicklungsauftrag in der lokalen Auftragsübersicht

Der lesende HTML-Bericht zeigt den aktuellen Entwicklungs-Elternauftrag vor
Warteschlange und Historie, unabhängig von deren Filter und Seite. Wie in der
ursprünglichen JoControl-Auswahl haben laufende oder wartende Entwicklungs-
aufträge Vorrang vor abgeschlossenen; innerhalb der Gruppe entscheidet die
neueste ID. Nur JoControl-Aufträge der drei bekannten Entwicklungstypen zählen.

```sh
python -m JoTasks.jocontrol_view /pfad/zur/geschlossenen-kopie.sqlite /privat/bericht.html --filter done --page 2
```

Standardmäßig werden keine Resultat-Rohdaten eingelesen. Für eine ausdrücklich
private Ansicht können gespeicherte Planvorschläge und Batchfortschritte der
bereits veröffentlichten Formate mit `--include-advisory-plans` angezeigt
werden. Nur die begrenzten, geprüften Zusammenfassungen aus
[advisory_plan.py](advisory_plan.py) werden ausgegeben; private Ziele können
darin vorkommen, daher den Bericht nicht veröffentlichen. Ältere Kopien
ohne Resultatspalte bleiben lesbar. Das aktuelle projektweite Auftragsformat
wird nur mit Metadaten gezeigt, ohne dessen Resultat auszulesen.

Formell passende gespeicherte Lieferbelege und die vom Owner gemeldete
Anzahl werden getrennt angezeigt. Ein früherer Beleg ist weder ein aktueller
GitHub-/CI-Nachweis noch eine Ausführungsberechtigung. Der Bericht startet
nichts, ändert keine Datenbank und verwendet keinen Live-Dienst.

## Herkunft und Prüfung

Die Auswahl und Projektion beruhen auf dem vorhandenen Original
`jocontrol_tasks.py` (SHA-256
`7a9ac95d0f0ff5b1eec558b740ce240b84154beedee06e4dfae1781ce97fddb8`):
Auswahl, Zeilen 315–323 (SHA-256
`28a2f674d576a81edc532cdd9b4cd2ec2832be0d62eeb0ad4ea9941b9da877d7`),
Projektion, Zeilen 477–493 (SHA-256
`442ba15325bbcb1dd34bc2ce56c328c39b89b7d55324a35192140e9dc41ffde2`).
Die vorhandene Originalprüfung
`test_current_plan_remains_visible_above_history_on_every_filter` in
`test_antigravity_planning.py` (SHA-256
`16bf6ed29b8918e45861dd75b896ae6417af46b125699a48dbc49321a1463030`)
wurde auf künstliche Datenbankkopien übertragen. Die neue öffentliche
Prüfung umfasst Filter, Seiten, Priorisierung, private Resultate,
HTML-Ausgabe, Altformat und Beleggrenzen. Die laufende JoControl-Oberfläche
und die produktive Owner-Ausführung bleiben unverändert.

Namensnennung: Jo-System / jokusen.
