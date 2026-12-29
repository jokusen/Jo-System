# JoLight / JoStage – lokaler Labor-Vorcheck

Die ursprünglichen Lab-Control-Bausteine für die beobachtende Vorprüfung
sind in drei zusammengehörenden Modulen verfügbar. Sie arbeiten getrennt
von der produktiven Showsteuerung. Keine dieser Prüfungen erteilt eine
Berechtigung für DMX, Art-Net, Shelly-Schaltung oder physische Bewegung;
keine startet einen Dienst oder verändert Geräteparameter.

## 1. Stromversorgung beobachten

`lab_device_readiness.ReadOnlyShellyObserver` verwendet den bereits
veröffentlichten JoPower-Transport mit deaktivierter Schaltfunktion.
Ein explizit konfigurierter Gen2+/Gen3-Shelly und seine Komponente werden
über feste lokale GET-Aufrufe gelesen. Geräte-ID vor und nach dem Status,
gemeldete Fehler, ausgeschalteter Ausgang und eine plausible Leistung
zwischen 0 und 1 W müssen zusammenpassen. Eine ausbleibende Antwort ist
kein ausgeschalteter Ausgang. Der Beobachter wird nach Überschreitung der
Rückgabefrist nicht erneut verwendet; eine bereits blockierende,
rein lesende HTTP-Abfrage kann noch auslaufen.

Beispiel für einen ausdrücklich ausgewählten eigenen Shelly (Platzhalter
aus der lokalen Geräteverwaltung ersetzen):

```python
from JoLight.lab_device_readiness import ReadOnlyShellyObserver
observer = ReadOnlyShellyObserver("LOCAL_IPV4:PORT", "EXPECTED_DEVICE_ID", switch_id=0)
evidence = observer.confirm_off()
print(evidence.output_off, evidence.active_power_w, evidence.physical_isolation_verified)
```

Der letzte Wert ist immer falsch. Ein gemeldetes „aus“ ist keine
elektrische Freischaltung, kein verifizierter Hauptschalter und kein
unabhängiger BLACKOUT-Nachweis.

## 2. Kamerabilder beobachten

`lab_camera_capture_preflight.CameraInspection` verbindet die vorhandenen
CalCam- und KiCam-Snapshotadapter: ein CalCam-Bild und je ein Bild der beiden
zugeordneten KiCams. Keine Suche nach Geräten, keine permanenten Streams,
keine Aufnahme auf Platte; bei einem MJPEG-Endpunkt wird höchstens ein
Bildkandidat ausgewertet. Das Paket prüft Rollen, gemeldete Identitäten
und die lokalen Empfangszeitpunkte. JPEG-Kopf, Dekodierung und
Abbildungsgröße werden geprüft, danach werden nur Bildstatistiken
ausgegeben: mittlere Helligkeit, Streuung, Perzentil, Anteile heller und
gesättigter Pixel. Niedrige Streuung ist ein Hinweis auf eine gleichförmige
Szene, kein Nachweis eines Kameradefekts.

Installation der bereits verwendeten Kameraabhängigkeiten:

```bash
python3 -m pip install -r JoLight/requirements-camera-opencv.txt -r JoLight/requirements-camera-serial.txt
```

Einmal ausdrücklich ausgewählte Adapter, beispielsweise die vorhandenen
`CalCamReader` und `StockKiCamTransport` (oder direkte
`KiCamNetworkTransport`-Adapter), werden vom lokalen Aufrufer erstellt.
Beim Erstellen eines seriellen Adapters wird der ausgewählte Port
geöffnet. Keine automatische Geräteauswahl. Beide KiCam-Adapter gehören
während des Aufrufs ausschließlich dieser einen Prüfung und werden danach
geschlossen.

```python
import time
from JoLight.lab_camera_capture_preflight import CameraInspection, summarize_camera_capture

# calcam, left und right sind zuvor explizit ausgewählte Adapter.
# left_id und right_id stammen aus der lokalen Geräteverwaltung.
inspection = CameraInspection(calcam, left, right, left_id, right_id)
receipts = inspection.capture()
health = summarize_camera_capture(receipts, left_id, right_id, now_monotonic=time.monotonic())
for check in health:
    print(check.name, check.state, check.ready, check.details)
```

Bei Zeitüberschreitung wird kein Ergebnis übernommen und derselbe
Prüfaufruf nicht wiederholt. Ein bereits blockierender Adapter kann noch
auslaufen; deshalb bis zu dessen Schließen keine weitere Benutzung
dieser Geräte. Die Bildstatistiken werden erst nach erfolgreicher
Dekodierung erzeugt. Empfangszeit, Bildstruktur und gemeldete Identität
sind keine physische Kalibrierung, keine garantierte frische Belichtung
und keine kryptografische Geräteauthentifizierung. Der CalCam-Reader
liefert hier keine stabil attestierte Geräte-ID. Die ursprüngliche
`verify_camera_evidence`-Prüfung kontrolliert außerdem bereits vorliegende
kalibrierte Beobachtungen formal, beweist die Kalibrierung aber nicht.

## 3. USB-DMX-/QLC+-Prozessbeobachtung unter Linux

`lab_qlc_process_inventory` prüft für den explizit angegebenen stabilen
Gerätepfad ausschließlich Prozess- und Dateideskriptor-Metadaten unter
`/proc`; es öffnet den seriellen Ausgang nicht. Es erkennt mehrere
QLC+-Prozesse oder andere Prozesse, die dasselbe Zeichengerät offen
halten, auch wenn dieses über einen anderen Pfad angesprochen wird.

```bash
python3 -B -m JoLight.lab_qlc_process_inventory \
  --device-by-id /dev/serial/by-id/REPLACE_WITH_EXACT_ADAPTER_ID
```

Ein fehlender Prozessnachweis ist nicht gleich ein freier Bus. Linux
kann Prozesse ausblenden; die reine lokale Ansicht kann keine
systemweit vollständige Sicht, keine ausschließliche USB-/Art-Net-
Eigentümerschaft und keinen unabhängigen BLACKOUT bestätigen.
Exitcode 3 bedeutet unvollständige oder blockierte Beobachtung; die
aggregierte Ausgabe bleibt als Diagnose nützlich. Der Originaltest
bestätigt dieses Verhalten auch bei einem vollständig gelesenen,
synthetischen Prozessverzeichnis.

## Offline-Tests

```bash
python3 -B -m unittest discover -s tests -p 'test_jolight_lab*.py'
```

Die Tests verwenden synthetische JPEGs, künstliche Kameraadapter,
einen Loopback-HTTP-Server sowie synthetische Prozessbeobachtungen.
Keine physische Kamera, kein Shelly, kein DMX-Ausgang. Die privaten
Rig-Adressen und die laufende hardwarebezogene Fachentwicklung bleiben
außerhalb dieses Pakets.

MIT-Code, Dokumentation CC BY 4.0, Jo-System / jokusen.
