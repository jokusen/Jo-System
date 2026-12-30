<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoHealth: einmalige lokale Host-Telemetrie

Dieses Paket veröffentlicht die bestehenden lokalen Erfassungsfunktionen
aus `extra_telemetry.py` und dem ursprünglichen Health-Monitor als portablen,
**ausdrücklich zu startenden** Einzelabruf. Kein zweiter Health-Daemon,
kein geplanter Auftrag und keine Änderung einer laufenden Datenbank.

Unter Linux, mit Python und der optionalen psutil-Abhängigkeit in der
bereits verwendeten lokalen Python-Umgebung:

```sh
python3 -m pip install -r JoHealth/requirements-telemetry.txt
python3 -B -m JoHealth.host_telemetry --local
```

Der Befehl erzeugt genau eine JSON-Stichprobe auf stdout. Die tatsächliche
Messung ist lokal und unprivilegiert. Ausgabe enthält private
Geräte-/Interface-/Mountnamen sowie Betriebsdaten: nicht ins öffentliche
Repository kopieren oder öffentlich weiterleiten. Optional explizit einen
zusätzlichen **bekannten lokal eingebundenen** Mountpoint auswählen:

```sh
python3 -B -m JoHealth.host_telemetry --local --mount / --mount /mnt/example
```

Nur explizit angegebene und vorhandene Mountpoints mit unterstütztem
Dateisystemtyp werden abgefragt, standardmäßig nur `/`. Keine Suche
nach ungemounteten Datenträgern, keine Lese-/Schreibtests, kein Einhängen
und keine SMART-Aktualisierung. Ein Dateisystemtyp beweist nicht, dass
sein darunterliegender Datenträger tatsächlich lokal ist; bekannte
Netzwerk-Mounts deshalb nicht wählen. Overlay-/Pseudo-Dateisysteme sind
ausgenommen.

## Daten und Grenzen

* CPU-Auslastung (auch je logischem Kern, tatsächlich gemessenes
  100-ms-Intervall), Takt, CPU-Statistik, RAM und Swap.
* Netzwerk-Linkstatus, Geschwindigkeit, MTU und Carrier (ausschließlich
  die ausgewählten Sysfs-Carrier-Dateien), lokale I/O-Zähler;
  keine IP-/MAC-Adressen oder Prozessliste.
* Datenträger-Rohzähler für Linux-SD/NVMe wie im Original, keine
  Nullersatzwerte für fehlende Quellen. Keine Identitäts- oder
  Vollständigkeitsgarantie der Zähler. Speicherbelegung nur ausgewählter
  Mountpoints.
* Falls installiert, optional `sensors -j` und der feste lesende
  `nvidia-smi`-Abfragebefehl. Die ursprüngliche Einzel-GPU-Ansicht wird
  nur bei genau einem gemeldeten Gerät geliefert. Ein vorhandener
  GPU-Eintrag beweist nicht, dass alle Werte bekannt sind. Unbekannte
  numerische Werte bleiben None; keine nicht endlichen JSON-Werte.

Die Ausgabe passt in das bestehende Schema von
[JoHealth.snapshot_diagnostics](README.md) und kann lokal ausgewertet
werden. Nur der vorhandene Health-Eigentümer darf eine produktive
Stichprobe übernehmen. Begleitende Dienste, SMART-Cache und Kernel-
Beobachtungen werden nicht noch einmal gesammelt: dafür existieren die
[passiven JoTasks-Hostdiagnosen](../JoTasks/HOST_DIAGNOSTICS.md).
Ein fehlender Abschnitt ist keine Gesundheitserklärung. Für vergleichbare
I/O-Raten müssten Zählerquellen/Boot-Identität separat bestätigt werden.
Der Abruf kann eine GPU aufwecken oder vorhandene Sensor-Lesevorgänge
auslösen, verändert aber keine Geräteeinstellung und startet keine
Dauerüberwachung. Kein externer Dienstaufruf oder Versand.

Die Veröffentlichung enthält keine lokalen Seriennummern, Messwerte,
privaten Pfade, Prozesslisten, Telegram-Client oder automatischen
Retention-/Löschcode. Die ursprünglichen Dateisystem-/Gerätespezifika
wurden durch explizite lokale Eingaben ersetzt. Die existierende
Verlaufs- und Warnungsauswertung bleibt unverändert.

## Tests und Herkunft

```sh
python3 -B -m unittest discover -s tests -p test_johealth_host_telemetry.py
```

Tests mit synthetischem psutil-Provider und künstlichen Sensorantworten
benötigen psutil nicht. Zusätzlich wurde der wirkliche Einzelabruf in
einer separaten Linux-Testumgebung mit psutil 7.2.2 ausgeführt; die JSON-
Struktur wurde gelesen, keine privaten Werte veröffentlicht.
Die reale Übernahme/Installation auf einem Betreibergerät ist separat.

Bytegenau überprüfte eigene Originalquellen: `extra_telemetry.py`
(SHA256 `5a18375c098bf4e59f9d3b637b3d83ba026a0637a7210f4d9fca2f877b362123`)
und `health_monitor.py`
(SHA256 `f0ad660226dff84727e04a0988c83c558d7654cca3066c689c41e93b8ccbf113`).
Die passenden ursprünglichen Parser-/Telemetry-Tests wurden gegen ihre
Originalprüfsummen geprüft und auf synthetische Quellen umgestellt.
Bereits veröffentlichte Warnungs-, Verlaufs-, Kernel- und
SMART-Cache-Auswertungen werden nicht doppelt implementiert.

Neue eigene Software und Tests:
[EUPL-1.2](../LICENSES/EUPL-1.2.txt).
Dokumentation: [CC BY-SA 4.0](../LICENSES/CC-BY-SA-4.0.txt).
psutil ist eine externe optionale Abhängigkeit; kein Fremdcode wird
mitgeliefert.
