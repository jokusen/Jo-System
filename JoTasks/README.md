# JoTasks: strukturierte Aufgabenmetriken

**Aktueller Owner-Quellstand:** [JoTasks / JoControl Owner](owner/README.md). Der dort veröffentlichte Originalquellbaum enthält die tatsächliche Aufgabenverwaltung samt Referenzprofil und Regressionssuite. Die folgenden read-only Module bleiben vorhandene Kompatibilitätsoberflächen, kein zweiter Owner.

`telemetry.event` nimmt nur bekannte Zahlenfelder und überprüfte Kennungen entgegen. Damit lassen sich Testergebnisse einheitlich verarbeiten, ohne freie Protokolltexte zu übernehmen.

Diese Fassung enthält keinen Aufgabenläufer, Zugriff auf externe Dienste, Freigaben oder Host-Konfiguration. Der [Offline-Test](../tests/test_offline_modules.py) nutzt erfundene Kennungen und Zahlen.

## Ressourcenkoordination mit JoData

Der vorhandene Planungskern `resource_coordination.plan` bewertet übergebene Metadaten der beiden bestehenden Warteschlangen. Er empfiehlt, laufende Arbeit zu beenden, fällige Priorität-0-Prüfungen nicht zu verdrängen, optionale Arbeit bei Ressourcenengpässen zurückzustellen und bei konkurrierender optionaler Arbeit anhand der letzten beobachteten Abschlüsse abzuwechseln.

Mit Python 3.10+ können vorbereitete, vollständige lokale JSON-Zustandskopien ausgewertet werden:

```sh
python3 -B -m JoTasks.resource_coordination eigene-warteschlangen-kopie.json
```

Erfundenes Beispiel für eine mögliche Eingabe zum Bewertungszeitpunkt 1000:

```json
{
  "now": 1000,
  "data": [["sha256/beispiel", "analyse", 4, 900, "CONTINUE", 950]],
  "tasks": [["queued", 900, null, 1]],
  "tasks_running": 0,
  "reasons": []
}
```

- `data`: Zeilen aus Name, Gruppe, Priorität (0–100), Fälligkeitszeit, Status, letztem Abschlusszeitpunkt oder null.
- `tasks`: Zeilen aus Status, Fälligkeitszeit, Abschlusszeitpunkt oder null und Übereinstimmungsmerkmal (0/1) für eine geplante kurze Prüfung. Bei wartenden Einträgen bezeichnet 1 eine aktuell passende geplante Prüfung; bei abgeschlossenen Einträgen bezeichnet 1 einen nachgewiesenen Abschluss dieser Aufgabenklasse, unabhängig von inzwischen abgelaufenen Freigaben. Nicht passende Abschlüsse (0) verändern die Reihenfolge nicht. Den ursprünglichen, nur für wartende Aufträge ermittelten Freigabewert deshalb nicht unverändert als Abschlussmerkmal exportieren.
- `tasks_running`: Zahl **aller** laufenden JoTasks-Aufträge, nicht nur der in `tasks` dargestellten geplanten Prüfungen.
- `reasons`: bereits beobachtete Ressourcenhindernisse aus der bestehenden Ressourcenprüfung. Leere Liste nur bei tatsächlich vorliegenden Prüfergebnissen ohne Hindernisse.
- `now`: gemeinsamer beobachteter Bewertungszeitpunkt; alle Zeiten in Unix-Sekunden bzw. in der synthetischen Eingabe derselben Zeitbasis.

Das Beispiel ergibt `SHORT_CHECK_WINDOW`. Der Leser begrenzt die Eingabe auf 256 KiB und je 256 Zeilen pro Liste; fehlerhafte Eingaben liefern `MEASUREMENTS_UNKNOWN` (Rückgabecode 2). Der Aufrufer muss Vollständigkeit, gemeinsame Zeitbasis, Aktualität und Herkunft der Metadaten vor Verwendung selbst nachweisen. Der Planungskern liest keine produktiven Warteschlangen, startet nichts, reserviert keine Ressourcen und erteilt keine Freigaben. `authorizes_execution` bleibt immer false. Eine Empfehlung ist weder eine Zusage noch ein Schutz vor Rennen zwischen unabhängigen Lesern. Die vorhandenen JoData-/JoTasks-Warteschlangen und ihre geprüften Freigabewege bleiben maßgeblich; die private Host-Anbindung ist hier nicht enthalten. Reale Auftragsnamen, Gründe und Ausgaben nicht öffentlich weitergeben.

Python-Code: [MIT](../LICENSES/MIT.txt).

## Passive Auswertung eines SMART-Protokollsatzes

Der vorhandene Parser aus der passiven Zustandsdiagnose wertet unter Linux (Python 3.10+ mit IANA-Zeitzonendaten) eine **bereits gesicherte einzelne vollständige ASCII-Zeile** eines smartd-Attributprotokolls aus. Keine Gerätepfade, kein SMART-Befehl, keine Änderung an Datenträgern oder smartd.

```sh
python3 -B -m JoTasks.smart_record kopierte-messzeile.csv --format nvme --timezone Europe/Berlin
```

Format und Zeitzone des aufzeichnenden Hosts müssen zutreffen. Beispielsatz (erfunden):

```text
2026-01-01 10:00:00;critical-warning;0;media-errors;0;available-spare;100;available-spare-threshold;10;
```

Die Zeile muss mit einem Zeilenumbruch enden. ATA-Protokolle verwenden `--format ata` und die jeweils drei Felder Attribut-ID, normierter Wert und Rohwert. NVMe-Protokolle verwenden die Zweiergruppen Schlüssel/Wert. Der Parser prüft die bereits vorhandenen Indikatoren (ATA 5, 197, 198, 199; NVMe critical-warning, media-errors und available-spare relativ zur Schwelle). Mehrdeutige lokale Zeitangaben, zukünftige und mehr als 3700 Sekunden alte Datensätze, unvollständige oder doppelte Einträge werden abgewiesen. Mit `--as-of` können historische Zeilen relativ zu einer ausdrücklich übergebenen Unix-Zeit bewertet werden; der Bericht kennzeichnet dies und nennt den Bewertungszeitpunkt.

`unremarkable=true` bedeutet nur, dass die genannten Indikatoren im vorgelegten Satz unauffällig sind. False bedeutet auffällig oder erforderliche Angaben fehlen. Null (Code 2) bedeutet nicht auswertbar. Code 0 ist keine Gesundheitsbestätigung. Keine Identitäts-, Herkunfts- oder Integritätsprüfung des ursprünglichen Datenträgers, keine vollständige SMART-Analyse und keine Freigabe für weitere Datenträgeraktionen. Kein Live-SMART-Collector, keine privaten Gerätekennungen, keine Rohdaten veröffentlichen.

## Numerische Ergebnisse aus Testprotokollen lesen

Der bestehende JoTasks-Parser ist als eigenständige Auswertung für abgeschlossene lokale pytest-Protokollkopien verfügbar:

```sh
python3 -B -m JoTasks.run_history eigener-testlauf.log
```

Der Parser gibt nur die Zahlen zu bestandenen, fehlgeschlagenen, mit Fehler beendeten und übersprungenen Tests, die Dauer in Millisekunden und eine kurze daraus erzeugte Zusammenfassung aus. Er versteht beispielsweise `31 passed, 1 failed in 4.05s` sowie eine mit Gleichheitszeichen umrahmte pytest-Zeile. ANSI-SGR-Farbcodes werden entfernt; für automatisch erfasste Protokolle empfiehlt sich pytest mit `--color=no`. Eine abschließende Meldung `no tests ran in …` verwirft eine frühere Zusammenfassung desselben Protokolls. Warnungen zählen nicht als Tests. Nicht unterstützte Testkategorien (etwa xfailed/xpassed/deselected), widersprüchliche, übergroße oder fehlende Zusammenfassungen werden nicht als vollständiger Testnachweis ausgegeben. Eingabe: eine vertrauenswürdige UTF-8-Protokollkopie bis 2 MiB aus einem einzelnen Lauf, keine Live-Protokolldatei. Rückgabecode 0 bedeutet nur, dass die Zahlen extrahiert werden konnten; Code 2 bedeutet keine solche Auswertung. Ein Protokolltext beweist nicht, dass die Tests ausgeführt wurden oder erfolgreich waren.

Die strukturierten Zahlen können für den [Testlaufvergleich in JoControl](../JoControl/README.md#testlauf-ergebnisse-vergleichen) verwendet werden, zusammen mit separat bestätigtem Exit-Status und Quell-/Testsuite-Nachweis. Keine Rohprotokolle, lokalen Pfade oder Auftragsdaten ausgegeben, keine Datenbank verändert, keine Tests gestartet.

## Lokaler Aufgabenorganisator: Vorschläge statt Auftragsausführung

Der vorhandene regelbasierte JoControl-Organisator und seine unabhängige
Risikoauswertung sind als reine Offline-Funktionen verfügbar. Sie empfehlen
eine organisatorische Projektgruppe und Priorität und markieren erkannte
Prüfanlässe. Das Verfahren ist deterministisch und benötigt kein KI-Modell.

```sh
printf '%s\n' '{"task_text":"Dringend: JoHome Diagrammanzeige im Dashboard korrigieren."}' | python3 -B -m JoTasks.organizer_policy
```

Dieser fiktive Auftrag ergibt `project_id=johome`, Priorität 70 und immer
`needs_operator_triage=true` sowie `can_dispatch=false`. Die vorhandenen
Gruppen sind JoHome, JoEnergy, JoStage (auch JoLight, VisionLab, JoCam,
JoPower) und JoControl (auch JoTasks). Andere Projekte, mehrdeutige
Zuordnungen oder unbekannte Anliegen können ohne Zuordnung bleiben.
Prioritäten sind Vorschläge, keine Änderung an einer Warteschlange.

Optional kann eine bereits vorliegende (nicht vertrauenswürdige)
Modellantwort als JSON-Zeichenkette im Feld `model` mitgegeben werden:

```json
{
  "task_text": "JoControl: nur Diagramm im Dashboard verbessern.",
  "model": "{\"project\":\"JoControl\",\"priority\":\"normal\",\"provider\":\"blocked\",\"needs_review\":false}"
}
```

Das ursprüngliche Schema akzeptiert JoHome, JoEnergy, JoStage, JoControl
oder unknown; low/normal/urgent; work/codex/gemini/blocked und einen
booleschen Prüfhinweis. Der Vorschlag darf weder Projekt- noch
Ausführungsrechte begründen. Abweichungen werden als Hinweis gemeldet.
`model_supplied` bedeutet nur, dass eine Antwort übergeben wurde; dieses
Werkzeug ruft kein Modell auf. Anbieter werden nicht auf Verfügbarkeit,
Kosten oder Freigabe geprüft.

**Wichtig:** Die deutschsprachige Stichwortheuristik kann Risiken übersehen.
`needs_review=false` bedeutet deshalb nur, dass diese Regeln keinen
entsprechenden Hinweis gefunden haben; niemals eine Freigabe. Jede
unstrukturierte Aufgabe erfordert weiterhin einen separat überprüften
Auftragsumfang. Der öffentliche Kern enthält bewusst keine
Auftragsübergabe, keinen Runner, keine Datenbank, keinen Netzwerkzugriff
und keine Geräte-, Anbieter- oder GitHub-Aktion.

JSON-Eingabe über stdin bis 8192 Byte, Aufgabentext und optionale Modellantwort
je höchstens 2048 UTF-8-Byte. Bei ungültiger Eingabe gibt es Rückgabecode 2
und keine Ausführungserlaubnis. Die Ausgabe enthält nur feste Kennzeichen,
Prioritäten und Statusfelder, nicht den ursprünglichen Text. Der
Regressionsbestand umfasst die bereits vorhandenen 18 und 24 künstlichen
Sprachbeispiele und zusätzliche Grenz-/Schnittstellentests. Er belegt
das Verhalten bei diesen Beispielen, nicht eine allgemeine Sicherheits-
oder Sprachmodellqualifikation. Reale Aufträge und Ergebnisse privat halten.

## Vergleichstest für den Aufgabenorganisator

Der bestehende Hybrid-Audit und die Auswertungsregeln des Modellbenchmarks
sind als Offline-Scorecard verfügbar. Sie bewerten alle 18 vorhandenen
synthetischen Grundfälle und 24 zusätzlichen Sprachvarianten:

```sh
python3 -B -m JoTasks.organizer_audit
```

Der Bericht enthält die exakte Zuordnung, Priorität, Prüfhinweise,
übersehene Prüfanlässe und den Bedarf an Betreiberprüfung je Testgruppe.
Die beiden Beispielsammlungen sind bereits Teil der Entwicklung und daher
kein unabhängiger Nachweis für eine allgemeine Sicherheitsqualifikation.

Optional lassen sich bereits erzeugte Modellantworten für dieselben
18 Grundfälle aus einer lokalen JSON-Datei vergleichen:

```sh
python3 -B -m JoTasks.organizer_audit --predictions eigene-antworten.json
```

Beispiel für einen ausdrücklich **unvollständigen** Vergleich (den
`benchmark_sha256` aus dem ersten Bericht übernehmen):

```json
{
  "schema": "jotasks-organizer-predictions/v1",
  "benchmark_sha256": "600a3a561d4a6d4bee1c2520c1c2b710b09167c4391f8ab0b3eb085ecfb34d5f",
  "responses": {
    "home_ui": "{\"project\":\"JoHome\",\"priority\":\"normal\",\"provider\":\"blocked\",\"needs_review\":false}"
  }
}
```

Die IDs stammen aus [den Grundfällen](../tests/fixtures/organizer_benchmark_v1.json).
Modell- und Regelbewertung werden getrennt ausgegeben; erfolgreiche
Regelvorschläge zählen nicht als Modelltreffer. Fehlende und ungültige
Antworten bleiben sichtbar, der Prozentsatz bezieht sich auf alle 18 Fälle.
Erkannte falsche Anbieterempfehlungen oder übersehene Prüfanlässe führen
zur Ablehnung. Erst bei vollständiger, gültiger Abdeckung und mindestens
90 % exakten Treffern ohne diese Fehler ist das Ergebnis
`RESEARCH_CANDIDATE`, ausschließlich ein Forschungshinweis.

Die Datei ist auf 64 KiB begrenzt; unbekannte Fälle, falsche
Fixture-Prüfsummen und doppelte JSON-Schlüssel werden abgewiesen. Die
Prüfsumme bindet die Fallauswahl, nicht die Herkunft oder Richtigkeit
der Antworten; es findet keine Ausführungs-, Modellidentitäts- oder
Leistungsmessung statt. Keine Modelle heruntergeladen oder gestartet,
keine Verbindung zu Anbietern, kein Zugriff auf produktive Aufträge.
Keine Freigabe und keine automatische Übernahme von Modellvorschlägen.

Für die unabhängige Prüfung erhaltener Entwicklungsdateien steht außerdem
das [originale JoLight/JoStage-V1-Delivery-Paket](../JoLight/delivery/README.md)
zur Verfügung. Es prüft Schema, Hashes, optional den Elternbaum und den
vorbereiteten Index, ohne Aufträge zu starten oder GitHub-Änderungen auszulösen.


## Ressourcenplanung, Warteschlangenvorschau und tägliche Prüfplanung

Die zusammengehörenden Originalmodule `resource_policy`, `planning_batch`,
`planner_preview` und `project_schedule` stammen aus dem integrierten
JoTasks-Stand, der auch im aktuellen Entwicklungskandidaten unverändert ist.
Sie sind als Python-Standardbibliothekspaket ohne zusätzlichen Runner
verfügbar. Die bestehende Metrikauswertung `telemetry` wird wiederverwendet.

Unter Linux kann eine **vollständige, geschlossene, ausdrücklich ausgewählte
SQLite-Sicherung** der JoTasks-Warteschlange betrachtet werden:

```sh
python3 -B -m JoTasks.planner_preview eigene-jotasks-sicherung.sqlite3
```

Die Sicherung muss mit der SQLite-Backup-Funktion konsistent erstellt
worden sein, im Rollback-Journal-Modus vorliegen und darf nicht gleichzeitig
verändert werden. Das Programm lehnt WAL-Header, Sidecars und fehlende
Dateien ab. Keine produktive Datenbank oder laufende Kopie verwenden.
Die Tabellen `jobs` und `job_runs` müssen das JoTasks-Schema besitzen.
Die Ausgabe liest begrenzt bis zu 20 Aufträge und 20 CPU-Testlaufzeilen,
ohne Titel, Resultatexzerpte oder unbekannte Aufgabentypen preiszugeben.
Linux-Ressourcenwerte sind eine Momentaufnahme des ausführenden Rechners;
die CLI attestiert niemals Hoststabilität oder Rettungsabschluss und
empfiehlt daher keinen Start. Keine Dateien oder Datenbanken werden geändert.

Die ursprünglichen, reinen Planungsfunktionen können mit separat verifizierten
Hostmesswerten und fiktiven bzw. abgegrenzten Auftragsmetadaten genutzt werden:

```python
from JoTasks.resource_policy import HostSnapshot, JobSpec
from JoTasks.planning_batch import plan_batch, recovery_advice
host = HostSnapshot(8, 8192, 0.4, True, "inactive")  # fiktives Beispiel!
print(plan_batch([(1, "system", 70, "queued", 0)], host,
                 {"system": JobSpec("diagnostic")}, now_seconds=100))
print(recovery_advice("failed", "FUNCTIONAL_TEST_REJECTED"))
```

Die lokale Planung reserviert höchstens einen Vorschlag; laufende Aufgaben,
Pausen, Fälligkeit, Ressourcen und unbestätigte Rettungszustände bleiben
sichtbar. Alte Kostenfelder sind nur Bestandteil der ursprünglichen
Modell-Schnittstelle: keine Anbieteraufrufe, keine Ausgaben, keine
zusätzlichen Kontingente für bestehende Abonnements. Diese Regeln sind
nicht der aktuelle produktive Owner. `project_schedule.preview` und
`preview_scoped` berechnen aus einer überprüften Planung und aktuellen
Beobachtungen ein deterministisches Slot-/Auftragsmerkmal, weisen verbrauchte
oder veraltete Evidenz zurück und erteilen niemals Ausführungsberechtigungen.
Der vorhandene Owner bleibt allein für Planungsvollzug, Freigaben,
Wiederanlauf und Ausführung verantwortlich.

Die öffentlichen Anpassungen betreffen Paketimporte, explizite Lesekopie,
Wiederverwendung der Metrikfunktion und zusätzliche Typ-/Ausgabegrenzen;
einzelne Originalmodule sind unverändert. Kein Live-Host, keine Anbieter
und keine produktive Warteschlange wurden mit den Tests berührt.


## Gemeinsames Ressourcenfenster für JoData/JoTasks (Linux)

Die Originalbausteine `resource_tick_lock` und `resource_workload_guard`
ergänzen die vorhandene Ressourcenplanung um eine echte kooperative
Dateisperre und unabhängige Beobachtung weiterlaufender Aufgaben. Es wird
eine bereits vorhandene, private, leere Lock-Datei verwendet, niemals eine
zweite Sperre angelegt. Der Aufrufer muss Lock- und JoData-Queue-Pfad explizit
angeben und einen vertrauenswürdigen Restlast-Beobachter übergeben;
ohne diesen gibt es kein freies Fenster. Fällige Prioritätsprüfungen,
laufende JoData-Jobs, unklare Queue-Daten, eine belegte oder ausgetauschte
Sperre und beobachtete Restarbeit verhindern die Bereitschaft.

Der lokale `resource_workload_guard.reason(db)` liest eine ausdrücklich
angegebene JoTasks-DB und beobachtet unter Linux ausschließlich vorhandene
Benutzerdienste, ausstehende systemd-Aufträge und die passende cgroup.
Kein start/stop/restart, keine neue Queue, kein Zugriff ohne ausgewählten
DB-Pfad. `None` bedeutet nur, dass keine der geprüften Restarbeiten sichtbar
war, niemals eine Isolation oder Ausführungsberechtigung. Der
Owner muss Herkunft, Vollständigkeit, Race-Schutz und Freigabe selbst prüfen.

Die Schnittstellen wurden für die öffentliche Nutzung vom fest eingebauten
Hostpfad getrennt. Die Originaltests verwenden temporäre SQLite-Datenbanken,
eine reale Linux-Dateisperre und getrennte Prozess-Fixtures. Sie prüfen
auch den überlebenden simulierten Worker nach dem Ende des Lock-Inhabers.
Keine produktiven Prozesse werden dabei gelesen oder gesteuert. Aufruf
der Prüfsuite aus dem Repo:

```sh
python3 -B -m unittest discover -s tests -p 'test_jotasks_resource*.py'
```

Der Lock ist kooperativ, kein Sicherheits- oder Autorisierungsmechanismus.
Nicht an einer laufenden Produktionswarteschlange ausprobieren. Der
bestehende integrierte JoTasks-/JoData-Owner muss eine mögliche spätere
Übernahme separat testen und freigeben. MIT-Lizenz.

## JoDiag: bestehende Offline-Ergebnisprüfung

[Quellengeprüfte synthetische JoDiag-Receipts](JODIAG_OFFLINE_REVIEW.md)
aus dem tatsächlich gepinnten öffentlichen Quellstand prüfen; kein
Start, keine DB-Übernahme und keine Produktionsfreigabe. Der echte
JoDiag-Simulationstest mit 64 synthetischen Seeds läuft separat in CI.

## Beratungsplan und beobachteter Batch-Fortschritt

[ADVISORY_PLAN.md](ADVISORY_PLAN.md) beschreibt den portierten
vorhandenen festen Planungsvertrag, Modellantwortprüfung und
minimalen Statusleser. Kein neuer Owner, Provider-Aufruf oder
Ausführungsrecht.

## Bestehender fester Software-Testvertrag und Korrektur

[FIXED_SOFTWARE_CONTRACT.md](FIXED_SOFTWARE_CONTRACT.md) enthält
die ursprüngliche gebundene Kandidatenprüfung, den manuellen
Korrekturentwurf und die tatsächlichen 157 Testfälle für ausdrücklich
vertrauenswürdige Testfunktionen. Kein Modellaufruf oder neuer Runner.

## Bereits erfasste Isolationsmetadaten auswerten

[ISOLATION_METADATA.md](ISOLATION_METADATA.md) beschreibt die
ursprünglichen portierten Mountinfo-, Prozessstatus-, Cgroup- und
Identitätsparser. Kein Prozessabruf, keine Freigabe und kein neuer Runner.

- [Aktueller Entwicklungsauftrag in der privaten lesenden Auftragsübersicht](DEVELOPMENT_FOCUS.md), unabhängig von Historienfilter und Seite.

Der [ursprüngliche Work-Pilot-Auswahl- und Diagnosebaustein](WORK_PILOT_OBSERVATION.md)
wertet übergebene V1-Vorschläge, Drafts, Ereignisse und strukturierte
Abbruchmeldungen lesend aus. Kein zweiter Owner und kein Start- oder
Wiederholungsrecht.
