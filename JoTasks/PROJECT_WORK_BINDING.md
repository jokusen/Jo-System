# JoControl / JoTasks: exakte projektübergreifende Auftragsbindung

Dieses Paket veröffentlicht die bestehenden lesenden
JoControl-/JoTasks-Verträge für manuelle Work-Übergaben und den
projektübergreifenden Testauftrag. Es ist **keine zweite Steuerung**,
kein neuer Ausführungsweg und kein Auftrag, zusätzliche Freigaben
durchzuführen. Die bisherige Owner-Implementierung bleibt unverändert.

- `jocontrol_software_scope.from_form` verwendet den bereits veröffentlichten
  `JoControl.software_change_contract` mit einem ausdrücklich vom Caller
  geprüften Repository und Parent-Commit. Die ursprüngliche begrenzte
  Dokumentations-/Test-Proposal-Schnittstelle bleibt erhalten, nicht als
  Einschränkung anderer normaler Entwicklungsaufträge.
  `require_commit_scope` prüft einen exakt benannten Single-Parent-Commit,
  vollständige separat gelesene Commit-Dateiliste und den Scope-Trailer;
  eine echte Teilmenge deklarierter Dateien ist zulässig, fremde Pfade,
  fehlende Patch-Angaben, Umbenennungen und Löschungen nicht.
- `project_scope_review.review_project_test_scope` prüft die ursprüngliche
  projektübergreifende Einzeltest-Scope-Review. Statt privater fest
  eingebauter Repository-/Owner-IDs liefert der vertrauenswürdige Caller
  die separat abgenommenen `pins`: Repository, numerische ID, Owner-ID
  und Login, Branch, Base-SHA, Git-Tree-SHA, Workflow-ID und Pfad,
  Testpfad/-profil, Baumumfang, Baseline-Testanzahl, geprüfte
  Git-Datei-Hashes und Dateigrößen sowie genaue erwartete CI-Jobs/Runner
  und erforderliche Schritte. Der Caller liefert unabhängig authentifizierte
  Repository-/Branch-/Commit-/Tree-/CI-/Job-GET-Antworten. Die öffentliche
  Prüfung rekonstruiert den vollständigen Git-Tree mit dem vorhandenen
  Quellpaket-Hashverfahren und kontrolliert auch die Verzeichnis-Hashes,
  Workflow-Identität, Versuchszahl und erforderlichen erfolgreichen
  CI-Schritte. Ein Issue-Text bestimmt niemals die Vertrauenspins.
- `project_work_binding.review_binding` bindet den ursprünglichen
  Issue-Marker, Eigentümer, exakten Draft-PR und einzelnen Marker-Commit an
  den geprüften Basisstand. Die ursprüngliche V2-ID-Berechnung trennt
  Repository- und Issue-Identitäten; Legacy-IDs werden nicht umgedeutet.
  `initial_evidence` projiziert die benötigten Felder, ohne beliebige
  Kontaktdaten oder sonstige API-Metadaten zu übernehmen. Die historische
  lokale Prüfung wird daraus reproduziert, nicht als neue Freigabe behandelt.
- `review_ci_identity` kann die Identität eines zukünftigen CI-Laufes
  gegen eine frisch unabhängig rekonstruierte Bindung prüfen. Das ist
  ausdrücklich **kein Abschlussnachweis**, keine Bestätigung der
  Kandidatendateien oder der Ausführungsumgebung und keine Startfreigabe.
  Eine tatsächliche Owner-Registrierung, funktionale Prüfung und
  Auslieferung bleiben Aufgabe des bestehenden Owners, nicht dieses Codes.

Alle Prüfungen arbeiten rein mit übergebenen Daten und starten weder
Netzwerkzugriffe noch Provider, GitHub-Änderungen, Datenbankschreibvorgänge
oder Hardwareaktionen. Die Test-GET-Antworten sind vollständig synthetisch;
keine tatsächlichen privaten Repository-IDs, Auftrags-IDs, Tokens oder
Owner-Details werden veröffentlicht. Reale lokale Review-Belege sind
weiterhin private Betriebsevidenz. Python-Code MIT, Dokumentation CC BY 4.0.
