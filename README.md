# Jo-System

Jo-System verbindet Projekte für selbstgebaute Beleuchtung, Veranstaltungstechnik, Energie und lokale Automatisierung. Hier liegen die öffentlichen Teile der Projekte: CAD-Passproben, Offline-Code und Projektübersichten.

## Open Source und Lizenzen

Neue eigene Softwarebeiträge nutzen EUPL-1.2, eigene Hardware-Konstruktionsquellen CERN-OHL-S-2.0 und eigenständige neue Dokumentation CC-BY-SA-4.0. Bestehende und fremde Lizenzrechte bleiben erhalten. Die konkrete Zuordnung und der Übergang sind in [LICENSE.md](LICENSE.md) beschrieben. Mitarbeit und kommerzielle Nutzung im Rahmen der jeweiligen Lizenz sind willkommen.

## Schnellstart für Tester

Du brauchst **Python 3.10 oder neuer**, für die drei folgenden Demos keine Zusatzpakete, Geräte oder Zugangsdaten. Klone dieses Repo oder lade es über **Code → Download ZIP** herunter. Führe die Befehle im entpackten Repository-Hauptordner aus. Unter Windows kannst du `python3` durch `py -3` ersetzen, wenn der Python-Launcher installiert ist.

| Demo | Startbefehl | Erwartete Ausgabe |
| --- | --- | --- |
| [JoLight](JoLight/README.md) | `python3 -m JoLight.demo` | 20 JSON-Einträge mit Musikabschnitten und Lichtvorgaben. |
| [JoHome](JoHome/README.md) | `python3 -m JoHome.temperature_demo` | Fünf Temperaturzeitpunkte; um 10:00 Uhr steht `[Messlücke]` statt 0 °C. |
| [JoMeasure](JoMeasure/README.md) | `python3 -m JoMeasure.summary` | Eine CSV-Auswertung; der Beispielkanal `demo_b` hat drei Werte und den Mittelwert 19 °C. |

[**Feedback zu den Offline-Demos geben**](https://github.com/jokusen/Jo-System/issues/6). Auch eine kurze Meldung, dass es funktioniert, hilft. Bitte keine privaten Daten posten.

### Weiteres Offline-Beispiel: JoData

`python3 -m JoData.demo` zeigt an erfundenen Daten, welche Einträge beim Vergleich zweier Prüfsummenlisten übereinstimmen, abweichen, fehlen oder zusätzlich vorkommen. [JoData-Dokumentation](JoData/README.md).

### Eigene Sicherung und PV-Daten prüfen

[JoData-Ordnervergleich](JoData/README.md#eigene-ordner-vergleichen): Quelle und Kopie nach Dateiinhalt vergleichen, ohne sie zu verändern. Zum Mitentwickeln: [öffentlicher JoData-Kern](https://github.com/jokusen/JoData).

[JoEnergy-PV-Protokollauswertung](JoEnergy/README.md#eigenes-pv-protokoll-auswerten): echte Nullwerte und fehlende Messwerte auseinanderhalten.

## Öffentliche Module

| Modul | Aufgabe | Öffentlich verfügbar |
| --- | --- | --- |
| [JoLamp](JoLamp/README.md) | Drahtlos steuerbare Einmachglas-Tischlampe | LED-Zylinder V1.18 und mechanische Passproben V1.6/V1.7 |
| [JoCam](JoCam/README.md) | Kamera-Halter und Stereo-Kalibrierung | Originale CAD-Quellen V0.1–V0.9, A4-Kalibriertafel und Offline-Prüfer |
| [JoLight / JoStage](JoLight/README.md) | Lichtlogik und Showsteuerung | [Kernlogik und Offline-Beispiel](JoLight/README.md#jolight-kern-musikmerkmale-in-lichtvorgaben-%C3%BCbersetzen), [virtuelle Strahl-/Hindernisprüfung](JoLight/README.md#raumgeometrie-lichtstrahl-und-hindernisse), [Szenenrezepte](JoLight/README.md#szenenrezepte-farben-und-bewegung-pro-musikabschnitt), [3D-Raumansicht](JoLight/README.md#virtuelle-3d-raumansicht) und [semantische Raumplanung](JoLight/README.md#semantische-raumplanung), [WAV-Audioanalyse](JoLight/README.md#audiomerkmale-aus-einer-eigenen-wav-datei), [Feedback und Referenzrezepte](JoLight/README.md#feedback-und-jolight-referenzrezepte), [VisionLab-Beobachtungsauswertung](JoLight/README.md#visionlab-mehrere-kamerabeobachtungen-auswerten), [Fixture Knowledge](JoLight/README.md#fixture-knowledge-gerätewissen-nachvollziehbar-speichern), [Raumscanimport](JoLight/README.md#eigene-raumscans-importieren), [HTML-Raumvorschau](JoLight/README.md#lokale-3d-html-vorschau), [Kamera-Warnungsanalyse](JoLight/README.md#lokale-kamera-warnungen-auswerten), [virtuelle Geräteprofil-Kanalberechnung](JoLight/README.md#geräteprofile-und-virtuelle-kanalwerte), [komplette Offline-Show-Simulation](JoLight/README.md#komplette-virtuelle-frameberechnung-und-show-simulation), [räumlicher HTML-Simulationsbericht](JoLight/README.md#räumlichen-simulationsbericht-als-draufsicht-öffnen), [zusammenhängende Offline-Lernkette](JoLight/README.md#zusammenhängendes-offline-lernmodul-für-fixture-research), [Beobachtungs- und Lernablauf](JoLight/README.md#zusammenhängende-kamera-beobachtung-und-lernablauf), [lokale Hue-Umgebungsbeleuchtung](JoLight/README.md#zusammenhängende-lokale-hue-umgebungsbeleuchtung), [mobiler Live-Testmonitor](JoLight/README.md#zusammenhängender-mobiler-testmonitor), [vollständige Fixture-Forschung und Lernaufbau](JoLight/FIXTURE_RESEARCH.md), [Licht-Engine und Ausgabeeigentum](JoLight/LIGHTING_ENGINE.md), [lokale Laborberichte und Wiederholungsvergleich](JoLight/LAB_REPORTING.md), [automatischer synthetischer Labor-Testlauf](JoLight/LAB_TEST_RUNTIME.md), [Bildanalyse und visueller Lernkern](JoLight/VISION_ANALYSIS.md), [lokale Geräteerkennung und Art-Net](JoLight/DEVICE_DISCOVERY.md), [lokale Analysepakete aus Testberichten](JoLight/REPORT_ANALYSIS.md), [ausdrückliche lokale Hardwarevorprüfung](JoLight/LOCAL_PREFLIGHT.md) |
| [JoTune](JoTune/README.md) | Akustische Messauswertung und Einstellvorschläge | Eigenständiger V0.1-Desktop-Prototyp mit REW-Lesepfad, FRD, PEQ und JSON-Export |
| [JoPrint](JoPrint/README.md) | Druckvorbereitung und Prüfteile | Statischer Offline-Check |
| [JoEnergy](JoEnergy/README.md) | Energieübersicht | Lokale PV-Protokollauswertung, Messdatencheck und [Zustandsdiagnose](JoEnergy/README.md#datenfrische-und-störungsverlauf-prüfen) sowie [Netzbezugs- und Lastprofilanalyse](JoEnergy/README.md#netzbezug-einspeisung-und-5-minuten-lastprofil-auswerten), [Heizungsregister und COP-Näherung](JoEnergy/README.md#heizungsregister-und-cop-näherung-aus-einer-kopie-auswerten), [PV-AC-Tagesbericht](JoEnergy/README.md#pv-ac-tagesbericht-aus-vorhandenen-messdateien) |
| [JoHealth](JoHealth/README.md) | Beobachtung der Systemgesundheit | Vergleich gespeicherter Zustände, Warnhinweise und Disk-/Netzwerkraten |
| [JoPower](JoPower/README.md) | Strommessquellen und Telemetrie | Herkunftsprüfung, Leistungsstatistik, getrennte Import-/Exportzähler aus gespeicherten Messreihen |
| [JoHome](JoHome/README.md) | Lokale Bedienoberfläche | Offline-Temperaturbeispiel mit Messlücke und [Health-Verlaufsauswertung](JoHome/README.md#eigene-temperaturhistorie-aus-einer-health-kopie-lesen) mit [interaktiven Temperaturkurven](JoHome/README.md#temperaturkurven-im-browser-öffnen) [14-Tage-Messabdeckung](JoHome/README.md#14-tage-abdeckung-der-heizungsmessungen-prüfen) und [passiver Shelly-BLE-Sensorübersicht](JoHome/README.md#gespeicherte-shelly-ble-gateway-beobachtungen-auswerten) und [Cloud-Statusprüfung](JoHome/README.md#gespeicherte-shelly-cloud-klimadaten-auf-frische-prüfen) |
| [JoTasks](JoTasks/README.md) | Aufgabenverwaltung | [Numerische Testauswertung](JoTasks/README.md#numerische-ergebnisse-aus-testprotokollen-lesen), [Ressourcenkoordination](JoTasks/README.md#ressourcenkoordination-mit-jodata) und [passive SMART-Auswertung](JoTasks/README.md#passive-auswertung-eines-smart-protokollsatzes) |
| [JoMCP](JoMCP/README.md) | Lesende gemeinsame Statusschnittstelle | [Lokaler lesender MCP-Server](JoMCP/README.md#lokaler-lesender-mcp-server-über-stdio), [einmalige Statusaufnahme](JoMCP/README.md#einmaliger-lokaler-status-aus-den-laufenden-datenbanken), Export aus Sicherungskopien und atomare Statusdatei-Aktualisierung |
| [JoControl](JoControl/README.md) | Anbindung und Auswertung lokaler Dienste | Vergleich von Testläufen; [Ressourcenbeobachtung](JoControl/README.md#passive-ressourcenbeobachtung); [Vorschlagsprüfung](JoControl/README.md#softwareänderungs-vorschläge-vorprüfen) |
| [JoData](JoData/README.md) | Bestandsaufnahme und Datenorganisation | Lokaler Ordnervergleich und Offline-Demo |
| [JoMeasure](JoMeasure/README.md) | Messbox und Auswertung | CSV-Auswertung mit synthetischen Beispieldaten |
| [JoZoe-RDKS](JoZoe-RDKS/README.md) | Darstellung von Reifendruck-Messwerten | [RX11-Offline-Binärdecoder](JoZoe-RDKS/README.md#rx11-binärarchiv-prüfen-und-exportieren) und [einmaliger Hostexport](JoZoe-RDKS/README.md#experimentellen-rx11-empfänger-einmalig-auslesen) |

Diese Ausschnitte sind keine produktiven Installationen. Die neuen Offline-Beispiele verwenden ausschließlich künstliche Daten. Tests: `python3 -m unittest discover -s tests -v`.

Die [JoLamp-Passproben](JoLamp/README.md) sind historische Prüfteile und kein empfohlener Einstieg. V1.7 hat einen bekannten Druckfehler.

### JoLight: visual calibration candidate history

The V3 fixture learning result writer from JoLight's VisionStore is available
as a separate, local candidate archive. Store a copied result JSON (one run
without an assigned `run_id`) in an existing private directory:

```sh
python3 -B -m JoLight.visual_candidate_store private-candidates copied-result.json
python3 -B -m JoLight.visual_learning_summary private-candidates/fixture_vision_candidates.json --profile demo
```

Reported acceptance is not independently verified. Accepted and failed runs
remain visible; the existing V3 summary calculates candidate metrics without
applying or promoting them. Unique run IDs, strict acceptance/ROI validation,
a cooperative exclusive writer lock and atomic replacement protect the history.
The archive is bounded to 300 runs and 16 MiB; use a new directory when full,
rather than silently discarding old runs. If a process is killed, inspect any
remaining lock locally before removing it. Use a trusted private directory
and keep real calibration results private. No capture, device control, model
activation, or change to the active fixture profile is performed.

The corresponding V1 recognition and beam-target observations can now be
stored privately alongside the V3 candidates:

```sh
python3 -B -m JoLight.locator_candidate_store locator private-candidates locator-run.json --fixture demo
python3 -B -m JoLight.locator_history locator private-candidates/locator_candidates.json --fixture demo --camera-index 0
python3 -B -m JoLight.locator_candidate_store beam private-candidates beam-run.json --fixture demo
python3 -B -m JoLight.locator_history beam private-candidates/beam_target_candidates.json --fixture demo
```

Supply copied observations with capture timestamps and literal acceptance flags.
Histories preserve the original 240 locator / 160 beam observations per fixture,
but stop at the limit instead of discarding earlier records. Duplicate timestamps
for the same fixture/camera (or fixture for beam records) are rejected. Locator
summaries remain camera-specific; legacy coordinates do not become full-frame
positions. Beam results remain historical recorded poses, not movement commands
or clearance evidence. The active rig map and recognition/beam models are never
written, and the same private atomic-write and lock convention applies.

### JoLight: private native camera diagnostics

The original runtime stderr diagnostic pump is available for an explicitly
launched local process, with a new private log and a 2 MiB maximum. For example,
the following uses a synthetic warning, not a real camera:

```sh
python3 -B -m JoLight.runtime_capture private-stderr.log -- python3 -c "import sys; sys.stderr.write('Corrupt JPEG data: 2 extraneous bytes\\n')"
python3 -B -m JoLight.runtime_diagnostics private-stderr.log
```

Use a new log path in a trusted private directory. Stderr is forwarded to the
console even after the log limit, and the child exit status is retained.
Unlike a process-global stderr redirect, this wrapper leaves the parent's
descriptor intact when log creation fails. Forwarding or write errors are
reported separately from reaching the deliberate size cap. Launch only a
trusted, explicitly selected command that closes its stderr on exit; this
is not a timeout, sandbox, device discovery or live camera operation.
Raw diagnostics can contain sensitive data and must remain private.
