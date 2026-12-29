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
