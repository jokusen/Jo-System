> **HISTORISCH / NICHT NACHBAUEN.** Die erneute KiCad-Prüfung vom 29.12.2026 hat erhebliche Netzlistenfehler einschließlich einer fälschlichen Verbindung von Versorgung und Masse festgestellt. Die ursprünglichen Angaben unten sind Entwurfsabsichten, keine funktionierende Schaltung. Siehe [Befund](../README.md).

# JoLamp Control V0.5 – Elektrischer Schaltplan E0 (24.11.2026)

## Dateien und Status
- `hardware/JoLamp_Control_V0_5.kicad_sch` ist ein **bearbeitbarer KiCad-Schaltplan ENTWURF E0**, mit eingebetteten Bauteilsymbolen, benannten Netzen, konkreter SuperMini-V1601-Zuordnung und Bauteilreferenzen.
- `hardware/JoLamp_Control_V0_5.kicad_pcb` ist weiterhin die **alte, nicht geroutete mechanische Rohplatine**. Sie ist **noch nicht mit E0 synchronisiert**; ihre Kontakte und Footprints sind noch nicht freigegeben. NICHT FERTIGEN!
- Kein KiCad-CLI im Arbeitscontainer verfügbar; **kein ERC, Netlist-Export oder DRC** ausgeführt. Nur Syntax-/Strukturplausibilität mit eigenem Skript geprüft, **kein KiCad-Parser-Nachweis**.

## Architektur und sichere Testreihenfolge
- **J1-1 = Waveshare geregelter 5-V-OUT**, J1-2 = GND; die 5V/3A gelten **gesamt**, nicht pro Zweig.
- **F1** begrenzt den ESP-Versorgungszweig; **JP1** trennt den externen 5-V-Versorgungsweg zum ESP. **JP1 muss offen** sein, wenn am ESP USB für Programmierung steckt. F1-Stromwert/Bauteil noch nicht festgelegt.
- **F2** für LED-Stromversorgung; **SW1** als manuelle, für den Gleichstrom zugelassene LED-Abschaltung, keine GPIO-Fernabschaltung. F2-Stromwert/Bauteil noch nicht festgelegt.
- **JP2** trennt GPIO4 physisch vom Dateneingang U2, wenn LED-Zweig ausgeschaltet bzw. das Netzteil fehlt. **Vor USB-Programmierung oder Abschalten des LED-Zweigs JP2 öffnen**, um ungewollte Einspeisung in den unversorgten Puffer U2 zu verhindern. Das ist eine experimentelle, bedienpflichtige USB-Trennlösung, kein automatisches USB-Power-Path-Schutzkonzept.
- **U2** = SN74AHCT125N (DIP-14): 1/OE an GND, Pin2 vom GPIO4 über JP2, Pin3 über R1=470 Ω an LED DIN. VCC Pin14 an geschaltete 5-V-LED-Versorgung, Pin7 GND. Unbenutzte OE Pins 4,10,13 an 5 V, Eingänge Pins 5,9,12 an GND, Ausgänge 6,8,11 bewusst offen. C1 100 nF direkt nahe Pin14/7, C2 470 µF >=10 V in der LED-Versorgung.
- **J2**: 1 = geschaltetes LED 5 V, 2 = GND, 3 = LED DIN.
- **Waveshare-LiPo- und Solarpins sind NICHT Teil dieser Platine** und werden ausschließlich am separaten, originalen Modul angeschlossen. Keine direkte Verbindung eines LiPo mit dieser Rohplatine.
- **J3** führt 5V_ESP und GND heraus – nur für Labor-Messungen, nicht als weiterer belastbarer Stromausgang.

## SuperMini – verbindliche elektrische Zuordnung für Footprint-Ausrichtung
Vom Nutzer mechanisch bestätigtes STEP-Footprint; USB-C-Ende in der Zeichnung oben. Die folgende Top-View-Belegung ist mit V1601-Silkscreen und NuttX-Dokumentation zu prüfen. 

| Pad-Nr. | Aufdruck | Netz im Schaltplan |
|---|---|---|
|1|5V|5V_ESP|
|2|G (GND)|GND|
|3|3.3|nicht verbunden|
|4|4 (GPIO4)|DATA_GPIO4|
|5|3 (GPIO3)|nicht verbunden|
|6|2 (GPIO2)|nicht verbunden|
|7|1 (GPIO1)|nicht verbunden|
|8|0 (GPIO0)|nicht verbunden|
|9|5 (GPIO5)|nicht verbunden|
|10|6 (GPIO6)|nicht verbunden|
|11|7 (GPIO7)|nicht verbunden|
|12|8 (GPIO8)|nicht verbunden|
|13|9 (GPIO9)|nicht verbunden|
|14|10 (GPIO10)|nicht verbunden|
|15|20 (GPIO20)|nicht verbunden|
|16|21 (GPIO21)|nicht verbunden|

**Wichtige Restprüfungen:** reale Vorder-/Rückseitenorientierung der SuperMini-Pins am physisch bereitgestellten Board, exakte Schalter-/Sicherungs-/Klemmen-Footprints, Akzeptanz des 5V-Spannungsfensters am ESP, Power-Path- und Auto-Sleep-Verhalten Waveshare, LED-Last, Wärmetest, Schaltspitzen, Ferrit/EMV, LED-Datenfehlzustände. Die hier angegebenen Fuse-Footprints sind ausdrücklich **elektrische Platzhalter**, nicht auf den Nennstrom abgestimmt.

## Schaltungsgates bis Fertigungsfreigabe
1. KiCad auf Entwicklungsrechner installieren bzw. bereitstellen; Schaltplan im GUI öffnen, ERC und Netzliste exportieren.
2. Manuelle Pinout- und Pad-Nummerierung von U1 (Orientierung!) validieren.
3. F1/F2/SW1/JP1/JP2 und Stecker nach realer Teileauswahl elektrisch/mechanisch dimensionieren (3 A Dauerbelastbarkeit und Kabelquerschnitt).
4. Geplante handbediente USB-/Akku-Testreihenfolge prüfen. Für paralleles USB-Programmieren und Akkubetrieb später echte automatische Power-Isolation entwickeln.
5. PCB aus geprüftem Schaltplan erzeugen/aktualisieren, Leiterbahnbreiten bestimmen, DRC mit Boardspezifikationen und Freiraumprüfungen durchführen.
6. Erst danach Gerber-Fertigungsdaten erzeugen. Kein LiPo-Ladetest ohne geprüfte Schaltung und geeigneten 1S-Akku.

## Datenquellen
- Esp32-C3 SuperMini V1601: https://nuttx.incubator.apache.org/docs/latest/platforms/risc-v/esp32c3/boards/esp32c3-supermini/index.html
- Waveshare Solar Power Manager (D): https://www.waveshare.com/wiki/Solar_Power_Manager_%28D%29
- SN74AHCT125: https://www.ti.com/lit/ds/symlink/sn74ahct125.pdf
- KiCad Schaltplanformat: https://dev-docs.kicad.org/en/file-formats/sexpr-schematic/
