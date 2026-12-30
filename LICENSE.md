# Lizenzen des Jo-Systems

## Lizenzstrategie ab 29. Dezember 2026

Jo-System soll frei nutzbar, veränderbar und weitergebbar bleiben. Die
Gemeinschaft soll auch von weitergegebenen Weiterentwicklungen profitieren.
Kommerzielle Nutzung ist ausdrücklich zulässig; dies ist keine
Non-Commercial-Lizenz, keine Umsatzbeteiligung und kein Zwang zur Spende.

Für **neue eigene Beiträge** und **ausdrücklich neu lizenzierte eigene
Fassungen** gelten, soweit die erforderlichen Schutzrechte bestehen und
die Rechteinhaberschaft bzw. Lizenzkompatibilität bestätigt wurde:

| Material | Standard | Vollständiger Lizenztext |
| --- | --- | --- |
| Software, Firmware, Skripte und eigene Softwaretests | EUPL-1.2 | [European Union Public Licence v1.2](LICENSES/EUPL-1.2.txt) |
| Konstruktionsquellen, Schaltpläne, Layouts und daraus abgeleitete Hardware-Unterlagen | CERN-OHL-S-2.0 | [CERN Open Hardware Licence v2, strongly reciprocal](LICENSES/CERN-OHL-S-2.0.txt) |
| Eigenständige Dokumentation, Anleitungen und eigene Illustrationen | CC-BY-SA-4.0 | [Creative Commons Attribution-ShareAlike 4.0 International](LICENSES/CC-BY-SA-4.0.txt) |

Software- und Hardwarequellen werden mit bearbeitbaren Quelldateien,
Copyright-/Lizenzhinweisen und den für die jeweilige Veröffentlichung
erforderlichen Informationen bereitgestellt. Die vollständigen Lizenztexte
sind maßgeblich; diese Übersicht fügt ihnen keine Bedingungen hinzu.
Offizielle Quellen: [EUPL](https://interoperable-europe.ec.europa.eu/collection/eupl/eupl),
[CERN OHL](https://ohwr.org/cernohl/),
[CC BY-SA](https://creativecommons.org/licenses/by-sa/4.0/).

### Übergang und bestehende Rechte

- Der Stand vor dem Lizenzwechsel ist durch Commit
  [af4e93b24e1a](https://github.com/jokusen/Jo-System/commit/af4e93b24e1acd2bcc0312298d35dda991dfa372)
  dokumentiert. Bereits wirksam gewährte Lizenzrechte bleiben bestehen,
  einschließlich MIT, CC BY und CC0. Frühere Versionen werden nicht
  nachträglich eingeschränkt. Die folgende Bestandsliste bleibt erhalten.
- Der konkrete SPDX-Hinweis in der Datei oder ein eindeutiger
  datei-/verzeichnisbezogener Lizenzvermerk hat Vorrang vor den
  allgemeinen Standardregeln. Für unveränderte Bestandsdateien gilt ihre
  bisherige Zuordnung, bis eine geprüfte Umstellung ausdrücklich erfasst ist.
- Bei einer neuen Fassung werden eigene Beiträge unter dem passenden neuen
  Standard freigegeben. Eine Umstellung des gesamten Werkes erfolgt nur
  bei geklärter Rechtekette und Lizenzkompatibilität; alte Berechtigungen
  und erforderliche Copyright- und Lizenzhinweise bleiben unberührt.
  Bloße Kopien früherer frei lizenzierter Dateien erhalten durch die
  Umstellung keine zusätzlichen Sperren.
- Fremde Bestandteile, beispielsweise GPL/LGPL-Firmwareanteile,
  CC-BY-SA-Konstruktionen, Bibliotheken, Code und Vorlagen, behalten ihre
  Herkunft, ursprünglichen Hinweise und die jeweils geltenden
  Lizenzbedingungen. Für kombinierte Werke wird die Kompatibilität konkret
  geprüft. Ungeklärte Bestandteile werden nicht unter einer neuen Lizenz
  veröffentlicht. Einfache Schnittstellen zu unabhängigen Projekten werden
  nicht pauschal umgelizenziert.
- Die Projektbezeichnung ist kein Freibrief, sich als offizielles
  Jo-System auszugeben. Die Lizenztexte bestimmen die eingeräumten Rechte;
  eine gegebenenfalls bestehende Namens- oder Markenberechtigung ist davon
  getrennt. Es wird keine registrierte Marke behauptet.

### Beiträge und Finanzierung

Beiträge sind willkommen. Beitragende nennen Herkunft und Lizenz ihrer
Änderungen und bestätigen, dass sie diese unter der jeweils geltenden
Projektlizenz bereitstellen dürfen. Alte oder fremde Hinweise werden nicht
entfernt. Freiwillige Unterstützung, bezahlte Einrichtung, Wartung oder
fertige Hardware bleiben möglich; eine Spende ist keine Nutzungsbedingung.

## Historische Lizenzzuordnung (Bestand vor der Umstellung)

- JoLamp CAD und zugehoerige STL in `JoLamp/cad/v1.6/`: [CC0 1.0](LICENSES/CC0-1.0.txt).
- JoLamp CAD und zugehoerige STL in `JoLamp/cad/v1.7/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.
- JoLamp CAD, zugehörige STL und Geometriegenerator in `JoLamp/cad/v1.18/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.
- Die neu erstellten README-Texte: [CC BY 4.0](LICENSES/CC-BY-4.0.txt), Namensnennung: Jo-System / jokusen.
- Python-Dateien unter `JoLight/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.
- Python-Dateien unter `JoPrint/`, `JoEnergy/`, `JoPower/`, `JoHealth/`, `JoHome/`, `JoControl/`, `JoTasks/`, `JoData/`, `JoMeasure/`, `JoZoe-RDKS/`, `JoMCP/` und `tests/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.

- Künstliche Beispieldaten in `JoMeasure/synthetic_measurements.csv`: [CC0 1.0](LICENSES/CC0-1.0.txt).

- Allgemeine Referenzrezepte und Presets unter `JoLight/examples/recipe_reference/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.

- Generische Geräteprofil-Beispieldatei unter `JoLight/examples/fixture_reference/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.

- Eigene JavaScript-Dateien unter `JoMCP/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen. Abhängigkeiten behalten ihre jeweiligen Lizenzen.

- Quellformat-Schema `JoLight/delivery/delivery-bundle.schema.json`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.

- Eigene historische CalCam Arduino-Sketches und WLAN-Beispielkonfigurationen unter `JoLight/firmware/legacy-arduino/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen. Arduino- und ESP32-Abhängigkeiten werden nicht mitgeliefert und behalten ihre jeweiligen Lizenzen.

- Historisches rein lesendes Entwicklungsdiagnose-Schema `JoLight/delivery/state-machine.json`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.

- Originaler synthetischer Testmusikgenerator und Manifest unter `training_music/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen. Die drei vom Generator erzeugten eigenen Testkompositionen sind gemäß ursprünglichem Manifest [CC0 1.0](LICENSES/CC0-1.0.txt); keine fremden Aufnahmen enthalten.

- Originale historische JoLamp-CAD-Quellen V0.3d, V0.4, V1.2, V1.4a, V1.5 und V1.19 sowie die V0.4-Referenz-STL unter `JoLamp/cad/history/`: [CC0 1.0](LICENSES/CC0-1.0.txt). Separate Schraubdom-CAD-Quelle in `fit-coupons/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen.

- Eigene historische JoMeasure-KiCad-Entwurfsquellen, Symbolbibliotheken, Pin-Netz-Daten und Prüfmodelle unter `JoMeasure/hardware/archive-2026-12-04/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen. Eigene Begleitdokumentation: [CC BY 4.0](LICENSES/CC-BY-4.0.txt), Namensnennung Jo-System / jokusen. Fremde Datenblätter werden nicht mitgeliefert.

- Originale frühe JoLamp CAD-Quellen V0.1 und V0.3 sowie V0.3c unter `JoLamp/cad/early-history/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen; V0.3b und V1.1: [CC0 1.0](LICENSES/CC0-1.0.txt) gemäß Originalquellen. Eigene V0.5/E0-KiCad-Entwurfsquellen, Footprints, Stücklisten, Netzlisten und archivierter Generator-Quelltext unter `JoLamp/hardware/v0.5-e0-archive/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen. Eigene Begleitdokumente: [CC BY 4.0](LICENSES/CC-BY-4.0.txt). Keine fremden STEP-Modelle oder Herstellerunterlagen enthalten.

- Eigene historische PCB01 V1.3 Platzierungsdaten, SVG, Bauteillisten und Generator-Quellen unter `JoMeasure/hardware/pcb01-v1.3-placement-archive/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen; eigene Begleitdokumente [CC BY 4.0](LICENSES/CC-BY-4.0.txt). KiCad-Standard-Footprints werden nicht mitgeliefert und behalten ihre jeweiligen Lizenzen.

- Eigene JoEnergy HiFlow-Normalisierung und ursprüngliche synthetische EOS-Wintertests bzw. Teststarter unter `JoEnergy/eos_wintertest/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen; eigene Begleitdokumente [CC BY 4.0](LICENSES/CC-BY-4.0.txt). Akkudoktor-EOS und externe Abhängigkeiten werden nicht mitgeliefert und behalten ihre jeweiligen Lizenzen.

- Eigene frühe JoLamp-Firmware-Quellen V0.1/V0.1a/V0.1b und WLED-Offline-Beispiele unter `JoLamp/firmware/early-archive/`: [MIT](LICENSES/MIT.txt), Copyright (c) 2026 jokusen. Eigene Begleitdokumente [CC BY 4.0](LICENSES/CC-BY-4.0.txt). Arduino-, ESP32-, Adafruit- und WLED-Abhängigkeiten werden nicht mitgeliefert und behalten ihre jeweiligen Lizenzen.

- JoCam original CAD sources under `JoCam/cad/`: V0.1 and V0.3 own geometry CC0 1.0; V0.2/V0.4–V0.6 own original geometry CC0 1.0, Seeed-derived shell CC BY-SA as specified in the original source; V0.7–V0.9 mixed SCAD files [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Seeed original shell is an external dependency, not included. Original offline checker adapted under MIT; own target page and accompanying documentation CC BY 4.0, Jo-System / jokusen.

- Eigene historische CalBox-Pläne und ArUco-Druckvorlage in `JoCam/calbox/`: [CC BY 4.0](LICENSES/CC-BY-4.0.txt), Namensnennung Jo-System / jokusen; originale historische Halter-STL: [CC0 1.0](LICENSES/CC0-1.0.txt), keine Druckfreigabe.

- Originale JoLamp-Modular-Entwürfe V1.0, V1.3, V1.4, V1.4b und Passprobe unter `JoLamp/cad/modular-history/`: [CC0 1.0](LICENSES/CC0-1.0.txt); eigene Begleitunterlagen [CC BY 4.0](LICENSES/CC-BY-4.0.txt), Namensnennung Jo-System / jokusen.

- JoZoe-RDKS RX13 firmware source and native C++ test fixtures under
  `JoZoe-RDKS/firmware/rx13/`: [GPL-3.0-or-later](LICENSES/GPL-3.0.txt),
  copyright (c) 2026 jokusen for the original Jo-System contributions.
  The original rtl_433_ESP observer patch retains the upstream file
  notices, [LGPL-3.0-or-later](LICENSES/LGPL-3.0.txt), and the upstream
  repository's GPL-3.0 license context. See
  [third-party notices](JoZoe-RDKS/firmware/rx13/THIRD_PARTY.md).
  The standalone Python host and build-test utilities retain MIT.
  External dependency sources and binary firmware are not redistributed.

## Neue Beiträge nach der Umstellung

- New own JoTasks passive host diagnostics, resource reader, kernel window
  observer, routine-policy model, corresponding tests and the example
  service unit: [EUPL-1.2](LICENSES/EUPL-1.2.txt). The individual new source
  and test files carry SPDX identifiers. New
  [host diagnostics documentation](JoTasks/HOST_DIAGNOSTICS.md):
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt). Existing unchanged dependencies
  retain their historical license assignments.

- New own JoEnergy PV capture core (`pv_slot.py`, `pv_tick.py`,
  `pv_runner.py`, `pv_transport.py`) and corresponding new tests:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New
  [PV capture documentation](JoEnergy/PV_CAPTURE.md):
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt). Existing reporting modules
  retain historical license assignments.

- New own JoEnergy private PV journal and service handoff (`JoEnergy/pv_journal.py`,
  `tests/test_pv_journal.py`): [EUPL-1.2](LICENSES/EUPL-1.2.txt). Additions to
  [PV capture documentation](JoEnergy/PV_CAPTURE.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).

- New own JoLight synthetic optical-response/stress benchmark and tests
  (`JoLight/optical_regions.py`, `JoLight/optical/`, `tests/test_synthetic_optical_sources.py`,
   `tests/test_optical_stress_benchmark.py`, `tests/test_optical_provenance.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New standalone
  [optical benchmark guide](JoLight/OPTICAL_BENCHMARK.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt). Existing locator and dependencies
  retain their previous licenses; generated datasets are not included.

- New own JoLight camera-challenge benchmark, optional optical-region updates
  and CPU benchmark (`JoLight/optical/optical_camera_challenges.py`,
  `JoLight/optical_regions.py`, `JoLight/vision_cpu_benchmark.py`,
  `tests/test_optical_camera_challenges.py`, `tests/test_vision_cpu_benchmark.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). Additions to
  [optical benchmark guide](JoLight/OPTICAL_BENCHMARK.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).

- New own revision of the original passive USB identity module
  (`JoLight/lab_passive_dmx_usb.py`) and new tests
  (`tests/test_usb_sysfs_identity.py`): [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  Its previously published MIT revision remains available under MIT;
  earlier license grants and third-party rights are unchanged. New standalone
  [USB identity guide](JoLight/LAB_USB_IDENTITY.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).

- New own JoHome aggregate JoData report reader, offline status-card renderer
  and tests (`JoHome/jodata_status.py`, `tests/test_johome_jodata_status.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New standalone
  [JoData status guide](JoHome/JODATA_STATUS.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).

- New own JoPrint T005 static candidate checker and synthetic tests
  (`JoPrint/check_t005_gcode.py`, `tests/test_joprint_t005_gate.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New standalone
  [T005 static gate guide](JoPrint/T005_STATIC_GATE.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt). Existing offline checker
  and earlier license assignments are unchanged.

- New own public JoPrint read-only OctoPrint client, offline multipart
  contract and synthetic tests (`JoPrint/joprint_octoprint.py`,
  `JoPrint/joprint_upload.py`, `tests/test_joprint_octoprint.py`,
  `tests/test_joprint_upload.py`): [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  New standalone [OctoPrint guide](JoPrint/OCTOPRINT_READONLY.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).

- New own JoPrint restricted SSH single-file sender/receiver and tests
  (`JoPrint/joprint_ssh_upload.py`, `JoPrint/joprint_ssh_receiver.py`,
  `tests/test_joprint_ssh_upload.py`): [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  New standalone [SSH file handoff guide](JoPrint/SSH_FILE_HANDOFF.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).

- Own original JoHome portable read-only web application (`JoHome/web/server.py`,
  static HTML/CSS/JavaScript, manifest, source manifest and the three corresponding
  test files): [EUPL-1.2](LICENSES/EUPL-1.2.txt). The own PNG icons and new
  [web instructions](JoHome/web/README.md) are
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt), attribution Jo-System / jokusen.
  Existing JoHome readers, previous versions, and their license rights remain
  unchanged. The new introductory README sentence is CC-BY-SA-4.0.

- Own local BLE climate snapshot/cache integration (JoHome/web/climate.py,
  updated web route/UI, and tests/test_johome_web_climate.py):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New documentation portion
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt). The unchanged public relay and
  BTHome reader keep their previous licenses; no private device configuration.

- Own recovered JoLamp V1.20 upper support: original editable SCAD, STL,
  geometry generator and associated geometry/audit documents in
  JoLamp/cad/v1.20: [CERN-OHL-S-2.0](LICENSES/CERN-OHL-S-2.0.txt).
  Standalone [instructions](JoLamp/cad/v1.20/README.md) and new link text:
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt), attribution Jo-System / jokusen.
  New independent test code tests/test_jolamp_v120.py: EUPL-1.2.
  Original source and mesh bytes remain unchanged; the historical V0.3d
  CC0 reference and earlier MIT/other license grants are not relabeled.

- Own recovered JoLamp V1.10/V1.11 fit coupons, V1.12 bottom ring, V1.21
  original drawer draft and separate A/B/C/D gauge sources (JoLamp/cad/v1.10,
  v1.11, v1.12, v1.21 and associated geometry documents):
  [CERN-OHL-S-2.0](LICENSES/CERN-OHL-S-2.0.txt). Standalone
  [mechanical fit guide](JoLamp/cad/MECHANICAL_FIT.md) and new link text
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt), attribution Jo-System / jokusen.
  New tests/test_jolamp_mechanical_fit.py EUPL-1.2. Unchanged historical
  sources and previously granted rights retained.

- Own recovered JoLamp V1.13–V1.17 cylinder design sequence, SCAD/STL,
  editable generators and associated geometry documents (JoLamp/cad/v1.13
  through v1.17) [CERN-OHL-S-2.0](LICENSES/CERN-OHL-S-2.0.txt). Standalone
  [history guide](JoLamp/cad/CYLINDER_HISTORY.md) and new link text
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt), attribution Jo-System / jokusen.
  New tests/test_jolamp_cylinder_history.py EUPL-1.2. The previously
  released V1.18 and earlier grants remain unchanged.

- Own portable JoHealth writer modules (`JoHealth/device_freshness.py`,
  `JoHealth/room_history_writer.py`, their two new test files):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  [Writer guide](JoHealth/HEALTH_WRITER.md) and its new README link:
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).
  Historical license grants remain unchanged.

- Own portable JoHealth local telemetry acquisition (`JoHealth/extra_telemetry.py`,
  `JoHealth/host_telemetry.py`, optional requirements and
  `tests/test_johealth_host_telemetry.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  [Local telemetry guide](JoHealth/HOST_TELEMETRY.md) and its new README link:
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).
  Existing license grants and third-party dependency rights remain unchanged.

- Own portable JoTasks advisory plan and observed batch progress
  (`JoTasks/advisory_plan.py`, `tests/test_jotasks_advisory_plan.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  [Advisory plan guide](JoTasks/ADVISORY_PLAN.md) and its new README link:
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).
  Existing license grants remain unchanged.

- Own portable JoTasks fixed candidate and correction contract, original
  authored-fixture oracle (`JoTasks/ai_software_contract.py`,
  `JoTasks/interval_fixture_oracle.py`, their two new test files):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  [Fixed software contract guide](JoTasks/FIXED_SOFTWARE_CONTRACT.md)
  and its new README link: [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).
  Historical license grants remain unchanged.

- Own portable JoTasks isolation metadata parser
  (`JoTasks/isolation_metadata.py`, `tests/test_jotasks_isolation_metadata.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  [Metadata guide](JoTasks/ISOLATION_METADATA.md) and its new README link:
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).
  Existing license grants remain unchanged.

- Own new current-development-focus additions in `JoTasks/jocontrol_tasks.py`
  and `JoTasks/jocontrol_view.py`, and new
  `tests/test_jocontrol_development_focus.py`:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). The
  [development focus guide](JoTasks/DEVELOPMENT_FOCUS.md) and its new README
  link: [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt).
  Existing code and historical license grants remain unchanged.

- Own original JoLight replay-evaluation adaptations
  (`JoLight/music_research/replay_diagnostics.py` and
  `tests/test_jolight_replay_diagnostics.py`):
  [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  [Replay diagnostics guide](JoLight/music_research/REPLAY_DIAGNOSTICS.md)
  and its new README link: [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt),
  attribution Jo-System / jokusen. Earlier licenses remain unchanged;
  no third-party data or model weights are included.

- Own JoData original music catalogue adaptations under
  `JoData/music_catalog/` (Python files) and new
  `tests/test_jodata_catalog_*.py`:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). The
  [music catalogue guide](JoData/music_catalog/README.md),
  original source checksum mapping and new README link:
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt), attribution Jo-System / jokusen.
  Earlier licenses preserved. No music, private catalogues or API data included.

- Own adapted JoEnergy historical house-meter calibration/calendar reports in
  `JoEnergy/grid_calendar.py` and corresponding new synthetic tests:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New standalone
  [instructions](JoEnergy/GRID_CALENDAR.md):
  [CC BY-SA 4.0](LICENSES/CC-BY-SA-4.0.txt). Existing MIT integration core
  and historical licensing notices are unchanged.

- Own new historical Display archive exporter, original PV period handling
  adaptation and synthetic tests: EUPL-1.2. Previously granted MIT licenses
  for the existing integration/PV analysis code remain effective; no prior
  notices or rights removed. New standalone exporter instructions are
  CC-BY-SA-4.0.

- Own historical JoMeasure V5.6 protection-review hardware source and
  associated technical proof under
  `JoMeasure/hardware/v5.6-protection-review/`: CERN-OHL-S-2.0.
  Own archived generators/checkers, new verifier and software tests:
  EUPL-1.2. New standalone instructions: CC-BY-SA-4.0. Historical
  V5.5 and earlier source rights remain unchanged. No external
  datasheet, private procurement source, or manufacturing release.

- Own original JoLight controlled rhythm-history experiment adapted into
  `JoLight/music_research/history_comparison.py` and the existing file-fed
  session/worker, including synthetic tests, EUPL-1.2. New standalone
  comparison instructions CC-BY-SA-4.0. No external model weights,
  protected recordings, private annotations or playback data included.

- Own original JoLight timed structure candidate and diagnostic comparison
  adapted in `JoLight/timed_structure.py`, `JoLight/timed_structure_benchmark.py`
  and synthetic tests: EUPL-1.2. New standalone instructions CC-BY-SA-4.0.
  Existing live tracker and previously granted rights unchanged.

- Own adapted original JoLamp V0.1 grouped frame preview and JoLight
  offline dramaturgy comparison, and synthetic tests: EUPL-1.2.
  New standalone instructions CC-BY-SA-4.0. Existing EUPL-1.2-or-later
  MusicFire and all other prior notices/rights remain effective.

- Own original synthetic JoLight motif benchmark adapted in
  `JoLight/music_research/motif_benchmark.py` and corresponding tests:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New benchmark guide and source manifest:
  [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt). Existing matcher and scanner
  retain their assignments. No recordings or external audio are distributed.

- Own original JoEnergy PC status report and local-copy view adapted in
  `JoEnergy/pc_status.py`, `JoEnergy/snapshots/pc/` and corresponding tests:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New guide section, source manifest and
  synthetic example: [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt).
  Existing JoHealth sampler and other views retain their assignments.

- Own original JoHealth dashboard current-state projection in
  `JoHealth/monitor_copy.py`, the new version of `JoHealth/history.py`,
  Monitor view changes and corresponding tests: [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  The earlier MIT license grants to the original history reader remain valid.
  New documentation and source manifest: [CC-BY-SA-4.0](LICENSES/CC-BY-SA-4.0.txt).

- Own original JoEnergy technical heating register tab adapted in
  `JoEnergy/snapshots/heating/`, `JoEnergy/snapshots/heating_view_copy.py`,
  new versions of `JoEnergy/heating_snapshot.py` / `JoEnergy/heating_capture.py`
  and corresponding tests: [EUPL-1.2](LICENSES/EUPL-1.2.txt). The earlier
  MIT grants for the register evaluator remain valid. New guide, source
  manifest and synthetic example CC-BY-SA-4.0.

- Own original JoEnergy vehicle cost comparison adapted in
  `JoEnergy/snapshots/vehicles/`, `JoEnergy/snapshots/vehicle_view_copy.py`,
  the new version of `JoEnergy/vehicle_costs.py` and corresponding tests:
  [EUPL-1.2](LICENSES/EUPL-1.2.txt). New guide sections, source manifest
  and synthetic example CC-BY-SA-4.0. Earlier grants remain effective.

- Own original JoEnergy month, week and load profile views adapted in
  `JoEnergy/snapshots/analytics/`, `JoEnergy/snapshots/analytics_copy.py`
  and corresponding tests: [EUPL-1.2](LICENSES/EUPL-1.2.txt). New guide,
  source manifest and synthetic example CC-BY-SA-4.0. Original calendar
  and load evaluator license grants remain effective.

- Own original JoHealth hardware detail report and UI adapted in
  `JoHealth/hardware_details.py`, the new `JoHealth/monitor_copy.py`
  and Monitor changes and corresponding tests: [EUPL-1.2](LICENSES/EUPL-1.2.txt).
  New guide, source manifest and synthetic example CC-BY-SA-4.0.
  Earlier reader and Monitor license grants remain effective.
