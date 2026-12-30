# JoLamp V1.20 – Obere Auflage mit originaler Glasringnut

Die obere Auflage des aufgebauten JoLamp-Prototyps vom 11.12.2026.
Die originale OpenSCAD- und binäre STL-Datei, der Geometriegenerator
und die ursprünglichen Geometrieberichte wurden aus dem tatsächlich
erhaltenen Projektstand wiedergefunden und identisch gegen die geprüfte
Sicherung verglichen. Kein Nachbau aus dem verworfenen V1.19-Entwurf.

- [STL für den eigenen Slicer](auflage.stl)
- [OpenSCAD-Modell](auflage.scad)
- [Originaler editierbarer Python-Generator](make_support.py)
- [Geometrie](geometry.json), [Originalprüfung](DIMENSION_AUDIT.json)
- [Quellprüfsummen](SOURCE_MANIFEST.json), [erneute unabhängige Prüfung](VERIFICATION.json)

## Maße

| Merkmal | Nominalmaß |
| --- | ---: |
| Außendurchmesser | 115 mm |
| Glaszentrierung | Ø108,5 mm |
| Zentriertiefe | 2,2 mm |
| Radius der Nutmitte | 50,70 mm |
| Nutbreite / Nuttiefe | 4,8 mm / 1,30 mm |
| Auflagenstärke | 4 mm |
| Steckzapfen | Ø45,8 mm / 5 mm Tiefe |
| Kabeldurchlass | Ø40 mm |
| Vier Befestigungsbohrungen | Ø3,2 mm; Raster 50 × 58,5 mm |
| Senkung | Ø6,2 mm / 1,5 mm Tiefe |

Das Nutprofil stammt aus dem damals passenden
[V0.3d-Referenzring](../history/v0.4/Referenz_Passring_V03d_erprobt.stl).
Die bisherige V1.19-Auflage mit 51,25 mm Nutmittelradius ist überholt.
Diese Auflage ist für den separat veröffentlichten
[V1.18-LED-Zylinder](../v1.18/README.md) mit nominal Ø46 mm Aufnahme
vorgesehen. Die nominale Durchmesserluft ist kein Nachweis einer
toleranzgerechten Passung an anderen Druckern oder Gläsern.

## Reproduzieren und prüfen

Den Originalgenerator nur mit Python 3 (ohne Optimierungsoption) in
einem **neuen, leeren Arbeitsordner** ausführen. Er schreibt
auflage.stl, auflage.scad und geometry.json in sein Arbeitsverzeichnis;
vorhandene Dateien gleichen Namens würden überschrieben. Kein Drucker,
Netzwerk oder Slicer erforderlich; keine Zusatzpakete. In diesem Neu-Export
stimmten alle drei erzeugten Dateien bytegenau mit den Originaldateien
überein. OpenSCAD 2021.01 erzeugte unabhängig ein geschlossenes,
maßgleiches Netz. Alle 49 Profilradien wurden mit jeweils 192
Winkelstationen direkt gegen die öffentliche, ursprüngliche
V0.3d-Referenz-STL verglichen.

## Entwicklungsstand und Grenzen

Die V1.20 wurde als Teil des Prototyps aufgebaut; die elektrische
Grundfunktion der 42 LEDs wurde separat bestätigt. Das ist kein
Belastbarkeits-, Toleranz-, Dauer- oder Wärmenachweis. Die ursprüngliche
Maßprüfung kennzeichnet die tatsächliche Glas- und Zapfenpassung
als gesondert zu prüfen. Vor einer eigenen Montage zunächst ohne Glas
und ohne Kraft den Sitz prüfen, anschließend geeignete, spannungsfreie
Passung am Glas. Das Glas niemals am Deckel oder LED-Zylinder tragen.
[Führungsschienen und Platinenhalter V1.21 (unfertiger Entwurf)](../MECHANICAL_FIT.md), Steckkontakte, Stromversorgung
und äußerer Deckel sind nicht Bestandteil dieses Entwurfs und
nicht durch dessen Geometrieprüfung freigegeben. Keine G-Code-Dateien,
Druckprofile oder produktiven Gerätebefehle enthalten.

Lizenz: [CERN-OHL-S-2.0](../../../LICENSES/CERN-OHL-S-2.0.txt) für die
Original-Konstruktionsquellen, STL, Generator und zugehörigen
Geometriedokumentation. Die eigenständige Anleitung steht unter
[CC BY-SA 4.0](../../../LICENSES/CC-BY-SA-4.0.txt), Namensnennung
Jo-System / jokusen. Frühere Lizenzrechte des Referenzrings und des
LED-Zylinders bleiben bestehen.
