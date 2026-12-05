# JoLamp: mechanische Passproben

JoLamp ist der Prototyp einer drahtlos steuerbaren Einmachglas-Tischlampe. Dieses Paket enthält den mechanischen Unterbau als Passprobe, keinen vollständigen Bausatz.

| Stand | Dateien | Was geprüft ist |
| --- | --- | --- |
| V1.6 | OpenSCAD-Quelle, Bodenring Ø64 mm, kurze Steckprobe Ø50 mm | Beide Teile wurden gedruckt. Die Steckverbindung war etwas zu locker. |
| V1.7 | OpenSCAD-Quelle, Bajonett-Bodenring (male), kurze Zylinderprobe (female) | STL-Netze und Abmessungen geprüft. Vollständige Kollisionsprüfung, tatsächliche Passung und Belastbarkeit stehen aus. |

## Benutzung
Die SCAD-Dateien lassen sich in OpenSCAD öffnen. V1.6: für den Bodenring den Parameter `part` auf `bottom` setzen, für die kurze Steckprobe auf `test_tube`. V1.7: `male` oder `female` wählen. Die beiliegenden STL-Dateien sind bereits exportiert. Druckeinstellungen im eigenen Slicer prüfen; für die Schlitzdächer der V1.7 ist beim getesteten Profil Stützmaterial nötig.

Bei V1.7 die Teile zunächst außerhalb des Glases prüfen. Die Konstruktion hat keine zusätzliche Sicherung gegen Rückdrehen. Nicht mit Gewalt montieren. Die Passproben sind keine freigegebenen Betriebsteile.

## Teile für diese Passprobe
Je Version ein gedruckter Bodenring und eine kurze Zylinderprobe. Das verwendete Projektglas ist ein WECK RR100 mit 850 ml. Deckeladapter, Elektronik, Stromversorgung, Firmware und der lange Zylinder gehören nicht zu diesem Paket.
