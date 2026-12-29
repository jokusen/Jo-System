# JoLight CalBox: Original-Baupläne und Prüfstand

Dieses Paket veröffentlicht die ursprünglichen Projektunterlagen vom 23.08.2026:
drei Planstände, die V2-Markervorlage und den damaligen STL-Entwurf.
Die fünf Originaldateien sind byteidentisch. Die zugehörigen editierbaren
Konstruktions-/PDF-Generatorquellen lagen für diese Unterlagen nicht vor.
Es handelt sich um historische Entwicklungsunterlagen, nicht eine Freigabe
für den Bau oder Betrieb eines geschlossenen Leuchtenprüfstands.

## V2.0: aktueller Stand dieses historischen Pakets

- [Bauplan V2.0](JoLight_CalBox_v2.0_Aktueller_gepruefter_Plan.pdf):
  800 × 700 × 800 mm Innenraum, definierte Kamera, Messfeld und Marker.
- [Markerbogen V2](CalBox_v2_ArUco_Marker_50mm.pdf):
  DICT_4X4_50, IDs 10–13. Alle vier Marker wurden aus dem gerenderten
  Original erfolgreich dekodiert. Außenkante des schwarzen Markers und
  Kontrollquadrat sind im PDF jeweils 50 mm. Druck ohne Seitenskalierung;
  reales Maß kontrollieren. Auf schwarzem Hintergrund einen ausreichend
  breiten weißen Rand um jeden Marker belassen, nicht direkt an der
  schwarzen Außenkante ausschneiden.
- [Prüfprotokoll](VERIFICATION.json): dokumentiert die erneute unabhängige
  Auswertung der PDFs, der idealisierten Kamerageometrie und des STL.

Unter den **im historischen Plan angenommenen** horizontalen 85° und
vertikalen rund 69° Bildwinkeln liegen alle vier Rückwandecken im idealen
Lochkamera-Sichtfeld. Die Achsneigung beträgt 22,07°; die Achse liegt am
Fixture-Nullpunkt bei Z=572,97 mm. Die tatsächliche Optik, Verzeichnung,
Auflösung, Fokus und Verdeckungen sind nicht vermessen. Die pauschale
horizontale Abdeckung von 1356 mm im PDF ist eine vereinfachte Rechnung:
in der geneigten Projektion variiert sie über die Höhe.

## Archiv und bekannte Fehler

- [V1.0](archive/v1.0-HISTORISCH-NICHT-VERWENDEN.pdf) und
  [V1.1](archive/v1.1-HISTORISCH-NICHT-VERWENDEN.pdf) sind überholte
  Entwicklungsstände. V1.0 Seite 10 enthält zwar die korrekten IDs 0–3,
  die schwarze Markerfläche misst bei 100 % aber nur rund 62,5 mm statt
  der angegebenen 80 mm. Nicht als maßhaltige Vorlage verwenden.
  Teilweise sind lange Zeilen am Seitenrand abgeschnitten.
- [Original-STL des V2-Halters](archive/CalCam_TopCenter_Halter_v2.stl)
  ist **kein druckfreigegebenes einteiliges Modell**. Er besteht aus fünf
  separat geschlossenen, nicht boolesch vereinigten Schalen. Eine
  geometrische Vereinigung, Druckbarkeit und tragfähige Verbindung wurden
  nicht nachgewiesen. Die editierbare Ursprungsquelle fehlt; kein
  Ersatzmodell wurde erfunden.
- Die alte V1.1-Netzwerk-/Firmwareanleitung verwendet historische
  ungeschützte HTTP-Steuerung. Sie dient nur der Dokumentation und ist
  keine Anleitung für produktive Installation oder Freigabe im Netzwerk.
  Siehe [Firmwarearchiv](../../JoLight/firmware/legacy-arduino/README.md).

Keine thermische, Brand-, mechanische, optische oder elektrische Abnahme.
Keine geschlossene oder unbeaufsichtigte Nutzung, keine Strobe-, UV-,
Laser- oder leistungsstarken Lichttests aufgrund dieser Unterlagen.
Keine Montage über Personen. Erst eine separate Sicherheits- und
Hardwareabnahme kann einen realen Messaufbau qualifizieren.

Die Konstruktionsunterlagen sind eigene Jo-System-Entwürfe. Dokumentation
CC BY 4.0 (Jo-System / jokusen), die eigene historische STL-Geometrie CC0 1.0.
Keine Herstellerunterlagen, realen Kamerabilder oder Standortdaten enthalten.
