# JoLamp V1.18: LED-Zylinder

Mechanisch erprobtes Einzelteil für den JoLamp-Prototyp im WECK RR100 (850 ml). Kein vollständiger Lampenbausatz.

- [STL zum Slicen](ledzylinder.stl)
- [OpenSCAD-Modell](ledzylinder.scad)
- [Editierbarer Geometriegenerator](make_tube.py) (Python ohne Zusatzpakete)

## Maße und Passung

| Merkmal | Maß |
| --- | ---: |
| Höhe | 133 mm |
| Steckenden außen | Ø 50 mm |
| Steckaufnahme innen | Ø 46 mm nominal, mindestens 45,998 mm im STL |
| Tiefe der Steckaufnahme je Ende | 5 mm |
| LED-Nuten | 6 × 117 mm gerade Länge, 10,6 mm breit |
| Vorgesehene LED-Streifen | je 7 LEDs auf 115,5 mm |

Im Prototyp wurden Bodenring, Sitz im Glas, LED-Streifen und Lage der Lötpads praktisch geprüft. Die Passung bezieht sich auf den damals verwendeten Bodenring und Glasadapter, nicht auf die früheren V1.6/V1.7-Passproben oder beliebige Gläser. Passung zuerst ohne Kraft prüfen. Nicht am Deckel oder Zylinder tragen.

## Referenzdruck und Grenzen

Erfolgreicher Referenzdruck auf Anycubic Mega S: PETG, 0,4-mm-Düse, 0,28 mm Schichthöhe, drei Wandlinien, kein Stützmaterial. Beim Referenzdruck wurde der Materialfluss ab der zweiten Schicht auf 98 % gesetzt. Das sind Referenzwerte; im eigenen Slicer ein zum Drucker und Filament passendes Profil wählen. Dieses Paket enthält keinen G-Code.

[Bodenring V1.12](../MECHANICAL_FIT.md), [obere Auflage V1.20](../v1.20/README.md), Deckel und Elektronik sind nicht Teil dieses Pakets. Dauerfestigkeit und Temperatur bei voller LED-Leistung sind nicht geprüft.

Die [originale Zylinderentwicklung V1.13–V1.17](../CYLINDER_HISTORY.md) ist separat dokumentiert; sie ersetzt nicht diesen erprobten Stand.

## Modell neu erzeugen

`make_tube.py` in einem **leeren Arbeitsordner** mit Python 3 ausführen. Das Skript schreibt `ledzylinder.stl`, `ledzylinder.scad` und `geometry.json` in diesen Ordner. Der Generierungslauf für diese Veröffentlichung ergab dieselben STL- und SCAD-Dateien wie im erprobten Stand.

Lizenz: [MIT](../../../LICENSES/MIT.txt) für CAD/STL und Generator; [CC BY 4.0](../../../LICENSES/CC-BY-4.0.txt) für diese Anleitung.
