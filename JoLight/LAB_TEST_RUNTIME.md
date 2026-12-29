# JoLight: automatischer Labor-Testlauf (synthetische Betriebsart)

Der vorhandene `TestOrchestrator`, `FixtureTestRunner`, die
Runtime-Dienstschnittstelle und die künstlichen Worker-Adapter
sind jetzt mit der öffentlichen Licht-Engine, Fixture-Forschung,
dem bestehenden Probe-Replay und der lokalen Berichtsablage
verbunden. Das ist der ursprüngliche Zustandsautomat, keine zweite
Entwicklungs- oder Test-Queue.

Der veröffentlichte Runtime-Pfad akzeptiert ausschließlich die
konkrete `NullOutput`-Ausgabe. Die gelieferten Beispielkameras
erzeugen künstliche Referenz- und Sample-Frames und besitzen
keinen Gerätezugriff. Auch das ursprüngliche Flag
`allow_real_output` ist in diesem Paket nur für Tests der
Ausgabe-Freigabelogik mit `NullOutput` verwendbar, keine echte
Hardwarefreigabe. Ein Netzwerksender, Live-Kamera-Provider,
Leistungs-/Schaltgeräte sowie der produktive Hardware-Worker werden
hier nicht eingerichtet. Das Haze-/Fan-Profil bleibt ausgeschlossen.

## Einen vollständigen simulierten Lauf ausführen

Vom Repository-Hauptverzeichnis aus:

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from JoLight.engine import LightingEngine
from JoLight.fixtures import load_patch
from JoLight.outputs import NullOutput
from JoLight.test_profiles import load_test_profile, resolve_profile_fixtures
from JoLight.test_reporting import TestReportStore
from JoLight.test_models import BuildIdentity, TestAuthorizationScope
from JoLight.test_runtime_services import TestRuntimeServices
from JoLight.test_fixture_runner import FixtureTestRunner
from JoLight.test_orchestrator import TestOrchestrator
from JoLight.test_dry_runtime import (
    DryRunCameraService, _dry_run_group_runner, _dry_run_learning_runner,
)
from JoLight.lab_control import report_session

root = Path("JoLight/examples/lab_dry_run")
profile = load_test_profile(root / "test_profile.json")
patches = load_patch(str(root / "patch.json"))
output = NullOutput()
engine = LightingEngine(patches, output)
engine.enable_output_safely()
cameras = DryRunCameraService()
# Deklarierte synthetische Testidentität, kein Nachweis eines installierten Builds.
services = TestRuntimeServices(
    engine, cameras, None, None, "null", BuildIdentity("example", "a" * 40)
)
with TemporaryDirectory() as directory:
    store = TestReportStore(directory)
    runtime = TestOrchestrator(
        profile, patches, services, store, FixtureTestRunner(engine, cameras),
        group_runner=_dry_run_group_runner, learning_runner=_dry_run_learning_runner
    )
    runtime.preflight()
    runtime.authorize(TestAuthorizationScope(
        runtime.session_id,
        tuple(p.stable_instance_id for p in resolve_profile_fixtures(profile, patches))
    ))
    result = runtime.run()
    print(result.state.value, result.result.value, len(result.fixture_results))
    print(report_session(store, result.session_id)["schema"])
    assert not result.authorized and not engine.state.output_enabled
    assert not engine.has_transmitted_frame
```

Der Lauf arbeitet die beiden künstlichen Scheinwerfer ab, erzeugt
einen simulierten Gruppenbericht und nutzt den vorhandenen
Lern-Executor für begrenzte synthetische Proben. Der Hazer wird
ausgeschlossen. Der Beispiel-Gruppenrunner meldet nur Simulation,
keine physische Gruppenprüfung; auch Kandidaten-Audits sind kein
Nachweis eines realen Lernfortschritts. Berichte werden rein lokal
mit der Konfiguration und einem Prüfsummenmanifest abgeschlossen.

Der Orchestrator bindet Scope, ursprüngliche Patch-Konfiguration
und Sitzung. Der gemeinsame Fixture-Runner behält keine alte
Sitzungsfreigabe; ein zusätzlicher vom Aufrufer bereitgestellter
Freigabe-Check bleibt erhalten. Fehlerhafte Kamerazustände, fremde Ausgabeeigentümer,
geänderte Patches, widerrufene Freigaben, fehlende Runner,
Berichtsfehler, unterbrochene Läufe und fehlgeschlagene Lernphasen
werden getrennt behandelt. Keine nachträgliche Übernahme eines
abgebrochenen Laufs; nur ausdrücklich ausgewählte unvollständige
Sitzungen ohne vorhandenes Abschlussmanifest können mit
`recover_unfinished_session` als wiederherstellungsbedürftig
gekennzeichnet werden. Ein bereits terminaler Zustand kann auch
bei fehlendem Manifest nicht unter derselben ID neu gestartet werden.
Die Kameraübergabe und Ausgabesperre
werden im simulierten Lauf abgeschlossen, bevor ein Ergebnis als
fertig geführt wird.

## Prüfung

```bash
python3 -m pip install -r JoLight/requirements-audio.txt -r JoLight/requirements-camera-opencv.txt
python3 -m unittest discover -s tests -p 'test_runtime_*.py' -v
```

Die neuen Runtime-Prüfungen verwenden nur künstliche Beobachtungen,
Speicherframes, explizite temporäre Berichte und künstliche
Testidentitäten. Bestehende reine Replay-Prüfungen bleiben dabei
unverändert verfügbar. Die separate reale Hardware- und
Langzeitabnahme ist nicht Teil dieser Veröffentlichung.

## Automatischer Aufruf der öffentlichen CLI

Aus einem unveränderten Git-Checkout mit installierten Abhängigkeiten:
Der Berichtsordner muss außerhalb des Checkouts liegen, damit die
Quellidentität nachprüfbar bleibt. Ohne expliziten Ordner nutzt die CLI
`~/Documents/Jo-System/JoLight-Simulation`, getrennt von privaten
JoLightAI-Testberichten. Unter Linux/macOS zum Beispiel:

```bash
export JOLIGHT_TEST_REPORT_DIR="$(mktemp -d)"
python3 -B -m JoLight.test_cli list --json
python3 -B -m JoLight.test_cli preflight --profile synthetic-rig --json
python3 -B -m JoLight.test_cli data-run --profile synthetic-rig --wait --repeat 2 --json
```

Der ursprüngliche CLI-Ablauf erzeugt pro Lauf eine eindeutige Sitzung,
startet einen separaten Python-Worker, prüft dessen Abschlussmanifest
und legt einen Vergleich der beiden Wiederholungen ab.
`status`, `inspect`, `report` und `compare` nutzen dieselben Berichte.
`--detach` ermöglicht einen einzelnen Hintergrundlauf; `abort` und
`safe-dark` setzen ausschließlich lokale Kontrollmarker für einen
aktiven synthetischen Worker. Stale Worker werden nicht neu gestartet;
der Status kann einen eindeutig unbeaufsichtigten unvollständigen
Lauf als wiederherstellungsbedürftig kennzeichnen. Ungültige oder
terminale Berichte werden nicht überschrieben. Die CLI unterstützt
keinerlei echte Hardwareausgabe. Reale Laufbefehle bleiben gesperrt.
Eine ausdrücklich konfigurierte lesende Gerätevorprüfung ist separat in
[LOCAL_PREFLIGHT.md](LOCAL_PREFLIGHT.md) dokumentiert. Der Quellnachweis stammt aus dem Git-Checkout;
eine behauptete SHA in der Umgebung wird nicht akzeptiert.

Exitcodes der Laufbefehle: 0 bestanden, 1 Warnung, 2 fachlich
fehlgeschlagen, 3 blockiert, 4 abgebrochen/Wiederherstellung nötig,
5 Prozess- oder Berichtsfehler. Für automatisierte Auswertung
bitte zusätzlich die JSON-Antwort und das geprüfte Abschlussmanifest
beachten. Berichte enthalten künstliche Testdaten und bleiben lokal.
