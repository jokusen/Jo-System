# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight-Kamerahalter v0.4

Für Seeed Studio XIAO ESP32-S3 Sense mit OV3660-Kameramodul in der JoLight-CalBox.

## Status dieser Version

Die Konstruktion wurde nach den Fotos und dem realen Druck der v0.3-Variante **STANDARD 0,45 mm** erneut vollständig kontrolliert. Der STANDARD-Test sitzt sicher, darf laut Praxisergebnis aber noch etwas strammer werden.

Die v0.4 ist geometrisch und als STL-Mesh geprüft. Ihre neue 0,55-mm-Passung ist noch nicht real gedruckt. Deshalb zuerst nur den kleinen FIRM-Test drucken und erst danach die vollständige Aufnahme.

## Wichtigste Korrekturen gegenüber v0.3

- empfohlene Klemmung von 0,45 auf **0,55 mm je Seite** erhöht;
- rechteckige Haltenoppen durch Haltenoppen mit flacher Kontaktzone und Ein-/Ausführschräge ersetzt;
- obere Innenkanten angefast, damit die Platinenkante nicht an einer scharfen Druckkante hängen bleibt;
- dünne Außenseite der Federführung um 0,40 mm verstärkt, ohne die Kameramitte oder Neigeachse zu verschieben;
- Montageschiene von 34 auf **42 mm** verbreitert;
- Senkungen der vier Schienenbohrungen richtig herum ausgeführt und weiter vom Schwalbenschwanz entfernt;
- Schlitten auf **46 mm** verbreitert und an die neue Schiene angepasst;
- Montagevorschau korrigiert: Schiene und Schlitten besitzen dieselbe Z-Basis und werden nicht um 10 mm voneinander getrennt dargestellt;
- falsche Schraubenangabe der Neigeachse korrigiert: benötigt wird **eine durchgehende M4×60**, nicht zwei M4×25.

Die offene Skelettbauweise bleibt erhalten. USB-C, BOOT/RESET, Antennenkabel und Belüftung bleiben zugänglich. Das OV3660-Modul und sein Flexkabel werden weiterhin nicht starr geklemmt.

## 1. Zuerst drucken

`JoLight_retention_test_v0.4_FIRM_0.55.stl`

Nominale Innenbreite der Aufnahme: 18,60 mm. Im Bereich der beiden Haltenoppen verbleiben 17,50 mm. Gegenüber dem 17,80-mm-XIAO-Paket ergibt das zusammen 0,30 mm elastische Vorspannung beziehungsweise ungefähr 0,15 mm Federweg je Seite.

Nur falls FIRM mit demselben Drucker und Material noch zu locker ist:

`JoLight_retention_test_v0.4_EXTRA_0.65.stl`

EXTRA lässt im Haltebereich 17,30 mm frei und erzeugt nominal ungefähr 0,25 mm Federweg je Seite. EXTRA darf nicht verwendet werden, wenn sich eine Platine sichtbar biegt oder das Modul nur mit Gewalt eingesetzt werden kann.

## 2. Passung entscheiden

| Ergebnis des kleinen Tests | Danach verwenden |
| --- | --- |
| FIRM lässt sich kontrolliert einsetzen, klappert nicht und hält Kopfüber-/Klopftest | `JoLight_cradle_v0.4.stl` oder `JoLight_cradle_v0.4_FIRM_0.55.stl` |
| FIRM ist noch zu locker, EXTRA besteht den Test | `JoLight_cradle_v0.4_EXTRA_0.65.stl` |
| Platine biegt sich, Druckstellen entstehen oder Ausbau nur mit Gewalt möglich | Nicht weiterverwenden; Test abbrechen |

`JoLight_cradle_v0.4.stl` und `JoLight_cradle_v0.4_FIRM_0.55.stl` sind identisch.

## 3. Enthaltene Druckdateien

- `JoLight_retention_test_v0.4_FIRM_0.55.stl` – empfohlener kleiner Passungstest;
- `JoLight_retention_test_v0.4_EXTRA_0.65.stl` – strammere Reserve;
- `JoLight_cradle_v0.4.stl` – empfohlene Endaufnahme, identisch mit FIRM;
- `JoLight_cradle_v0.4_FIRM_0.55.stl` – eindeutig benannte FIRM-Endaufnahme;
- `JoLight_cradle_v0.4_EXTRA_0.65.stl` – Endaufnahme nur nach bestandenem EXTRA-Test;
- `JoLight_yoke_slider_v0.4.stl` – verbreiterter Schlitten mit Neigebügel;
- `JoLight_rail_v0.4.stl` – 200 × 42 mm Montageschiene mit korrigierten Senkungen;
- `JoLight_antenna_clip_v0.4.stl` – separater Antennenclip;
- `JoLight_XIAO_ESP32S3_Sense_Camera_Mount_v0.4.scad` – editierbare OpenSCAD-Quelle;
- `mesh_audit_v0.4.json` – Ergebnis der erneuten Mesh-Prüfung.

## 4. Druckeinstellungen

### Retention-Test

- PETG;
- 0,4-mm-Düse;
- 0,20-mm-Schichthöhe;
- 3–4 Außenwände;
- 20–30 % Infill;
- Bodenfläche des Tests flach auf das Druckbett;
- kein Support.

### Endgültige Bauteile

- PETG;
- 0,4-mm-Düse;
- 0,20-mm-Schichthöhe;
- 4 Außenwände;
- 30–40 % Infill;
- Cradle mit der Bodenfläche des Board-Pockets auf das Druckbett;
- Schiene flach auf das Druckbett;
- Yoke/Slider mit der Schlittenunterseite auf das Druckbett;
- Antennenclip flach auf das Druckbett;
- nach Möglichkeit ohne Support drucken.

Keine STL-Datei im Slicer skalieren. Eine Skalierung verändert die geprüfte Passung.

## 5. Passung sicher prüfen

1. Kamera stromlos machen und USB-C abziehen.
2. Sichtbare Fäden oder Grate im Passungstest vorsichtig entfernen. Die Haltenoppen nicht abschleifen.
3. Modul gerade von oben einsetzen. Nicht verkanten und nicht auf Linse, Flexkabel oder Antennenstecker drücken.
4. Stoppen, sobald sich eine Platine sichtbar biegt.
5. Leicht am Modul wackeln. Es darf nicht klappern.
6. Halter über einer weichen Unterlage um 180° drehen und zehn Sekunden kopfüber halten.
7. Zweimal leicht mit einem Finger gegen den Testhalter klopfen. Das Modul darf nicht herausfallen.
8. Modul gerade und mit kontrolliertem Zug wieder herausnehmen.

## 6. Benötigte Schrauben

- 1 × M4 × 60 mm für die durchgehende Neigeachse;
- 2 × M4-Unterlegscheibe;
- 1 × selbstsichernde M4-Mutter;
- 1 × M4 × 20 mm für die Schlittenklemmung;
- 1 × M4-Sechskantmutter für die Muttertasche des Schlittens;
- 4 × Senkkopf-Holzschraube 4 × 25 mm für die vorhandene 25-mm-OSB-Decke.

Die 4×25-mm-Holzschrauben dringen nach Abzug der 4-mm-Schienenbasis ungefähr 21 mm in die OSB-Platte ein und stehen außen nicht über. Keine 35-mm-Schrauben in eine 25-mm-Platte einsetzen.

## 7. Zusammenbau

1. M4-Mutter in die sechseckige Tasche des Schlittens einsetzen.
2. Schlitten von einem Ende auf die Schiene schieben. Er muss ohne Gewalt laufen.
3. M4×20-Klemmschraube nur so weit anziehen, dass der Schlitten nicht mehr wandert. Die Schiene nicht verformen.
4. Cradle zwischen die beiden Bügelarme setzen.
5. M4×60 mit je einer Unterlegscheibe außen durch Bügel und Cradle führen und mit der selbstsichernden Mutter sichern.
6. Kameraachse auf ungefähr 22,1° nach unten einstellen und die Mutter nur so weit anziehen, dass die Neigung sicher gehalten wird.
7. USB-C und Antennenkabel mit einer sanften Zugentlastung führen. Das U.FL-Antennenkabel nicht knicken.

Für die CalBox v2.0 bleibt die Sollposition der Linse X=400 / Y=60 / Z=650 mm; Zielpunkt ist X=400 / Y=800 / Z=350 mm. Nach der Montage ist die tatsächliche Linsenmitte zu messen, nicht die Außenkante des Halters.

## 8. Zusätzliche Sicherung

Die Endaufnahme besitzt seitliche Schlitze für einen sehr kleinen Kabelbinder als Transportsicherung. Dieser darf weder Flexkabel noch Bauteile überqueren und wird nur locker angelegt. Für einen dauerhaft über Kopf montierten Prototyp ist eine unabhängige, spannungsfreie Sekundärsicherung sinnvoll, bis die v0.4-Passung real bestätigt ist.

## 9. Technische Prüfung

Alle acht STL-Dateien wurden nach der Erzeugung erneut eingelesen. Jede Datei ist geschlossen/watertight, besitzt genau einen zusammenhängenden Körper und ein gültiges Volumen. Schiene und Schlitten überschneiden sich in Montageposition nicht. Cradle und Neigebügel sind sowohl bei 0° als auch bei 22,1° kollisionsfrei.

Lizenz der Konstruktion und OpenSCAD-Quelle: CC0 / Public Domain.
