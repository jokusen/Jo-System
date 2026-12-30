# JoDiag Offline-Ergebnisprüfung

Die vorhandene JoTasks-Quellprüfung für synthetische JoDiag-Testfälle ist
als öffentliche, **rein lesende** Variante nutzbar. Sie bewahrt die
ursprüngliche Plan-/Antwortlogik und den tatsächlichen gepinnten
Quellstand. Kein zweiter Owner, keine Queue, kein Anbieteraufruf,
kein Startbefehl, keine Datenbankübernahme und kein Fahrzeugzugriff.

## Reproduzierbare Quelle

`jokusen/JoDiag` Commit `5011e7216c88fb8cab56f7c2d2cf878d617a80ce`:
253 Dateien, exakter ursprünglicher SHA-256-Inventardigest
`f19e79f0a4143a514c8829a023c66979b3cddfc9f84f12f32ba3fd66248d0de4`,
JoDiag-Quellfingerprint
`ed9b43e40f384af82f2839078a7d5b1ffb53698a77ebe57fb5f89489d7c260d4`.
Ein sauberer, aus dem exakten Commit exportierter Arbeitsbaum ohne
`.git`, zusätzliche Dateien oder Python-Cache ist Voraussetzung.
Die Originale stammen aus dem bestehenden JoTasks-Installationsstand
f11b9d1; die exakten Quellpins und Anpassungen stehen in
`JODIAG_OFFLINE_ORIGINS.json`.

```sh
# Explizit ausgewählter, unveränderter Export; absoluter Pfad.
python3 -m JoTasks.project_jodiag_profile inspect /path/to/jodiag-source
# Die ausgegebene policy zusammen mit dem vertrauenswürdigen Originalplan
# vor der Auswertung unverändert aufbewahren.
python3 -m JoTasks.project_jodiag_profile review /path/to/jodiag-source \
  --plan plan.json --reply reply.json --request REQUEST_ID \
  --expected-policy INSPECT_POLICY
```

Der POSIX-Dateibaum wird beschränkt und mit Deskriptoren geöffnet,
Links/unsichere Metadaten/Änderungen werden abgelehnt. Die ursprüngliche
sortierte relative SHA-256-Zuordnung bleibt identisch. Der Quellstand
wird vor und nach der Antwortprüfung gebunden. Der Plan enthält nur
die erlaubten synthetischen Seeds, exakten Request/Quellfingerprint
und Auswahlzustand. Die Antwort muss mit demselben Plan übereinstimmen;
jede Konfiguration wird unabhängig aus ihrem Seed rekonstruiert.
Fremde Fälle, doppelte Seeds/JSON-Felder, geänderte Konfigurationen,
falsche Prüffelder, Hardwarebehauptungen oder geänderte Quellen
werden verworfen.

`reported_cases` und `reported_passed` sind **berichtete** Ergebnisse.
Eine passende Antwort allein beweist weder einen tatsächlichen Lauf
noch fachliche Korrektheit, Fahrzeugfreiheit oder unabhängige
Containment-/Cleanup-Abnahme. Die öffentliche Review-Policy ist
absichtlich keine private geschützte Owner-/Launcher-Freigabe
und kann keine solche ersetzen.

Der Pfad-spezifische Offline-CI-Test exportiert genau den oben genannten
öffentlichen JoDiag-Commit und führt mit dessen tatsächlichem
`development_handoff.execute` 64 rein synthetische Fälle aus.
Kein Fahrzeug, kein privater Quellbaum und keine produktive DB werden
benutzt. Die öffentliche Prüffunktion selbst führt keinen Testcode aus.

Eigene Software und Tests: EUPL-1.2. Diese Dokumentation: CC BY-SA 4.0.
Vorhandene Rechte der JoDiag-Quellversion bleiben unverändert.
