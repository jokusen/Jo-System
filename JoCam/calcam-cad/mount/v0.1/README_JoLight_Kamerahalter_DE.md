# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight Kamerahalter – XIAO ESP32-S3 Sense + OV3660

**Version 0.1 – erster druckbarer Prototyp für die JoLight-Testbox**

Die Konstruktion ist bewusst **offen** ausgeführt: USB-C, BOOT/RESET, Antennenkabel und Kühlkörper bleiben erreichbar, und die Elektronik bekommt Luft. Die Kameraeinheit sitzt in einem neigbaren Bügel; der gesamte Bügel kann auf einer 200-mm-Dovetail-Schiene verschoben und geklemmt werden.

## Konstruktionsbasis

- Seeed Studio XIAO ESP32-S3 Sense, komplett mit Erweiterungsplatine: **21 × 17,8 × 15 mm**.
- OV3660 optische Einheit laut Modulzeichnung: Linsenbasis **8 × 8 mm**, optische Bautiefe ca. **5,3 mm**.
- Die Konstruktion verwendet bewusst etwas Spiel, damit keine Bauteile gequetscht werden.

## Enthaltene Dateien

- `JoLight_fit_test.stl` – **zuerst drucken**; prüft nur den Sitz der XIAO-Sense-Einheit.
- `JoLight_cradle.stl` – offene Aufnahme für XIAO + Sense-Board.
- `JoLight_lens_clip.stl` – kleine, verschiebbare Aufnahme für die 8-mm-OV3660-Linseneinheit.
- `JoLight_yoke_slider.stl` – Neigebügel + Schlitten für die Schiene.
- `JoLight_rail.stl` – 200-mm-Schiene zur Montage an der OSB-Testbox.
- `JoLight_antenna_clip.stl` – universeller Halter für die flache WLAN-Antenne / Kabelbinder.
- `JoLight_assembly_preview.stl` – nur zur Ansicht, **nicht als ein Teil drucken**.
- `JoLight_XIAO_ESP32S3_Sense_Camera_Mount.scad` – vollständig parametrisierbare OpenSCAD-Quelldatei.
- `JoLight_mount_preview.png` – Vorschau der Konstruktion.

## Benötigte Schrauben

- 2 × M4 × 25 mm für die Neigeachse
- 2 × M4 Unterlegscheiben
- 2 × M4 selbstsichernde Muttern
- 1 × M4 × 20 mm für die Schienenklemmung
- 1 × M4 Sechskantmutter für den Klemmmechanismus
- 2 × M3 × 10 mm für die Linsenhalterung
- 2 × M3 Muttern
- 4 × Holzschrauben ca. 4–4,5 × 25–35 mm zur Befestigung der Schiene an OSB
- optional kleine Kabelbinder für die Antenne

## Druckempfehlung

- **Material:** PETG empfohlen. PLA geht für einen kurzen Prototyp, ist für den dauerhaften Kamerabetrieb wegen der Wärme aber nicht meine erste Wahl.
- Düse: 0,4 mm
- Schichthöhe: 0,20 mm
- Außenwände: 4
- Infill: 30–40 %
- Stützmaterial: normalerweise nicht nötig; beim `yoke_slider` je nach Slicer eventuell nur „vom Druckbett“.

## Reihenfolge

1. `JoLight_fit_test.stl` drucken.
2. Strom und USB von der Kamera trennen.
3. XIAO-Sense-Einheit vorsichtig in den Fit-Test schieben. Sie soll sicher sitzen, aber **nicht geklemmt oder gebogen** werden.
4. Erst wenn der Sitz passt, `cradle`, `yoke_slider`, `rail` und `lens_clip` drucken.
5. Schiene an der Testbox befestigen.
6. Yoke-Schlitten auf die Dovetail-Schiene schieben und M4-Klemmschraube einsetzen.
7. Cradle mit zwei M4-Schrauben im Neigebügel befestigen. Nur so fest anziehen, dass die Kamera nach dem Einstellen nicht absackt.
8. XIAO-Sense-Einheit von oben in die offene Aufnahme schieben. USB-C und Taster müssen frei bleiben.
9. OV3660-Linse in den `lens_clip` setzen. **Nicht auf die Linse und nicht auf das FPC drücken.** Die beiden M3-Schrauben erlauben vertikales Verschieben des Clips.
10. WLAN-Antenne außerhalb der Elektronikaufnahme befestigen.
11. Erst danach USB anschließen und den Stream prüfen.

## Einstellbereiche

- Schienenlänge: 200 mm
- nutzbarer Längsverstellweg: ungefähr 140–150 mm
- Neigung: konstruktiv etwa ±45° bis ±55°, abhängig von Kabel- und Antennenführung
- Linsenhalter: ca. 10 mm vertikal verschiebbar

## Wichtig vor dem endgültigen Einbau

Dies ist **Version 0.1**, basierend auf den veröffentlichten Seeed-Abmessungen und deinen Fotos. Wir haben den Druck noch nicht real an deinem konkreten Exemplar getestet. Deshalb ist der Fit-Test absichtlich enthalten. Beim ersten Einsetzen niemals Gewalt anwenden.

Wenn der Fit-Test zu stramm oder zu locker ist, muss nicht die ganze Konstruktion neu gemacht werden: In der `.scad`-Datei können `clearance`, `inner_w` und weitere Maße angepasst werden.

Nach der mechanischen Montage folgt erst die eigentliche optische Kalibrierung der Kamera in der JoLight-Testbox.
