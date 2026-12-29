# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight Kamerahalter v0.3 – XIAO ESP32-S3 Sense + OV3660

**Version 0.3 – angepasst nach dem realen Fit-Test am vorhandenen Kameramodul**

## Was sich gegenüber v0.2 geändert hat

Die Fotos des real gedruckten v0.2-Fit-Tests zeigen: Die Grundbreite und die Führung passen, das Modul hält aber kopfüber nur gerade so. Deshalb wurde v0.3 nicht einfach enger gemacht. Stattdessen bekommt die Aufnahme zwei **elastische PETG-Federzungen**, die nur leicht gegen die unkritischen seitlichen PCB-Kanten drücken.

Zusätzlich wurde die endgültige Aufnahme als **offener Skelett-Halter** ausgeführt:

- keine geschlossene Rückwand hinter der Elektronik,
- USB-C bleibt frei,
- BOOT/RESET bleiben zugänglich,
- Antennenkabel und Kameraflex werden nicht festgeklemmt,
- das OV3660-Kameramodul wird **nicht separat geklemmt**, damit das FPC nicht belastet wird,
- zwei optionale Sicherheitsschlitze ermöglichen bei Bedarf einen sehr kleinen Kabelbinder als zusätzliche Transportsicherung.

Die bewährte Innenbreite des v0.2-Fit-Tests wurde beibehalten: **18,6 mm** für das 17,8-mm-XIAO/Sense-Paket.

## WICHTIG: zuerst nur den neuen Retention-Test drucken

### Empfohlener erster Test

`JoLight_retention_test_v0.3_LIGHT_0.35.stl`

Dieser Test besitzt 0,35-mm-Haltenoppen je Seite. Wegen der vorhandenen 0,4-mm-Konstruktionsluft je Seite bleibt die Klemmung bewusst sanft und wird über die Federzungen erzeugt.

**Ziel:**
- Modul soll ohne Gewalt einzuschieben sein.
- Die Platinen dürfen sich nicht sichtbar biegen.
- Kopfüber soll das Modul zuverlässig im Testhalter bleiben.
- Herausnehmen soll mit leichtem, kontrolliertem Zug möglich sein.

### Falls LIGHT noch zu locker ist

`JoLight_retention_test_v0.3_STANDARD_0.45.stl`

Diese Variante hat 0,45-mm-Noppen je Seite und ist deutlich stärker. Bitte nur verwenden, wenn LIGHT noch zu wenig hält.

## Endgültige Cradle-Dateien

- `JoLight_cradle_v0.3_LIGHT_0.35.stl` – passend zur empfohlenen LIGHT-Testgeometrie.
- `JoLight_cradle_v0.3_STANDARD_0.45.stl` – stärkere Alternative.
- `JoLight_cradle_v0.3.stl` – identisch mit LIGHT 0.35.

Erst nach bestandenem Retention-Test den entsprechenden Cradle drucken.

## Weitere Bauteile

- `JoLight_yoke_slider_v0.3.stl` – Schlitten + Neigebügel.
- `JoLight_rail_v0.3.stl` – 200-mm-Montageschiene.
- `JoLight_antenna_clip_v0.3.stl` – Halter für die externe WLAN-Antenne.
- `JoLight_XIAO_ESP32S3_Sense_Camera_Mount_v0.3.scad` – parametrische OpenSCAD-Quelle.

## Mechanische Prüfung der Dateien

Alle exportierten STL-Dateien wurden nach dem Export erneut eingelesen und geprüft. Die Bauteile sind jeweils:

- **ein zusammenhängender Mesh-Körper**,
- **watertight / geschlossen**,
- ohne getrennte Restkörper wie bei den frühen Prototypen.

Die Prüfdaten liegen zusätzlich in `mesh_audit.json`.

## Benötigte Schrauben für die Gesamtmechanik

- 2 × M4 × 25 mm für die Neigeachse
- 2 × M4 Unterlegscheiben
- 2 × M4 selbstsichernde Muttern
- 1 × M4 × 20 mm für die Schienenklemmung
- 1 × M4 Sechskantmutter für den Klemmmechanismus
- 4 × Holzschrauben ca. 4–4,5 × 25–35 mm für die Schiene an der OSB-Testbox
- optional: sehr kleiner Kabelbinder als zusätzliche Sicherung; im normalen Betrieb soll er nicht nötig sein

## Druckempfehlung

### Retention-Test

- PETG
- 0,4-mm-Düse
- 0,20-mm-Schichthöhe
- 3–4 Außenwände
- 20–30 % Infill ausreichend
- möglichst ohne Support

### Endgültige Halterung

- PETG
- 0,4-mm-Düse
- 0,20-mm-Schichthöhe
- 4 Außenwände
- 30–40 % Infill
- Schiene flach auf das Druckbett
- Cradle so orientieren, dass die Bodenfläche des Board-Pockets auf dem Druckbett liegt

## Prüfung nach dem Druck

1. Kamera stromlos machen und USB abziehen.
2. Modul langsam von oben in den Retention-Test einsetzen.
3. Nicht drücken, wenn sichtbare Platinenverformung entsteht.
4. Leicht am Modul wackeln: Es darf nicht klappern.
5. Halter um 180° drehen und einige Sekunden kopfüber halten.
6. Leicht mit einem Finger gegen den Halter klopfen. Das Modul darf nicht herausfallen.
7. Anschließend Modul wieder vorsichtig herausziehen.

Wenn LIGHT diese Prüfung besteht, ist `JoLight_cradle_v0.3_LIGHT_0.35.stl` die bevorzugte Endversion.

## Konstruktionshinweis

Die Kamera selbst wird bewusst **nicht** von einem zusätzlichen Lens-Clip gehalten. Auf den realen Fotos ist zu sehen, dass der OV3660-Kamerakopf über sein Flexkabel mit der Sense-Platine verbunden ist. Ein zusätzlicher starrer Linsenhalter könnte das Flexkabel verspannen. Die v0.3 hält deshalb ausschließlich das XIAO/Sense-Paket reproduzierbar fest; die Kamera bleibt mechanisch unbelastet.
