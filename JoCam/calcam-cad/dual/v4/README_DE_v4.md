# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight CalCam Dual-Cam Mechanik v4

## Zweck

v4 ist die überarbeitete mechanische Basis für zwei Kameras nebeneinander:

- links: Referenz-CalCam mit XIAO ESP32-S3 Sense + OV5640 im selbst gedruckten Gehäuse,
- rechts: XIAO Vision AI Camera im **originalen faltbaren Seeed-Gehäuse**.

Die neue Vision-AI-Kamera bekommt **kein zweites Gehäuse**. Ihr Originalgehäuse bleibt vollständig funktionsfähig und faltbar.

## Wichtige Änderung gegenüber v3

Die Grundplatte wurde nach erneutem Abgleich mit den aktuellen Herstellerunterlagen neu konstruiert.

Seeed veröffentlicht für das Grove Vision AI V2 Kit ein offizielles STEP-Modell:

https://files.seeedstudio.com/wiki/grove-vision-ai-v2/grove_vision_ai_v2_kit_case.stp

OpenELAB/Seeed geben für die komplette XIAO Vision AI Camera 31 × 49 × 32 mm an und beschreiben das Gehäuse als 3D-gedruckten faltbaren Halter.

Die Ausführungsumgebung konnte die binäre STEP-Datei vom Seeed-Dateiserver nicht direkt in den CAD-Prozess importieren. Deshalb behauptet v4 ausdrücklich **keine vermeintlich exakte Negativform** des Originalgehäuses. Stattdessen ist die Aufnahme absichtlich formunabhängig und verwendet nur die veröffentlichte 31 × 49-mm-Grundfläche als Referenz.

Das ist für das Early-Build-Gehäuse robuster als eine enge Presspassung.

## Dual-Cam-Grundplatte v4

- Außenmaß: 96 × 68 mm
- Plattenstärke: 3,0 mm
- maximale Höhe inklusive Locator: 4,5 mm
- 4 universelle Befestigungsbohrungen Ø 4,5 mm
- Referenz-CalCam: 36 × 54 mm, vier niedrige Locator-Ecken
- Vision AI Camera: nominell 31 × 49 mm, **nur zwei niedrige hintere Locator-Ecken**
- Vision-AI-Vorderseite bleibt vollständig offen; Scharnier/Kameraklappe kann frei schwenken
- 0,8 mm nomineller Abstand der hinteren Locator zur veröffentlichten Vision-AI-Grundfläche
- keine Klemmung, keine Schnapphaken, kein Riemen über Kamera oder Lüftungsöffnungen
- für dauerhaftere Fixierung optional ein kleines Stück 3M Dual Lock / dünnes Klettband unter dem Gehäuse verwenden

Beide Kamerapositionen haben dieselbe nominelle vordere Referenzlinie. Die optischen Zentren liegen ungefähr 46,5 mm auseinander. Die endgültige Bildregistrierung erfolgt ohnehin per Dual-Cam-Kalibrierung/Homographie.

## Referenz-CalCam-Gehäuse

Unverändert aus dem mechanisch geprüften v3-Grundkonzept:

- XIAO ESP32-S3 Sense + Expansion Board
- OV5640 mit Autofokus
- Kameramodul wird an einer inneren Montagewand gehalten, nicht am Objektiv geklemmt
- 11-mm-Frontöffnung für den OV5640-Kopf
- USB-C-Serviceöffnung nach hinten/oben
- Antennen-/Koax-Serviceausschnitt
- seitliche und Boden-Lüftung
- Platz für den vorgesehenen Kühlkörper
- Deckel mit vier M2.5-Schraubpositionen

## Druckempfehlung

- Material: PETG
- Layer: 0,20 mm
- 4 Wände
- 30–40 % Infill
- Supports: normalerweise nicht nötig
- Unterteil, Deckel und Grundplatte jeweils flach auf das Druckbett

## Erste reale Montage

1. Referenz-CalCam trocken einsetzen, nichts verkleben.
2. OV5640-Fokus-/Kamerakopf muss sich mechanisch frei verhalten.
3. USB-C-Stecker testweise einstecken, Deckel lose auflegen.
4. Neue Vision-AI-Kamera auf die rechte Position setzen.
5. Gehäuse an die beiden hinteren Locator anlegen; vorne muss komplett frei bleiben.
6. Vision-AI-Kameraklappe über den gesamten Schwenkbereich bewegen.
7. Prüfen, dass kein Locator, Befestigungsschraube oder Kabel das Gelenk berührt.
8. Erst danach bei Bedarf Dual-Lock/Klett unter dem Gehäuse anbringen.
9. Dual-Cam-Geometrie neu kalibrieren, wenn eine Kamera später versetzt wird.

## Dateien

- `calcam_body_v4.stl/.3mf`
- `calcam_lid_v4.stl/.3mf`
- `calcam_dual_base_v4.stl/.3mf`
- `calcam_print_plate_v4.stl/.3mf`
- `calcam_dual_case_v4.scad` – parametrisierbare Quelle
- `assembly_iso_v4.png`, `dual_base_iso_v4.png`, `body_iso_v4.png`
- `VALIDATION_v4.txt`
- `SOURCE_LINKS_v4.txt`
- `SHA256SUMS_v4.txt`

## Noch nicht physisch bestätigt

Die finalen Realmaße des tatsächlich gelieferten Early-Build-Gehäuses können durch 3D-Drucktoleranzen leicht abweichen. v4 vermeidet deshalb kritische Presspassungen. Die endgültige mechanische Freigabe erfolgt nach Trockenmontage der realen Kamera.
