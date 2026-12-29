# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight CalCam – Gehäuse + Dual-Cam-Halter v3

Stand: 2026-09-09

## Bitte nur v3 drucken

Die älteren v1/v2-Dateien sind **überholt**. Beim erneuten Hersteller- und Geometrieabgleich wurden zwei Punkte korrigiert:

1. Die neue **XIAO Vision AI Camera** besitzt ein originales **falt-/schwenkbares 3D-Druckgehäuse**. Sie bekommt deshalb **kein neues Gehäuse und keine enge Formaufnahme**. Sie steht auf der offenen rechten Fläche der gemeinsamen Grundplatte.
2. Beim OV5640 sitzt Autofokus/VCM fast über die komplette 8,5-mm-Kamerakopfbreite. Deshalb wird das OV5640 in v3 **nicht mehr von der Frontöffnung gehalten**. Es klebt/liegt auf einer eigenen inneren Montageplatte hinter der Front; die Frontöffnung ist mit 11 mm bewusst großzügig und belastet den Autofokus nicht.

## Dateien

- `calcam_body_v3.stl/.3mf` – Gehäuse-Unterteil für die alte Referenz-CalCam
- `calcam_lid_v3.stl/.3mf` – Deckel
- `calcam_dual_base_v3.stl/.3mf` – offene Dual-Cam-Grundplatte
- `calcam_print_plate_v3.stl/.3mf` – alle drei Druckteile auf einer Platte
- `calcam_dual_case_v3.scad` – parametrisierbare OpenSCAD-Quelle
- `assembly_preview_v3.png` – Aufbauvorschau
- `body_preview_v3.png` – Innenansicht
- `VALIDATION_v3.txt` – rechnerische und Mesh-Prüfung
- `SHA256SUMS_v3.txt` – Prüfsummen

## Herstellerbasis

### Alte Referenz-CalCam

Seeed Studio XIAO ESP32-S3 Sense mit Expansion Board: **21 × 17,8 × 15 mm** veröffentlichtes Hüllmaß. Der Seeed-OV5640 (`114993115`) ist ausdrücklich für den XIAO ESP32-S3 Sense vorgesehen.

Die OV5640-Modulzeichnung nennt:

- Kamerakopf: **8,5 ±0,2 mm**
- Modul-Gesamthöhe: **5,4 ±0,2 mm**
- FPC-Länge: **70,5 ±0,2 mm**
- Autofokus/VCM vorhanden

### Neue Vision-AI-CalCam

Die XIAO Vision AI Camera wird als fertiges Gerät mit eigenem **faltbaren PLA-Gehäuse** verkauft. Die veröffentlichten ca. **31 × 49 × 32 mm** werden in diesem Entwurf nur als Platzbedarf verwendet – **nicht** als starre Passform.

## Referenz-CalCam-Gehäuse v3

Außenmaß: **36 × 54 × 34 mm**.

### OV5640-Montage

Das Kameramodul wird an die **innere senkrechte Montageplatte** hinter der Front gesetzt. Das Modul soll mit seinem vorhandenen geeigneten Klebepad bzw. dünnem Elektronik-Doppelklebeband auf der Platte gehalten werden.

- Montageplatte: 14 mm breit
- Kamera mittig zum 11-mm-Frontloch
- worst-case 5,6 mm Modultiefe berücksichtigt
- nominal ca. **0,4 mm Abstand** zwischen Modulfront und innerer Gehäusefront
- 11-mm-Frontöffnung lässt den Autofokus/VCM frei
- obere 7-mm-FPC-Aussparung: Kamera bei Bedarf so drehen, dass das FPC ohne engen Knick nach oben/hinten läuft

**Wichtig:** Das FPC nicht auf Zug setzen und nicht unter dem Deckel einklemmen.

### XIAO / Kühlung

Der große Kühlkörper ist nach unten vorgesehen. Der Board-Stack liegt auf zwei Randauflagen:

- Auflagenoberkante: 10,4 mm über Außenboden
- nominaler 7-mm-Kühlkörper darunter → ca. 1,0 mm Bodenluft
- Bodenlüftungen unter dem Kühlkörper
- XIAO/Sense-Hüllhöhe 15 mm über den Auflagen → ca. 5,6 mm Luft bis zur Body-Oberkante
- seitliche + Deckellüftungen

Seeed zeigt mehrere Kühlkörpervarianten. **Vor dem Festschrauben trocken einsetzen.** Wenn dein tatsächlich montierter Kühlkörper breiter/höher ist, nicht drücken, sondern die SCAD-Parameter anpassen.

### USB-C / Antenne

Der USB-C-Zugang ist jetzt absichtlich **nach oben offen**. Das hat zwei Vorteile:

- kein 16-mm-Brückendruck → keine Supports nötig
- wir müssen die genaue USB-C-Z-Höhe im 15-mm-Stack nicht erraten

Der Deckel hat an gleicher Stelle eine Kabelaussparung. Seitlich hinten bleibt eine Nut für das U.FL-/Antennenkabel.

## Dual-Cam-Grundplatte

Außenmaß: **92 × 62 × 3 mm**.

- links: Referenz-CalCam im neuen v3-Gehäuse
- rechts: Vision AI Camera **im Originalgehäuse**
- keine harten Seitenwände oder Eckanschläge um die Vision-AI-Kamera
- 4 × 4,5-mm-Durchgangsbohrungen zur Rig-Montage
- optionale Klett-/Kabelbandschlitze

Beim ersten Aufbau die neue Kamera am besten mit dünnem, wieder lösbarem Klett/Dual-Lock sichern. Den optionalen Strap erst verwenden, wenn am gelieferten Early-Build-Gehäuse geprüft ist, dass Gelenk und USB-C frei bleiben.

Die optischen Achsen müssen mechanisch nicht perfekt deckungsgleich sein. Dafür ist der geplante Dual-Cam-Kalibrier-/Homographie-Schritt vorgesehen. Die Fronten nur ungefähr parallel ausrichten und danach nicht mehr relativ zueinander bewegen.

## Druckempfehlung

- PETG
- 0,20 mm Schichthöhe
- 4 Wände
- 30–40 % Infill
- Body offen nach oben
- Deckel flach
- Grundplatte flach
- **keine Supports vorgesehen**

Die gemeinsame Druckplatte ist ca. **136 × 114 mm** und passt auf ein übliches 220 × 220-mm-Bett.

## Schrauben

- 4 × M2.5 × 8–10 mm selbstschneidend für den Deckel
- Grundplatte nach Wunsch mit M4 bzw. passenden Schrauben durch die 4,5-mm-Bohrungen am Rig befestigen

## Pflichtprüfung nach dem ersten Druck

1. XIAO/Sense-Stack ohne Kraft auf die Randauflagen setzen.
2. Kühlkörper nach unten: Boden, Auflagen und Schraubpfosten dürfen ihn nicht berühren.
3. USB-C-Kabel einstecken und prüfen, dass Stecker/Kabel nicht am Gehäuse hebeln.
4. OV5640 zunächst **ohne Klebeband** vor die Montageplatte halten; Autofokus/Linse muss mittig und berührungsfrei im 11-mm-Fenster stehen.
5. FPC locker zur Sense-Platine führen; kein scharfer Knick.
6. Deckel lose auflegen; nichts darf gequetscht werden.
7. Vision AI Camera rechts aufstellen und den kompletten Falt-/Schwenkbereich prüfen.
8. Erst danach Kamera-Pad/Klett/Strap endgültig setzen.

Das ist ein **vor Hardware-Messung bestmöglich geprüfter Entwurf**, aber keine seriöse Konstruktion kann die reale Early-Build-Gehäusetoleranz oder eine abweichende Kühlkörpervariante aus Fotos exakt garantieren. Deshalb bleibt der erste Trockenfit Pflicht.
