# JoLamp – mechanische Entwicklungshistorie V0.3d bis V1.19

Die tatsächlich erhaltenen Original-OpenSCAD-Dateien der früheren JoLamp-Entwicklungsstände sind hier unverändert zusammengefasst. Das ist **ein historisches Konstruktionsarchiv, keine Bau-, Druck- oder Betriebsfreigabe für eine ganze Lampe**. Die neueren bereits veröffentlichten Stände [V1.6](../v1.6/JoLamp_V1_6.scad), [V1.7](../v1.7/JoLamp_V1_7.scad) und [V1.18](../v1.18/README.md) bleiben separat erhalten.

| Historischer Stand | Originalquelle | Bedeutung und Status |
| --- | --- | --- |
| V0.3d | [Passring](v0.3d/JoLamp_V03d_parametrisch.scad) | Profilversuch für WECK RR100 850 ml; 1,3-mm-Nut damals am Glas passend bestätigt. Lose aufliegend, nicht tragend/verriegelt. |
| V0.4 | [Gehäuse](v0.4/JoLamp_V04_Gehaeuse.scad) | Fünf mechanische Teile, exakter bestätigter V0.3d-Referenzring als STL-Abhängigkeit enthalten. Neue Gehäuseteile nicht praktisch abgenommen. |
| V1.2 | [Modularer Aufbau](v1.2/JoLamp_Modular_V1_2.scad) | Frühere getrennte Schnittstellen für LED-Zylinder und universellen Platinenhalter; keine sichere Glasverriegelung. |
| V1.4a | [Modularer Entwurf](v1.4a/JoLamp_Modular_V1_4a.scad) | Platinenhalter mit 60 × 40 mm PCB und 53,5 × 33,5 mm Lochraster sowie Bohrprobe. |
| V1.5 | [Größere Geometriestudie](v1.5/JoLamp_Modular_V1_5.scad) | Rein mechanische Platz-/Passprobenstudie; Akku-Dummy ist nur eine geometrische Lehre, kein Akkuhalter und keine Akku-Bauanleitung. Geändertes 54 × 54 mm Zylinderraster, nicht mit V1.4a mischen. |
| V1.19 | [Obere Auflage und Schieber – verworfener Vorentwurf](v1.19-predraft/JoLamp_V1_19.scad) | **Nicht drucken oder einsetzen.** Der provisorische Nutmittelradius 51,25 mm wurde erst in V1.20 auf 50,70 mm aus der tatsächlichen Glasringkontur korrigiert. Die spätere [Originaldatei V1.20](../v1.20/README.md) ist separat verfügbar. |
| Schraubdom | [Einzelne 1,7-mm-Bohrprobe](fit-coupons/JoLamp_Schraubdom_1p7mm_Mittelloch.scad) | Probestück zur Passung, keine übertragbare Schraub- oder Festigkeitsfreigabe. |

## Quelltext und Geometrie nachvollziehen

OpenSCAD öffnen und den jeweiligen `part`-Parameter wählen. Für V0.3d `nut_tiefe` 1.0, 1.3 oder 1.6; für V0.4 `deckel`, `haube`, `haubendeckel`, `ledtraeger`, `diffusor`; für die modularen Versionen die am Anfang der Originaldatei dokumentierten Parameter. V0.4 benötigt `Referenz_Passring_V03d_erprobt.stl` im gleichen Verzeichnis; diese Datei ist bytegleich mit der originalen, damals erprobten V0.3d-1,3-mm-STL.

Alle 28 Einzelgeometrien wurden für diese Veröffentlichung in OpenSCAD neu exportiert. 28/28 sind geschlossene, konsistent orientierte Netze mit jeweils einem Körper und positivem Volumen. Bei 23 vorhandenen historischen STL-Dateien stimmten Außenabmessungen innerhalb 0,1 mm und Volumen innerhalb 0,5 % mit dem Neu-Export überein. Das prüft nicht die vollständige geometrische Gleichheit, mechanische Belastung, thermische oder elektrische Eignung. [Prüfbericht](CAD_VERIFICATION.json) und [Prüfsummen der Originalquellen](SOURCE_MANIFEST.json) dokumentieren den Umfang. Die erzeugten STL-Dateien lassen sich aus Quelltext reproduzieren; lediglich die unveränderliche V0.4-Importabhängigkeit wird als Binär-STL mitgeführt. Keine G-Code-Dateien, privaten Fotos oder Betriebskonfigurationen.

Die ursprünglichen Quellen der sechs historischen Versionen und das Import-STL behalten ihre CC0-1.0-Lizenz. Die separate Schraubdom-Quelle wird unter MIT veröffentlicht; die neu erstellte Dokumentation unter CC BY 4.0. Siehe [Lizenzen](../../../LICENSE.md).
