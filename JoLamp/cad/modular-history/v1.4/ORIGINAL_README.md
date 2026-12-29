# JoLamp V1.4 – Platinenhalter für OrcaSlicer

- STL `JoLamp_V1_4_Platinenhalter_60x40.stl`: austauschbarer Elektronikträger, nicht der Glasdeckel
- STL `JoLamp_V1_4_Schraubdom_Passprobe.stl`: kleiner Testkörper für Kunststoffschraube
- SCAD: komplett parametrisch bearbeitbar; `part` auswählen, STL rendern.

## Nennmaße
- Platine: 60 x 40 mm, Lochmitten 51,6 x 31,6 mm
- 4 Schraubdome: Höhe 6 mm ab Trägeroberseite, Ø8 mm, blindes Pilotloch Ø1,7 mm
- Kunststoffschrauben: Ausgangsvorschlag 2,2 x 8 mm, noch NICHT mit echten Schrauben getestet
- Deckel-Lochabstand unverändert 76 x 48 mm, Durchgang für M3 Ø3,4 mm
- Aussparungen zum Zugriff auf Zylinder-Verschraubung 48 x 48 mm
- USB-/Anschlussorientierung derzeit generisch: die Ausschnitte sind noch nicht an Steckerpositionen der fertig verlöteten Platine vermessen.

## Druck
PETG, 0,20 mm Schichten (besser für die kleinen Schraublöcher als 0,24 mm), 4 Wände, 15% Gyroid, feste Füllung geradlinig; flache Grundfläche auf Druckbett; ohne Stützmaterial.

**Vor Endmontage:** Gewinde zuerst am Testdom langsam von Hand schneiden, Durchmesser der Platinenlöcher prüfen, Schrauben dürfen elektronische Leiterbahnen nicht berühren. Montagehöhe und USB-Zugang prüfen. Die V1.3-Glasnut war rekonstruiert und bleibt separat zu testen.

Die STL wurde als geschlossenes, zusammenhängendes Mesh geprüft; die reale Passung ist noch nicht getestet.
