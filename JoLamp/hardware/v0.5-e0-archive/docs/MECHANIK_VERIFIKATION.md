> **HISTORISCH / NICHT NACHBAUEN.** Die erneute KiCad-Prüfung vom 29.12.2026 hat erhebliche Netzlistenfehler einschließlich einer fälschlichen Verbindung von Versorgung und Masse festgestellt. Die ursprünglichen Angaben unten sind Entwurfsabsichten, keine funktionierende Schaltung. Siehe [Befund](../README.md).

# JoLamp V0.5 – mechanische Prüfung 2026-11-24

## Direkt aus dem hochgeladenen STEP-Modell
- Datei: `esp32 c3 supermini.step` (vom Nutzer bereitgestellt; liegt außerhalb des Projektpakets).
- STEP-Header: `esp32 c3 supermini v19.step`; **V19-Modell**; der Nutzer hat am 24.11.2026 ausdrücklich bestätigt, dass dieses STEP-Modell mechanisch zu seinem ESP32-C3 SuperMini passt. Diese Bestätigung betrifft die Passform, nicht automatisch die elektrische Pinbelegung.
- Gemessene äußerste modellierte Platinen-Abmessung: **22,8 × 18,0 mm**; maximale Gesamtbauhöhe etwa **4,17 mm** im STEP.
- Zwei seitliche Anschlussreihen mit **je 8 Pads**; Raster **2,54 mm**, Querabstand **16,02 mm**; äußerste Pinmittelpunkte längs 17,78 mm auseinander.
- Die **mechanische Passform ist vom Nutzer bestätigt**; die Pinbezeichnungen, Ausrichtung und elektrischen Funktionen sind noch nicht vollständig abgeglichen. Das Modell kann Details wie Steckerhöhe, USB-Steckweg oder Lötzinnhöhe unvollständig enthalten.

## Direkt aus dem Nutzer-Screenshot der Waveshare-Zeichnung
- Waveshare Solar Power Manager (D): **45,00 × 39,99 (ca. 40,0) mm**.
- Bohrungsschema **40,00 × 34,99 mm**, **M2,5**, Höhe **10,10 mm** laut Seitenansicht.
- Montagebohrungen in einem eigenen mechanischen Footprint angelegt. Schraubenkopffläche und Kabel-Freiräume müssen noch geprüft werden.
- **Verbindliche Auswahl vom 24.11.2026: Ausführung ohne Batteriehalter.** Die 45 × 40 mm / 40 × 34,99 mm Zeichnung dient zunächst als mechanische Referenz. Bohrbild und Anschlusspositionen der tatsächlich gewählten Ausführung ohne Halter vor Leiterplattenfreigabe mit Originalzeichnung bzw. Bauteil vergleichen.

## Neues KiCad-Material
- `hardware/JoLamp.pretty/ESP32_C3_SuperMini_STEP_V19_PRELIM.kicad_mod` – **vorläufiges mechanisches THT-Footprint** mit 16 Pins. Pin-**Nummerierung ist für den Entwurf durchnummeriert**, nicht als elektrische Freigabe der V1601-Pinbeschriftungen zu verstehen.
- `hardware/JoLamp.pretty/Waveshare_Solar_Power_Manager_D_Mounting_45x40.kicad_mod` – **mechanische** Bohrungsanordnung, keine elektrische Verbindung zum Modul.
- Beide Footprints werden **noch nicht** automatisch in den vorhandenen ungeprüften PCB-Rohentwurf platziert. Dafür ist ein sauberer Schaltplan mit bestätigter Pinzuordnung erforderlich.

## Vor dem Fertigen verbindlich offen
1. Mechanische Übereinstimmung des STEP-Modells ist vom Nutzer bestätigt. Noch offen: **16 elektrische Pinbezeichnungen**, Zuordnung zu Footprint-Padnummern und Blickrichtung sicher abgleichen.
2. Ausführung **ohne Akkuhalter** verbindlich. Noch offen: Anschlussfelder, Schraubklemmen und M2,5-Bohrbild der exakten Ausführung auf Kollisionsfreiheit prüfen.
3. Abstand zum ESP32-Antennenbereich, zu Akku-/LED-Kabeln und den Glasdeckelteilen prüfen.
4. Ein- und Ausschalten, 5-V-Rückspeisung über USB und getrennte Sicherungen elektrisch ausarbeiten.
5. ERC, DRC, Netlist und Fertigungsdaten laufen **noch nicht**. Nicht bestellen/fertigen.
