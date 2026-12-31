# JoLight – softwareseitige Abnahme ohne Geräte

Der ursprüngliche JoLight-Selbsttest steht als öffentlicher, auf die
aktuellen Jo-System-Module abgestimmter Aufruf zur Verfügung. Er prüft
keine reale Leuchte, Kamera oder Freigabe und startet weder Spotify noch
einen Modellanbieter. Er nutzt die bereits bestehenden Regressionstests
statt eine zweite Test- oder Lichtsteuerung aufzubauen.

In einem sauberen Git-Checkout unter Linux/POSIX mit den bestehenden JoLight-Abhängigkeiten und Tk (Ubuntu: `python3-tk`):

```sh
python3 -B -m JoLight.software_acceptance --output-dir /tmp/jolight-software-check-001
```

Das Verzeichnis muss neu sein und außerhalb des Repositories liegen.
Vorhandene Berichte werden nicht überschrieben oder gelöscht. Die
Prüfprotokolle verbleiben lokal im neuen privaten Verzeichnis; sie werden
nicht automatisch hochgeladen oder in Git abgelegt.

Die Prüfung bindet die Ergebnisse an den tatsächlichen Git-HEAD. Optional
kann `JOLIGHT_SOURCE_SHA` den ausdrücklich erwarteten Commit vorgeben.
Ein vor oder nach dem Lauf geänderter oder nicht sauber identifizierbarer
Checkout liefert keinen PASS. Die Python-Assertions müssen aktiv sein. Vor den eigentlichen Tests
wird der ursprüngliche Netzwerk-/Hardware-Guard in einem Kindprozess
geprüft, einschließlich der Socket-Aliase. Jeder Test erhält eine getrennte
lokale Umgebung ohne vorhandene Anmeldedaten oder Privatkonfiguration.
Das ist eine Python-Testschutzmaßnahme, keine Betriebssystem-Sandbox.

Die feste Softwareprüfung umfasst die vorhandenen Sicherheits-, Blackout-,
Fixture-, Desktop-, Raum-, Simulations-, Audio-, Rezept- und Vision-Suiten
mit synthetischen Eingaben und NullOutput sowie einen separaten UI-Import-
und sicheren Engine-Starttest. Tests, die echte lokale TCP-Sockets benötigen,
GUI-/Hardwareabnahmen und die vollständige Jo-System-CI bleiben getrennt.
Kein Audio-/Musiktitel wird aus einem externen Dienst bezogen.

- `selftest.json`: maschinenlesbarer Status, Commit, Schritte und Laufzeiten
- `selftest.md`: kompakte lesbare Ergebnisübersicht
- `logs/`: private, bounded Schrittprotokolle
- `--quick`: nur erste Sicherheitsgruppen, ausdrücklich **INCOMPLETE**, nicht PASS
- `--time-budget`: globales Zeitbudget; bei Timeout wird die gesamte Test-Prozessgruppe beendet

PASS bedeutet ausschließlich, dass die festgelegten öffentlichen
Softwaretests in diesem Lauf bestanden wurden. Er erteilt keine
Hardware-, Geräte-, Anbieter- oder Installationsfreigabe. Firmware- und
reale Live-Abnahmen bleiben jeweils eigene Prüfungen.

Software: EUPL-1.2; diese Anleitung: CC BY-SA 4.0. Herkunft und Anpassungen
stehen in `SOFTWARE_ACCEPTANCE_ORIGINS.json`.

## Exakten Test-Quellstand unter Linux bereitstellen

Der ursprüngliche Linux-Test-Staging-Aufruf ist für den öffentlichen
Jo-System-Baum angepasst. Er übernimmt ausschließlich einen **ausdrücklich
gewählten, vertrauenswürdigen lokalen Git-Commit** in einen neuen, externen
Testordner; uncommittete Dateien und Git-Historie werden nicht übernommen.
Es wird kein Update installiert, kein Dienst gestartet und kein `current`-Link
oder vorhandener Teststand umgeschaltet.

```sh
bash JoLight/scripts/linux/stage_test_release.sh "$PWD" "$(git rev-parse HEAD)" \
  /tmp/jolight-test-stage-001 "$(command -v python3)"
```

Verwende den bereits eingerichteten Python-Interpreter mit den dokumentierten
JoLight-Abhängigkeiten. Der Elternordner muss existieren, das Ziel darf nicht
existieren und der gewählte Pfad darf keine Symlink-Komponenten enthalten.
Das Werkzeug erstellt einen lokalen, flachen, vom Arbeitsbaum unabhängigen
Git-Checkout des exakten Commits. Alle regulären Dateien werden vor und nach
der bestehenden 19-Schritt-Softwareprüfung über Git-Blob-ID, Pfad und
Dateimodus abgeglichen. Die Git-Metadaten des Testcheckouts werden anschließend
entfernt; die geprüfte Quellkopie unter `releases/<SHA>` erhält keine
Schreibrechte. Dateimodi sind eine Schutzmaßnahme gegen versehentliche
Änderungen, keine manipulationssichere Signatur. Bei Fehlern gibt es keinen
PASS-Beleg; das neue lokale Verzeichnis und gegebenenfalls Prüfprotokolle
bleiben zur Diagnose erhalten. Ein bereits vorhandenes Ziel wird grundsätzlich
nicht geändert. Symlinks und Submodule im Commit werden nicht unterstützt.

`stage.json` dokumentiert den geprüften Commit, Git-Tree und die Anzahl
verifizierter Blobs; `acceptance/selftest.json` enthält die bereits bekannte
Softwareprüfung. Beides bleibt lokal. Die Ausführung eines Git-Commits ist
nur für einen selbst geprüften, vertrauenswürdigen Quellstand gedacht; der
Python-Guard ist keine allgemeine Sicherheits-Sandbox. Eine Geräte-,
Produktiv- oder vollständige Repository-CI-Abnahme ist damit nicht erteilt.

Die Herkunft des übernommenen Staging-Einstiegs und der Tests ist in
`STAGING_ORIGINS.json` vermerkt.
