# JoLamp modular: Originalstände V1.0, V1.3, V1.4 und V1.4b

Diese vier ergänzen die bereits veröffentlichten [übrigen CAD-Stände](../history/README.md)
und [frühen Quellen](../early-history/README.md).
Die fünf OpenSCAD-Dateien und fünf Begleitdateien sind byteidentisch aus
den ursprünglichen Druckpaketen übernommen. Historische Entwürfe,
**keine Bau-, Druck- oder Betriebsfreigabe für eine ganze Lampe**.

| Revision | Parametrische Originalquelle | Entwicklungsschritt |
|---|---|---|
| V1.0 | [SCAD](v1.0/JoLamp_Modular_V1.scad) | LED-Zylinder 36 × 36 mm, lose Adapterplatte, separater 76 × 48 mm Elektronikträger |
| V1.3 | [SCAD](v1.3/JoLamp_Modular_V1_3.scad), [Passprobe](v1.3/passprobe.scad) | Integrierte rekonstruierte WECK-RR100-Nut, Zylinder 48 × 48 mm, keine geprüfte Verriegelung |
| V1.4 | [SCAD](v1.4/JoLamp_V1_4_Platinenhalter.scad) | Platinenhalter 60 × 40 mm, Lochmitten 51,6 × 31,6 mm |
| V1.4b | [SCAD](v1.4b/JoLamp_V1_4b_Platinenhalter.scad) | Korrigierte Lochmitten 53,5 × 33,5 mm |

Die ursprünglichen README-Dateien stehen neben den jeweiligen Quellen;
sie beschreiben den damaligen Stand, nicht eine neue Freigabe. Die
V1.3-Glasnut ist ausdrücklich **nicht** die exakte Kopie des später
wiedergefundenen [V0.3d-Referenzrings](../history/v0.4/Referenz_Passring_V03d_erprobt.stl).
Die Lochraster der Revisionen dürfen nicht ungeprüft gemischt werden.
Der Akku-Dummy ist nur eine geometrische Platzlehre, kein Akkuhalter.

## Wichtiger Fehler in den Originalen

Der historische Zweig `schraubdom_test` in V1.4 und V1.4b erzeugt
einen 9 mm hohen Zylinder. Der Abzug der Pilotbohrung liegt jedoch
vollständig innen zwischen Z=2 und Z=8,2 mm. Über dem Hohlraum bleibt
eine 0,8-mm-Deckschicht. Die zwei separaten, entgegengesetzt orientierten
geschlossenen Netzschalen bestätigen, dass das Probestück **keine von
oben zugängliche Pilotbohrung** besitzt. Nicht als Schraubpassprobe
verwenden. Der eigentliche Platinenhalter hat eine andere Bohrgeometrie;
dieser Befund ist keine automatische Aussage über dessen Passung oder
über später gedruckte Teile. Als separate spätere Quelle existiert
[die 1,7-mm-Passprobe](../history/fit-coupons/JoLamp_Schraubdom_1p7mm_Mittelloch.scad).

## Reproduzierbarkeit

Alle 19 Einzelgeometrien wurden mit OpenSCAD 2021.01 frisch gerendert;
alle besitzen geschlossene, konsistent orientierte Netze und positives
Gesamtvolumen. 17 bestehen aus einer Schale, die beiden oben genannten
Schraubproben enthalten zusätzlich einen inneren Hohlraum.
Bei allen neun mitgelieferten historischen STL-Referenzen stimmten
Bounds (Toleranz 0,1 mm), Volumen (0,5 %) und Komponentenzahl mit den
Neu-Exporten überein. Das ist keine Aussage über vollständige
Oberflächengleichheit, Druckqualität oder mechanische Eignung.

- [Prüfsummen und Herkunft](SOURCE_MANIFEST.json)
- [Frische CAD-Auswertung](VERIFICATION.json)

Die ursprünglichen Quellen bleiben CC0 1.0, die eigenen Begleittexte
CC BY 4.0 (Jo-System / jokusen). Keine generierten doppelten STL,
G-Code, private Fotos, elektrische Betriebskonfigurationen oder
Herstellerunterlagen enthalten. Die späteren CAD-Versionen V1.6,
V1.7, V1.18 und V1.19 werden nicht verändert. Keine mechanische,
thermische oder elektrische Abnahme; kein Akkubetrieb und keine
Montage über Personen aufgrund dieser Archivunterlagen.
