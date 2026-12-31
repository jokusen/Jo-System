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
