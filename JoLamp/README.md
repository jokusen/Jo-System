# JoLamp: LED-Zylinder und mechanische Passproben

JoLamp ist der Prototyp einer drahtlos steuerbaren Einmachglas-Tischlampe. Hier liegen einzelne mechanische Teile, kein vollständiger Bausatz.

| Stand | Dateien | Was geprüft ist |
| --- | --- | --- |
| [V1.18](cad/v1.18/README.md) | LED-Zylinder (STL, OpenSCAD und Generator) | Gedruckt und mechanisch im Prototyp passend bestätigt. |
| [V1.20](cad/v1.20/README.md) | Originale obere Auflage (STL, OpenSCAD und Generator) | Exakt aus gesichertem Original; Referenzring, 49 Profilradien und Netz erneut geprüft. |
| [V1.10–V1.12 und V1.21](cad/MECHANICAL_FIT.md) | Steckproben, vollständiger Bodenring und Einschub-Entwurf mit separater A/B/C/D-Passprobe | Originaldateien verifiziert; V1.11-Passung damals bestätigt, V1.21-Gesamtentwurf nicht freigegeben. |
| [V1.13–V1.17 Zylinderentwicklung](cad/CYLINDER_HISTORY.md) | Acht originale STL, SCAD und Generatoren | Alle acht Netze erneut geprüft; Vorläufer und Passproben, V1.18 bleibt Referenz. |
| [Frühe CAD-Entwicklung V0.1–V1.1](cad/early-history/README.md) | Fünf Original-OpenSCAD-Dateien | 18 erneut exportierte Einzelgeometrien; keine neue Passprüfung. |
| [Historische CAD-Entwicklung V0.3d–V1.19](cad/history/README.md) | Original-OpenSCAD, Referenzring, Prüfnachweise | 28 Geometrien erneut exportiert; V1.19 ist ein verworfener Vorentwurf. |
| [Modulare Originalstände V1.0, V1.3, V1.4 und V1.4b](cad/modular-history/README.md) | Fünf ergänzende parametrische Quellen, Originalunterlagen | 19 Geometrien frisch gerendert, neun Referenzen verglichen; fehlerhafte alte Schraubprobe dokumentiert. |
| V1.6 | OpenSCAD-Quelle, Bodenring Ø64 mm, kurze Steckprobe Ø50 mm | Beide Teile wurden gedruckt. Die Steckverbindung war etwas zu locker. |
| V1.7 | OpenSCAD-Quelle, Bajonett-Bodenring (male), kurze Zylinderprobe (female) | Historischer Prototyp. Der Druckversuch endete vor der Passprüfung; Verriegelung und Belastbarkeit sind nicht bestätigt. |

## Bekannter Fehler bei V1.7

Beim Druckversuch blieben die Stützen in den Bajonettschlitzen stecken. Beim Entfernen wurde der Ring beschädigt; die Verriegelung ließ sich deshalb nicht prüfen. V1.7 bleibt als Entwicklungsstand verfügbar, ist aber keine empfohlene erste Druckprobe.

Wer das Jo-System ohne Hardware ausprobieren möchte, kann mit der [JoLight-Offline-Demo](../JoLight/README.md) oder dem [JoHome-Temperaturbeispiel](../JoHome/README.md) anfangen.

## Benutzung
Die SCAD-Dateien lassen sich in OpenSCAD öffnen. V1.6: für den Bodenring den Parameter `part` auf `bottom` setzen, für die kurze Steckprobe auf `test_tube`. V1.7: `male` oder `female` wählen. Die beiliegenden STL-Dateien sind bereits exportiert. Druckeinstellungen im eigenen Slicer prüfen; für die Schlitzdächer der V1.7 ist beim getesteten Profil Stützmaterial nötig.

Bei V1.7 die Teile zunächst außerhalb des Glases prüfen. Die Konstruktion hat keine zusätzliche Sicherung gegen Rückdrehen. Nicht mit Gewalt montieren. Die Passproben sind keine freigegebenen Betriebsteile.

## Teile für diese Passprobe
Je Version ein gedruckter Bodenring und eine kurze Zylinderprobe. Das verwendete Projektglas ist ein WECK RR100 mit 850 ml. Deckeladapter, Elektronik, Stromversorgung, Firmware und der lange Zylinder gehören nicht zu diesem Paket.

## Elektronikentwicklung

Der [historische V0.5/E0-Entwurf](hardware/v0.5-e0-archive/README.md) enthält eigene native KiCad-Quellen und die dokumentierten Fehler der erneuten Netzlistenprüfung. Er ist nachweislich fehlerhaft und weder fertigungs- noch anschlussbereit.

Der [spätere V0.5/E7-Entwurf](hardware/v0.5-e7/README.md) enthält den gerouteten Originalstand einschließlich lokaler Bibliotheken. ERC, DRC und Netzzuordnung wurden erneut geprüft; E7 bleibt ausdrücklich nicht fertigungs- oder anschlussfreigegeben.

## Frühe Firmware

Die [historischen ESP32-C3-Sketches V0.1/V0.1a/V0.1b und WLED-Vergleichsdaten](firmware/early-archive/README.md) sind als reine Kompilierarchivfassung mit deaktivierten Programmeinstiegspunkten verfügbar. Kein Flashen oder aktueller Hybrid-Firmware-Nachweis.

## Hybrid-Steuerung (Offline-Entwicklung)

[MusicFire V0.1/V0.2, RGBW-Frame-Encoder und Lampengruppen](hybrid/README.md) mit originalem C++-Zustandsvertrag, synthetischer Audio-Pipeline und Gruppentests. Kein Netzwerktransport, keine Flash-Freigabe.

Der [ursprüngliche WLED-V0.2-Integrationspatch](wled-hybrid-source/README.md) stellt den exakten früheren Entwicklungsquellstand aus dem öffentlichen Upstream-Tag wieder her. Nicht flashfreigegeben; getrennt von der korrigierten Offline-Bibliothek.

Die ursprüngliche [V0.1-Gruppen- und JoLight-Dramaturgievorschau](../JoLight/music_research/DRAMATURGY.md)
steht als reiner Offline-Vergleich zur Verfügung. Sie überträgt keine
Pakete, ändert keine Firmware und bestätigt keine reale Hardwarefreigabe.
