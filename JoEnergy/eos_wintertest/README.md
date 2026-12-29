> Historischer reproduzierbarer Test für exakt EOS v0.4.0rc4, nicht für eine reale Hydronik-Anlage. Ausschließlich in einem neuen Arbeitsordner mit separater Upstream-Kopie ausführen. Die Python-Audit-Hooks des Starters sind eine zusätzliche Testbarriere, keine vollständige Betriebssystem-Sandbox. Keine produktive Heizung oder privaten Daten einbinden.

# JoEnergy × Akkudoktor-EOS: Wintertest

Ausschließlich erfundene Daten. Keine Anlage, keine Geräteadressen, keine privaten
Messreihen, kein EOS-Dauerdienst. Die Rechenläufe verwenden den EOS-Planungskern bzw.
die vorhandenen EOS-Tests zur Aufbereitung von Messdaten, keine Live-API.

## Umfang

- Ein Haus, eine Wärmepumpe, 96 Viertelstunden, −7 bis +1 °C Außenluft,
  wenig Solarleistung, teurerer Abendtarif. Die Mindesttemperatur im Modell ist 20 °C.
- Belastungsprobe: In den ersten acht Stunden ist Wärme im Modell künstlich
  nicht verfügbar. Das ist keine Betriebsempfehlung. Geprüft wird, ob ein
  technisch akzeptierter Plan trotzdem unter die Komfortgrenze fallen kann.
- Acht vorhandene EOS-Checks zur Eingabe, darunter fehlender oder veralteter
  Wärmepumpenstrom, fehlende Raumtemperatur und fehlende Außentemperaturprognose.

Der Lauf belegt keine Kostenersparnis und keine Eignung zur Regelung einer realen
LG. Für einen privaten Rücktest braucht es insbesondere separat zuordenbaren
Wärmepumpenstrom und Raumtemperaturen mit tatsächlichem Messzeitpunkt. Für die spätere
Anzeige sollte JoEnergy die Komfortgrenze in der Ausgabe zusätzlich selbst prüfen.

## Reproduktion

Python 3.12.16; exakt EOS v0.4.0rc4 (Commit 81a34c3bb412625f64dadb24d32a9016d3422b3a).
Benötigt wird `uv`; der Download ist nur zur Einrichtung erforderlich. Der
Teststarter sperrt Netzwerkverbindungen aus Python und verwendet ein separates HOME.

```bash
git clone --depth 1 --branch v0.4.0rc4 https://github.com/Akkudoktor-EOS/EOS.git upstream
test "$(git -C upstream rev-parse HEAD)" = 81a34c3bb412625f64dadb24d32a9016d3422b3a
(cd upstream && UV_CACHE_DIR="$PWD/../uv-cache" UV_PROJECT_ENVIRONMENT="$PWD/../venv" uv sync --locked --extra dev --python 3.12)
mkdir -p test-home
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 venv/bin/python isolated_pytest.py -q -s --disable-warnings ../test_josystem_winter.py 'tests/test_planningrequestthermal.py::test_missing_inputs_leave_the_heat_pump_out_with_a_warning_that_names_them' 'tests/test_planningrequestthermal.py::test_the_heat_is_inferred_from_the_power_where_no_heat_is_measured' 'tests/test_planningrequestthermal.py::test_a_missing_room_target_channel_never_stops_the_planning'
```

Der geprüfte Konsolenauszug steht in `verification.txt`. Das Archiv enthält
nur den Test, den Starter, diesen Bericht und das Ergebnis, nicht den EOS-Quellcode.

## Neue unabhängige Wiederholung am 29.12.2026

Der exakte oben genannte Commit wurde überprüft, die gesperrten Abhängigkeiten installiert und dieselben zehn Tests lokal ausgeführt. Ergebnis: 10 bestanden, 5 Warnungen; nominell mindestens 20 °C, künstliche Sperrphase mindestens 13,995 °C. Siehe `verification_2026-12-29.txt`. Das ist ein synthetischer Rechenfall und **kein** Nachweis für Steuerung, Effizienz oder die wasserbasierte LG THERMA V-Heizung. Das Szenario bildet insbesondere keine qualifizierte hydraulische Heizkörper-/Pufferspeicherkonfiguration ab. Der Upstream-Quellcode (Apache-2.0) und seine Abhängigkeiten sind nicht Bestandteil dieses Pakets. Die Jo-System-CI prüft die Integrität der Testdateien, installiert EOS jedoch nicht für jeden Lauf.

Für einen neuen Reproduktionslauf den Inhalt dieses Ordners in einen separaten leeren Arbeitsordner kopieren und dort die Befehle oben ausführen (der Starter erwartet dort `upstream/`). Keine Steuer- oder Gerätezugänge konfigurieren.
