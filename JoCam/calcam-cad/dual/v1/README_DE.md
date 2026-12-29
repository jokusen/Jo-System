# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight CalCam – Gehäuse + Dual-Cam-Halter

Stand: 2026-09-09

## Was gedruckt wird

Die **neue XIAO Vision AI Camera bekommt kein neues Gehäuse**. Laut OpenELAB/Seeed wird sie bereits mit einem eigenen 3D-gedruckten Gehäuse geliefert. Für sie wird nur der gemeinsame Halter verwendet.

Gedruckt werden:

1. `calcam_body.stl` / `.3mf` – Gehäuse-Unterteil für die alte Referenz-CalCam
2. `calcam_lid.stl` / `.3mf` – Deckel für die alte Referenz-CalCam
3. `calcam_dual_base.stl` / `.3mf` – gemeinsame Grundplatte für alte + neue Kamera nebeneinander
4. `calcam_print_plate.3mf` – alle drei Druckteile gemeinsam auf einer Druckplatte angeordnet

Die Quelldatei `calcam_dual_case.scad` ist parametrisch und kann später leicht angepasst werden.

## Verifizierte Ausgangsmaße

### Alte CalCam

Seeed XIAO ESP32-S3 Sense mit Expansion Board:

- 21.0 × 17.8 × 15.0 mm
- OV5640 ist laut Seeed vollständig kompatibel

OV5640-Modul (Seeed 114993115, Herstellerzeichnung):

- Kamerakopf ungefähr 8.5 × 8.5 mm
- Objektiv-/Frontbereich ungefähr 7.4 mm
- FPC-Länge in der Zeichnung ungefähr 70.5 mm

Mitgelieferte/angebotene Kühlkörper laut Händlerangabe:

- Kamera: 7 × 6 × 7 mm
- XIAO: 14 × 14 × 7 mm

### Neue XIAO Vision AI Camera

OpenELAB und Seeed geben für das mitgelieferte 3D-Gehäuse an:

- 31 × 49 × 32 mm
- 3D-gedrucktes Gehäuse
- OpenELAB kennzeichnet die aktuelle Ausführung als Early Build

Darum ist die gemeinsame Grundplatte **nicht als Presspassung** ausgeführt, sondern mit großzügigen Eckanschlägen.

## Konstruktionsmaße

### Alte Referenz-CalCam

Außenmaß mit Deckel:

- **31 × 49 × 32 mm**

Damit entspricht die äußere Nennhülle der neuen Vision-AI-Kamera.

Wichtige Freiräume:

- Innenhöhe unter Deckel: ca. 26.8 mm
- XIAO-Sense-Stack + 7-mm-Kühlkörper: ca. 22 mm
- Resthöhe: ca. **4.8 mm**
- Board-Führung innen: 18.6 mm für ein 17.8-mm-Board = **0.4 mm pro Seite**
- OV5640-Aufnahmetasche: 9.6 mm für ca. 8.5 mm Modul = **0.55 mm pro Seite**
- Objektivöffnung: 9.0 mm für ca. 7.4 mm Frontbereich

Der Deckel hat Lüftungsschlitze über dem XIAO/Kühlkörper. Das Gehäuse hat zusätzliche seitliche Schlitze sowie einen kleinen Kabel-/Antennenausgang.

### Dual-Cam-Grundplatte

- Außen: 76 × 57 mm
- Nennaufnahme je Kamera: 32.2 × 50.2 mm
- gegenüber 31 × 49 mm Gehäuse-Nennmaß: **0.6 mm Luft pro Seite**
- niedrige Eckanschläge, keine enge Presspassung
- 4 × 4.5-mm-Bohrung zur Befestigung der Grundplatte
- optionale Schlitze für ca. 10-mm-Klettband/Kabelband

Die optischen Achsen werden mechanisch nur grob auf gleiche Höhe gebracht. Die exakte Abbildung beider Kameras wird später über die geplante Dual-Cam-Kalibrierung/Homographie abgeglichen.

## Druckempfehlung

Für den vorhandenen Einsatz:

- Material: **PETG**
- Schichthöhe: **0.20 mm**
- Wände: **4**
- Infill: **30–40 %**
- Stützmaterial: **nicht erforderlich**
- normale Druckausrichtung beibehalten

`calcam_print_plate.3mf` enthält alle drei Teile bereits flach angeordnet und passt mit ca. 115 × 104 mm auf eine übliche 220 × 220 mm Druckplatte.

## Benötigte Kleinteile

- 4 × M2.5 × 8 mm bis M2.5 × 10 mm selbstschneidende Schrauben für den Deckel
- dünnes doppelseitiges Klebeband/Elektronik-Klebepad zur sicheren Fixierung des XIAO-Stacks im Boden
- dünnes doppelseitiges Klebeband für den OV5640-Kamerakopf in der Fronttasche, falls das Modul nicht bereits passend haftet
- optional ein schmales Klettband/Kabelband für die Dual-Grundplatte, falls die Kameras transportiert werden

Keine Messing-Gewindeeinsätze sind nötig.

## Montage alte CalCam

1. OV5640-Kamerakopf von innen in die Fronttasche setzen. Das Objektiv muss frei in der 9-mm-Öffnung sitzen.
2. Kameramodul mit dünnem Klebepad sichern. Nicht auf Objektiv/Fokusmechanik drücken.
3. FPC mit weichem Bogen nach hinten führen; nicht scharf knicken.
4. XIAO ESP32-S3 Sense in die hintere Führung legen, USB-C zeigt zur großen Öffnung auf der Rückseite.
5. XIAO- und Kamera-Kühlkörper montieren; der konstruierte Höhenraum berücksichtigt beide 7-mm-Kühlkörper.
6. Falls die externe WLAN-Antenne benutzt wird, Koaxleitung durch die seitliche Öffnung führen, ohne am U.FL-Stecker zu ziehen.
7. XIAO-Stack mit dünnem Klebepad gegen Verrutschen sichern.
8. Deckel mit 4 × M2.5 befestigen.
9. Alte CalCam links und die neue Vision-AI-Kamera mit ihrem **mitgelieferten Originalgehäuse** rechts auf die Dual-Grundplatte setzen.

## Vor dem Dauerbetrieb

Nach dem ersten Druck bitte einmal real prüfen:

- Objektiv berührt die Frontöffnung nirgends
- Autofokusmechanik des OV5640 kann frei arbeiten
- FPC wird nicht gequetscht
- USB-C lässt sich ohne Hebelspannung einstecken
- U.FL/Antennenkabel steht nicht unter Zug
- Kühlkörper berühren den Deckel nicht
- neue Vision-AI-Kamera sitzt zwischen den Eckanschlägen ohne Verspannung

Wenn die Early-Build-Ausführung der neuen Kamera real mehr als 32.2 × 50.2 mm Grundfläche hat, die Grundplatte bitte **nicht hineinzwängen**. Dann anhand der real gemessenen Maße die zwei Parameter in der SCAD-Datei anpassen oder mir die Messwerte geben.

## Mesh-Prüfung

Die erzeugten STL-Dateien wurden nach dem Export geprüft:

- `calcam_body.stl`: wasserdicht/manifold
- `calcam_lid.stl`: wasserdicht/manifold
- `calcam_dual_base.stl`: wasserdicht/manifold
- kombinierte Druckplatte: drei getrennte, jeweils wasserdichte/manifold Körper

