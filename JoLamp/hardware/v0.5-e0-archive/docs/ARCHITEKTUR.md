> **HISTORISCH / NICHT NACHBAUEN.** Die erneute KiCad-Prüfung vom 29.12.2026 hat erhebliche Netzlistenfehler einschließlich einer fälschlichen Verbindung von Versorgung und Masse festgestellt. Die ursprünglichen Angaben unten sind Entwurfsabsichten, keine funktionierende Schaltung. Siehe [Befund](../README.md).

# JoLamp Control V0.5 — Entwicklungsbasis

## Entscheidung

Selbst zu lötende Hauptplatine **nur THT** (Durchsteckbauteile). Die bereits bestückten ESP32-C3 SuperMini und Waveshare Solar Power Manager (D) **ohne Batteriehalter** bleiben steck- bzw. schraubbare Fremdmodule, deren interne SMD-Bauteile nicht neu entwickelt werden.

## Mechanischer Ansatz

- WECK RR100, 850ml, Höhe 147mm, Glasrand außen max 107.5mm.
- V0.3d-Passring mit Rundnut 1.3mm wurde am realen Glas als perfekt passend bestätigt; nicht modifizieren.
- Platz in Technikkammer oben: erste PCB-Rohform Ø84mm mit vier 3.2-mm-Bohrungen bei (±23,±23)mm. **Nur Platzhalter**, tatsächliche mechanische Zusammenstellung prüfen.
- Solar-/Ladeboard bleibt separat im Deckel, nicht übereinander gestapelt ohne Wärme- und Antennenabstand.
- Akku vorerst flacher geschützter 1S-LiPo im Innenzylinder, Kapazität / Last offen.

## Strom- und Datenarchitektur (SOLL, nicht implementiert)

Waveshare 5V/3A Gesamt -> abgesicherter LED-5V-Zweig + entkoppelter ESP-5V-Zweig mit gemeinsamer Masse; der LED-Zweig soll separat schaltbar werden. WS2812/SK6812 RGBW DIN erhält 5V-Logik über 74AHCT125N (DIP14) mit Vorwiderstand 470 Ohm.

## Status der KiCad-Datei

`hardware/JoLamp_Control_V0_5.kicad_pcb` ist eine **native PCB-Rohdatei** mit 84-mm-Umriss, THT-Pads für 74AHCT125, 470R, 100nF, Eingangs- und LED-Klemmen sowie M3-Montagebohrungen. Leiterbahnen/Nets sind absichtlich **nicht** geroutet, da noch kein sicher verifizierter KiCad-Schaltplan besteht. Der ESP-Montagebereich ist nur als Zeichnung markiert, **keine** freigegebene Steck-Footprint. Nicht fertigen lassen!

## Kritische Anschluss-Fragen

Waveshare-D hat einen 5V/3A Ausgang *insgesamt*. Zwei getrennte Verbraucheranschlüsse machen daraus nicht 2×3A. Der Lithium-Lader und ein separater Akku benötigen die korrekte Batterie-Spannungs- und Stromspezifikation; Solaranschlüsse dürfen nicht als USB-5V-Pins interpretiert werden. Die mechanische Oberfläche und die SMD-Zellen des Waveshare werden als fertige Baugruppe verwendet.

## Hersteller-Dokumentation

- https://www.waveshare.com/wiki/Solar_Power_Manager_(D)
- https://nuttx.incubator.apache.org/docs/latest/platforms/risc-v/esp32c3/boards/esp32c3-supermini/index.html
- https://docs.kicad.org/9.0/en/kicad/kicad.html

## Entscheidungen 2026-11-24

- **Waveshare Solar Power Manager (D) ohne Akkuhalter** festgelegt. Ein externer geschützter 1S-LiPo wird separat befestigt.
- Das bereitgestellte **ESP32-C3-SuperMini-STEP-Modell passt mechanisch** zur realen Platine, vom Nutzer bestätigt. Noch kein Freibrief für elektrische Pinnummerierung.
- Noch keine PCB-Fertigungsfreigabe; Schaltplan, elektrische Pinprüfung, Rückspeiseschutz und ERC/DRC stehen aus.
