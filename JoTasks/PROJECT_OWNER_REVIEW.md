# JoTasks: vorhandene Registrierung und lokaler Umfangsnachweis

Die geprüfte projektübergreifende Bindung gehört in den **bereits
vorhandenen JoTasks-Owner**, nicht in eine neue Datenbank oder Warteschlange.
Dieses Paket veröffentlicht dessen ursprüngliche lokale
Registrierungs- und Umfangsnachweis-Logik als portable Quelle.
Es führt keine zusätzlichen Benutzerfreigaben aus und verändert
keine installierten Dienste oder Datenbanken.

`project_owner_review.register_review` erwartet eine vom authentifizierten
Owner übergebene vorhandene SQLite-Verbindung, frische nachvollziehbare
Review-Daten und den bestätigten Scope-Hash. Es beginnt die bestehende
Owner-Transaktion und registriert einen ausschließlich pausierten
`manual_work_handoff_v1`-Auftrag in der vorhandenen Jobs-Tabelle.
Kein Schema und kein Pfad zu einer realen Installation werden erzeugt.

Eine identische registrierte Anfrage hat dieselbe Job-ID, auch nach einem gespeicherten Umfangsnachweis. Der bereits gespeicherte Auditbeleg bleibt unverändert. Veränderte
Wiederholungen, doppelt gebundene PRs/Branches im selben Repository
und unklare alte Belege werden nicht als neue verfügbare Aufträge
angelegt. Identische PR-Nummern in verschiedenen Repositories bleiben
unabhängig. Ältere konsistente V1-Belege belegen nur ihre Identität;
sie werden nicht zu verifizierten V2-Audits umgedeutet.

Die Rückgabe `transaction_pending` bedeutet, dass der bestehende Owner
noch selbst committen muss, bevor er eine erfolgreiche Speicherung meldet.
Abgelehnte eigene Transaktionen werden zurückgerollt. Ein Commit- oder
Speicherfehler bleibt Aufgabe seiner bestehenden Wiederanlaufregeln.

`project_scope_audit` enthält den vorhandenen lokalen, zeitlich gebundenen
Umfangsnachweis. Ausschließlich der authentifizierte Owner liefert die
frisch geprüfte Bindung, seine private HMAC-Schlüsselbytes und
Operatoridentität. Der Beleg ist an genau den alten Owner-Datensatz
und den Umfang gebunden. Abgelaufene, manipulierte, wiederholte oder
geänderte Belege werden abgewiesen. Gespeichert werden nur der lokale
Scope-Nachweis und der Fingerabdruck der einmaligen Beleg-ID, nicht der
HMAC-Schlüssel oder das MAC-Token. Auch danach bleibt der Auftrag
pausiert; dieser Beleg ist keine Ausführungsberechtigung.

Der vorhandene lesende `jocontrol_tasks.tasks_snapshot` kann optional
mit `project_pins={repository_id: reviewed_pins}` diese lokal
abgespeicherten Nachweise in dieselbe Auftragsübersicht projizieren.
Ohne explizite Pins werden weiterhin keine Rohresultate gelesen.
Mit Pins werden nur relevante pausierte V2-Owner-Records gelesen und
der verifizierte minimale Projektstatus ausgegeben. Kein Rohresultat,
Source-Ref, Schlüssel oder privater Beleg wird im HTML exportiert.
Ein realer lokaler Bericht enthält private Betriebsmetadaten und ist
entsprechend zu behandeln.

Dies ist keine Migration bestehender privater Datenbankrecords:
die portable Version erwartet die separat geprüften öffentlichen
Pin-/Evidenzverträge. Nicht rekonstruierbare historische Daten werden
nicht als verifizierter Start- oder Abschlussnachweis dargestellt.

Tests verwenden ausschließlich synthetische Repository-/CI-Daten,
einen temporären SQLite-Owner und einen künstlichen Schlüssel.
Python-Code MIT, Dokumentation CC BY 4.0.

### Read-only delivery evidence

The original delivery observer and GitHub GET reader are now available as
`JoTasks.project_delivery_review` and `JoTasks.project_work_reader`.
An authenticated owner supplies the reviewed public repository pins and exact
baseline CI run. The reader accepts numeric issue/PR identifiers; it does not
take repository or execution instructions from issue text. It can read an
existing paused owner record through the owner's existing SQLite connection.

The observer compares complete, hash-reconstructed Git trees against the
reviewed baseline plus exactly one inert issue marker. It accepts only additions
to the one reviewed test file, verifies both actual blob contents and the
request/scope trailers, and checks the newest exact associated pull-request
CI run and attempt against the previously reviewed job profiles. Missing,
failed, stale or mismatched evidence cannot be treated as success. The
existing owner row is compared again after network reads. No row, branch,
provider session, hardware or deployment is changed by this observer. It
does not authorize completion or execution, and it is not a replacement for
later native-isolation and owner transaction checks.

Tests use synthetic Git objects, a simulated GET transport and an in-memory
SQLite owner database:
`PYTHONPATH=.:tests python -m unittest test_current_project_delivery test_current_project_work_reader`.
