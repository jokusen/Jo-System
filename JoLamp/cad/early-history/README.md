# JoLamp: frühe mechanische Entwurfsstände

Fünf original erhaltene OpenSCAD-Quellen von V0.1 bis V1.1. Diese historischen Modelle ergänzen die [spätere Entwicklung](../history/README.md); sie ersetzen keine später bestätigte Passprobe und keine aktuelle Konstruktionsversion.

| Original | Exportvarianten |
|---|---|
| V0.1 | core, diffuser, base |
| V0.3 | passring, lid_base, centering_ring, tech_cover, led_core, diffuser |
| V0.3b | center_d = 90.2 / 90.5 / 90.8 |
| V0.3c | Außenpassring mit 108.5 mm |
| V1.1 | LED-Zylinder 12 und 10 mm, deck_adapter, platinenhalter, akku_dummy |

Alle 18 Einzelgeometrien wurden mit OpenSCAD 2021.01 frisch exportiert. Sie sind geschlossene orientierte Einzelkörper mit positivem Volumen. Die Ausdehnung und das Gesamtvolumen stimmen bei allen 18 innerhalb 0,1 mm bzw. 0,5 Prozent mit den archivierten STL-Dateien überein. Das ist weder ein exakter Oberflächenvergleich noch der Nachweis physischer Passung, Montagefestigkeit oder Temperaturbeständigkeit.

[Prüfergebnisse](VERIFICATION.json) enthalten die exakten Exportparameter; [Quellmanifest](SOURCE_MANIFEST.json) identifiziert die fünf Originaldateien. Erzeugbare STL-Dateien werden nicht zusätzlich dupliziert.

## Offline-Export

Die Dateien in OpenSCAD öffnen. Die Parameter aus dem Bericht wählen, nicht `assembly` als ein einzelnes Druckteil ausgeben. Die alten Varianten sind Entwicklungsmodelle ohne Fertigungsfreigabe. Insbesondere die frühen frei aufliegenden Glasadapter haben keine bestätigte Verriegelung; nicht für tragende Montage oder den aktuellen Aufbau verwenden.
