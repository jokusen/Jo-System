# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight Kamerahalter v0.2 – XIAO ESP32-S3 Sense + OV3660

## Wichtiger Hinweis
**Die alten v0.1-STL-Dateien bitte nicht drucken.** Bei einer vollständigen Mesh- und Geometrieprüfung wurden mehrere Konstruktionsfehler gefunden. Version 0.2 behebt diese Punkte.

## Was bei v0.1 gefunden wurde

1. **Fit-Test bestand aus zwei getrennten Körpern.** Damit war der Abstand der beiden Führungsseiten nach dem Druck nicht fest definiert.
2. **Cradle hatte drei getrennte Mesh-Körper.** Zwei kleine Front-/Halteelemente waren nicht mit dem Hauptkörper verbunden.
3. **Cradle und Neigebügel hatten nicht dieselbe Drehachse.** Die Pivot-Bohrungen und die Bügelarme waren geometrisch inkonsistent.
4. **Die alte Assembly-Vorschau kaschierte das Problem durch eine 90°-Drehung des Cradles.** In der realen Montage hätte das nicht sauber zusammengepasst.

## Was v0.2 korrigiert

- Fit-Test ist **ein** zusammenhängender, wasserdichter Mesh-Körper.
- Cradle ist **ein** zusammenhängender, wasserdichter Mesh-Körper.
- Pivot-Bosse und M4-Pivotbohrung des Cradles liegen jetzt auf derselben X-Achse.
- Die Yoke-Arme sitzen links/rechts und haben dieselbe X-Pivotachse.
- Zwischen Cradle-Pivotbossen und Yoke ist konstruktiv ca. **0,4 mm Luft pro Seite** vorgesehen.
- Pivot wurde höher gesetzt, damit die Kamera im Bereich von ungefähr **±55°** nicht sofort mit Schlitten/Brücke kollidiert.
- Dovetail-Schiene/Schlitten behalten ca. **0,4 mm konstruktives Spiel pro Seite** für PETG.
- Lens-Clip bleibt auf **8,6 mm** Innenmaß für den 8 × 8 mm OV3660-Linsenblock ausgelegt.
- FPC-Freistellung am Lens-Clip: **7,4 mm** für die ca. 6,5 mm breite FPC-Zone.

## Mesh-Prüfung v0.2

Alle druckbaren STL-Dateien wurden nach dem Export erneut geprüft:

- `JoLight_fit_test_v0.2.stl` – 1 Körper, watertight
- `JoLight_cradle_v0.2.stl` – 1 Körper, watertight
- `JoLight_yoke_slider_v0.2.stl` – 1 Körper, watertight
- `JoLight_rail_v0.2.stl` – 1 Körper, watertight
- `JoLight_lens_clip_v0.2.stl` – 1 Körper, watertight
- `JoLight_antenna_clip_v0.2.stl` – 1 Körper, watertight

## Konstruktionsbasis

- XIAO ESP32-S3 Sense mit Expansion Board: **21 × 17,8 × 15 mm**
- OV3660-Linsenblock: **8 × 8 mm**
- FPC-Breite an der Kamera: ca. **6,5 mm**

## Druckreihenfolge

### 1. Nur den Fit-Test drucken
Datei: `JoLight_fit_test_v0.2.stl`

Empfehlung:
- PETG
- 0,20 mm Layer
- 0,4-mm-Düse
- 3–4 Außenwände
- 20–30 % Infill genügt für den Fit-Test
- kein Support

Der XIAO-Sense-Stack soll ohne Kraft in die Führung passen. Ziel ist leichtes Spiel, nicht Presssitz.

### 2. Erst nach erfolgreichem Fit-Test die restlichen Teile drucken
Für die Hauptteile:
- PETG
- 0,20 mm Layer
- 4 Außenwände
- 30–40 % Infill

## Aktueller Prototyp-Status

Die **mechanischen Grundfehler der v0.1 sind korrigiert**. Trotzdem bleibt v0.2 ein Prototyp: Die reale Bauteilfreiheit um USB-C, Taster, Kamera-FPC und vorhandene Kühlkörper muss am echten Modul geprüft werden. Deshalb ist der Fit-Test weiterhin Pflicht, bevor die großen Teile gedruckt werden.

Die Board-Halterung ist in v0.2 absichtlich nicht mit aggressiven Schnappnasen versehen. Nach dem Fit-Test kann die endgültige Retention auf das reale Modul angepasst werden, ohne Bauteile oder Leiterplatten zu quetschen.

## Hardware für den späteren Zusammenbau

- 2 × M4 × 25 mm für die Neigeachse
- 2 × M4 Unterlegscheiben
- 2 × M4 selbstsichernde Muttern
- 1 × M4 × 20 mm für die Schienenklemmung
- 1 × M4 Mutter
- 2 × M3 × 10 mm für Lens-Clip
- 2 × M3 Muttern
- 4 × Holzschrauben ca. 4–4,5 × 25–35 mm für die Schiene

