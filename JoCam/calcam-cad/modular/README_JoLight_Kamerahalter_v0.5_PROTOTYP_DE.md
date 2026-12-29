# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight-Kamerahalter v0.5 - modularer Prototyp

Für Seeed Studio XIAO ESP32S3 Sense mit OV3660 in der JoLight-CalBox.

## Was v0.5 verbessert

- Die geprüfte Montageschiene und der geprüfte Neigebügel aus v0.4 bleiben unverändert.
- Die neue offene Schnittstelle **JCI-1** trennt Neigemechanik und Kameraeinsatz.
- Der XIAO-Einsatz verwendet weiterhin die real bestätigte **FIRM-Passung 0,55 mm**.
- Der XIAO-Einsatz fällt in die Öffnung der JCI-1-Basis. Dadurch wird die bisherige Linsenhöhe nicht um eine zusätzliche Adapterplatte angehoben.
- Ein abnehmbarer Schutzbügel begrenzt die Bewegung des kleinen Kameraboards. Linse und Flexkabel werden nicht geklemmt.
- Eine universelle JCI-1-Kameraplatte ist als Vorlage für spätere Kameras enthalten.

Die offizielle Seeed-Dokumentation bestätigt, dass das Kameramodul des XIAO ESP32S3 Sense austauschbar ist. Unter anderem wird eine kompatible OV5640-Variante genannt. Die JCI-1-Schnittstelle ist deshalb bewusst unabhängig vom aktuellen Kameramodul aufgebaut.

## Status

**v0.5 ist ein geometrisch geprüfter Prototyp, aber noch nicht real gedruckt.**

- Alle STL-Dateien sind geschlossen/watertight und besitzen genau einen Körper.
- JCI-1-Basis und XIAO-Einsatz überschneiden sich in Montageposition nicht.
- JCI-1-Basis und XIAO-Einsatz sind im v0.4-Neigebügel bei 0 Grad und 22,1 Grad kollisionsfrei.
- Die Schutzbügel wurden aus dem offiziellen Seeed-STEP-Modell abgeleitet.
- Die endgültige Schutzbügelhöhe muss trotzdem mit dem realen Druck bestätigt werden.

Die FIRM-Passung der Hauptplatine bleibt unverändert und ist bereits praktisch bestätigt. Neu zu prüfen sind nur JCI-1 und der Schutzbügel.

## JCI-1-Schnittstelle

JCI-1 verwendet drei eindeutig angeordnete M3-Punkte. Der hintere Einzelpunkt verhindert eine um 180 Grad verdrehte Montage.

- 2 vordere Punkte: X = -15,4 / +15,4 mm, Y = +6,0 mm
- 1 hinterer Punkt: X = 0 mm, Y = -14,0 mm
- M3-Durchgang: 3,4 mm
- captive M3-Mutterntaschen in der Unterseite der Basis
- unveränderte M4-Neigeachse zum v0.4-Neigebügel

Für den aktuellen XIAO-Einsatz werden benötigt:

- 3 x M3x8-Zylinderkopf oder Linsenkopf
- 3 x M3-Sechskantmutter

## Zuerst drucken und prüfen

1. `JoLight_JCI1_tilt_base_v0.5.stl`
2. `JoLight_XIAO_insert_v0.5_FIRM_0.55.stl`
3. **nur zuerst** `JoLight_OV3660_module_guard_v0.5_SAFE_1.0.stl`

Schiene und Neigebügel müssen nicht erneut gedruckt werden, wenn die v0.4-Teile bereits vorhanden und fehlerfrei sind.

### Prüfung der JCI-1-Verbindung

1. Drei M3-Muttern vollständig in die Unterseite der JCI-1-Basis einsetzen.
2. XIAO-Einsatz von oben in die mittlere Öffnung setzen. Die Bodenbereiche des Einsatzes müssen bündig in die Öffnung fallen.
3. Drei M3x8-Schrauben von oben einsetzen.
4. Schrauben nur leicht anziehen. Gedruckte Teile dürfen sich nicht verziehen.
5. Der Einsatz darf nicht klappern oder seitlich wandern.

## Schutz des losen Kameramoduls

Das kleine Kameraboard darf nicht starr verspannt werden. Der Schutzbügel ist deshalb als Sicherheitskäfig mit Spiel ausgeführt:

- 9,4 x 9,4 mm freie Öffnung für den optischen Aufbau
- offene Vorderseite für das Flexkabel
- seitliche Führungen außerhalb des Kameraboards
- vier kleine Anschlagpunkte, die das Kameraboard erst bei einer Bewegung nach oben berühren
- seitliche PETG-Schnapphaken am XIAO-Einsatz

### Bügel einsetzen

1. Kamera vollständig stromlos machen und USB-C abziehen.
2. XIAO wie bisher gerade in den FIRM-Einsatz setzen: USB-C nach vorn, Linse nach oben.
3. Schutzbügel so drehen, dass die offene Seite zum Flexkabel zeigt.
4. Bügel längs über den Seitenwänden verschieben, bis die Optik mittig in der Öffnung steht.
5. Beide Seitenhaken gleichmäßig auf die Seitenwände drücken.
6. Prüfen, dass Bügel, Anschlagpunkte und Führungen keinen dauerhaften Druck auf Kameraboard, Linse oder Flexkabel ausüben.
7. Das Kameraboard vorsichtig mit minimaler Kraft anheben. Bei SAFE darf es sich ungefähr 1 mm bewegen und muss dann am Bügel gestoppt werden, bevor das Flexkabel Zug aufnimmt.

### Schutzbügelvarianten

| Datei | rechnerisches Spiel über dem Kameraboard | Verwendung |
| --- | ---: | --- |
| `...SAFE_1.0.stl` | ca. 1,0 mm | zuerst drucken; empfohlen für die erste reale Prüfung |
| `...NOMINAL_0.5.stl` | ca. 0,5 mm | nur wenn SAFE noch deutlich zu viel Bewegung erlaubt |
| `...CLOSE_0.0.stl` | nominell 0 mm | nur Mess-/Reservevariante; nicht verwenden, wenn Druck entsteht |

Sobald sich das Kameraboard, die Sense-Platine oder das Flexkabel beim Aufsetzen des Bügels bewegt, wird die Prüfung abgebrochen. In diesem Fall nur eine höhere/lockerere Variante verwenden.

## Später eine andere Kamera verwenden

Für eine neue Kamera bleiben folgende Teile erhalten:

- Montageschiene
- Schlitten/Neigebügel
- M4-Neigeachse
- JCI-1-Basis

Gewechselt wird nur der kameraspezifische Einsatz. `JoLight_JCI1_universal_camera_plate_v0.5.stl` besitzt zusätzliche Langlöcher für weiche Auflagepads, kleine Klemmblöcke oder spannungsfreie Gurte. Für eine endgültige neue Kamera ist ein passend parametrierter JCI-1-Einsatz vorzuziehen.

Nach jedem Kamerawechsel muss die reale Linsenmitte neu gemessen werden. Für die aktuelle CalBox bleibt der Sollpunkt X = 400 / Y = 60 / Z = 650 mm und die Sollneigung ungefähr 22,1 Grad nach unten.

## Druckeinstellungen

- PETG
- 0,4-mm-Düse
- 0,20-mm-Schichthöhe
- 4 Außenwände
- 30-40 Prozent Infill
- keine Skalierung
- JCI-1-Basis mit der flachen Unterseite auf das Druckbett
- XIAO-Einsatz mit den Auflagepads/Bodenflächen auf das Druckbett
- Schutzbügel umgedreht mit der großen ebenen Oberseite auf das Druckbett
- nach Möglichkeit ohne Support

## Enthaltene Dateien

- `JoLight_JCI1_tilt_base_v0.5.stl` und `.step`
- `JoLight_XIAO_insert_v0.5_FIRM_0.55.stl`
- drei OV3660-Schutzbügel als STL und STEP
- `JoLight_JCI1_universal_camera_plate_v0.5.stl` und `.step`
- kompatible Schiene, Neigebügel und Antennenclip
- FIRM-Passungstest
- `mesh_audit_v0.5.json`
- offene CadQuery/Python-Quelle `create_jolight_v05_modular.py`
- 3D-Vorschaubilder

Quelle der mechanischen Kameraabmessungen: offizielles Seeed Studio XIAO ESP32S3 Sense 3D-Modell. Konstruktion und Quelltext: CC0 / Public Domain.
