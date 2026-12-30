<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoTasks: lokale Metadaten einer isolierten Ausführung auswerten

Die vorhandenen Parser aus `project_isolation_observer.py` stehen als
unabhängige, portable Python-Funktionen zur Verfügung. Sie prüfen
**bereits vorliegende** Metadaten anhand des ursprünglichen festen
Beobachtungsformats. Es entsteht kein neuer Runner, kein
Freigabeverfahren, keine Prozesssteuerung und keine zweite Datenbank.

## Was hier geprüft werden kann

- Mountinfo: Kernel-Pfad-Escapes, begrenzte Zeilen/Felder, eindeutige
  Mount-IDs und die ursprüngliche Allowlist für das beschriebene
  Layout. Quell- und Runtime-Bind müssen vorhanden und read-only sein.
  Scratch darf genau einen schreibbaren tmpfs-Mount unter der
  erwarteten Adresse haben; höchstens ein zusätzlicher read-only
  Platzhalter dort ist im historischen Layout vorgesehen. Sonstige
  mehrfach belegte Mountziele, unbekannte Mounts oder Masken ohne
  nodev werden zurückgewiesen.
- Prozessstatus: erwartete nicht-Root-UID, effektive Capabilities null,
  NoNewPrivs und Seccomp. `require_stopped` prüft ausschließlich
  das übergebene Statusfeld, sendet kein Signal.
- Cgroup: die ursprünglichen festen Beobachtungswerte (1 GiB RAM,
  64 PIDs, CPU-Quote höchstens ein Fünftel der Periode). Das sind
  **historische Werte des isolierten Regressionstestprofils**, keine
  neuen lokalen oder Anbieter-Kontingentgrenzen.
- Prozess-Startzeitfeld aus procfs, Namensraum-Kennungen,
  erwartete systemd-Invocation/Zugehörigkeit und PID-Feld eines
  übergebenen fdinfo-Textes. Kein offener PIDFD und keine Aussage,
  ob ein Prozess noch lebt.

Die Funktionen sind reine Datenprüfung, sie lesen keine Datei,
holen keine Systemzustände ein, starten weder Prozess noch Dienst
und geben keine Ausführungsberechtigung. Der bisherige autorisierte
lokale Owner bleibt für eine tatsächliche, zeitlich gebundene
Beobachtung und Ausführung verantwortlich. Die hier geprüften
Metadaten müssen von ihm oder einem unabhängig vertrauenswürdigen
Beobachter stammen, niemals aus der Selbstauskunft eines Workloads.
Auch ein vollständig passender synthetischer Satz ist **kein**
Sandbox-, Prelaunch-, Systemzustands- oder Autorisierungsnachweis.

## Synthetisches Beispiel

```python
from JoTasks.isolation_metadata import mount_records, status_fields, verify_cgroup

rows = mount_records(
    "1 0 0:1 / /example ro,nosuid,nodev - tmpfs tmpfs ro"
)
assert rows[0][0] == "/example"

status_fields("Uid: 1000 1000 1000 1000\n"
              "CapEff: 0000000000000000\n"
              "NoNewPrivs: 1\nSeccomp: 2\n", 1000)

verify_cgroup({"memory.max": b"1073741824",
               "pids.max": b"64",
               "cpu.max": b"20000 100000"})
```

Diese Beispielwerte sind keine Betriebsdaten. Der Mount-Parser
liest zunächst nur eine einzelne Zeile; eine komplette Layoutprüfung
verwendet `assess_mounts(rows, source, scratch, runtime, arg0_parent)`
mit unabhängig bestätigten, expliziten absoluten Pfaden. Die
Identity-Parser verwenden explizit den zu prüfenden PID bzw. Unit,
die erwartete Scope und UID sowie den zuvor erhaltenen CLI-Rückgabecode.

Ausgabe und Eingabemetadaten können lokale Identitäts- und
Pfadangaben enthalten: privat behandeln, keine Live-Logs oder
Prozesslisten veröffentlichen.

## Tests und Quelle

```sh
python3 -B -m unittest discover -s tests -p test_jotasks_isolation_metadata.py
```

Die ursprünglichen Tests wurden auf synthetische, übergebene
Metadaten portiert; sie starten keinen Workload. Zusätzlich
wurden der procfs-Stat-Parser und Namespace-Parser mit dem eigenen
Prozess einer separaten Linux-Testumgebung gelesen, ohne Rohwerte
oder Identifikatoren zu veröffentlichen. Keine Prüfung eines
produktiven Sandboxes oder dessen Laufzeitidentität.

Bytegenau geprüfte aktuelle eigene Originalquellen:

- `project_isolation_observer.py`, SHA256
  `0e0093386a9bdbd1982221adb15da083422bd33fa14df3de9a57c3a0f7de7ada`
- `test_project_isolation_observer.py`, SHA256
  `92a35699336b8f68a8eb3b3a6a1c8d92fc6148528ef3db639fd3a29ba26fa34b`
- `test_project_isolation_identity.py`, SHA256
  `ad6e675337620584fb1c33734ec1d506d2ec44ff93f43ff682d1d48ac00747b4`

Originale Live-Prozessbeobachtung, geschützte Pfad-/Handle-Custody,
Launcher, Signale, Queue und Autoritätsmechanismen wurden ausdrücklich
nicht übernommen. Vorhandene öffentliche Host-/Kernel-Auswertungen
bleiben unverändert.

Software/Tests [EUPL-1.2](../LICENSES/EUPL-1.2.txt);
Anleitung [CC BY-SA 4.0](../LICENSES/CC-BY-SA-4.0.txt).
