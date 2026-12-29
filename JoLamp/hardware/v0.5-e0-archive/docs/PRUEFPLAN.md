> **HISTORISCH / NICHT NACHBAUEN.** Die erneute KiCad-Prüfung vom 29.12.2026 hat erhebliche Netzlistenfehler einschließlich einer fälschlichen Verbindung von Versorgung und Masse festgestellt. Die ursprünglichen Angaben unten sind Entwurfsabsichten, keine funktionierende Schaltung. Siehe [Befund](../README.md).

# Abnahme-/Prüfplan JoLamp Control V0.5

**Stand: Mechanischer KiCad-Platinenrohling, nicht für Bestellung/Fertigung.**

- [ ] ESP32-C3 SuperMini V1601: tatsächlichen Pinabstand entlang der Reihe sowie zwischen den Reihen mit Messschieber aufnehmen (unterschiedliche Drittanbieter-Versionen möglich).
- [ ] Waveshare Solar Power Manager D: EXAKTE Variante und Klemmenbelegung anhand Herstelleraufdruck prüfen; 45×40 mm Befestigungslochmaße abnehmen.
- [ ] Akku: Dauerentladestrom, Ladestrom und Temperaturabsicherung mit Datenblatt belegen; Anschluss-Steckerpolarität prüfen.
- [ ] ESP32 USB-C: Schutz gegen Rückspeisung bei Akku-/USB-Doppelversorgung prüfen; nicht einfach 5V an USB-VBUS zurückleiten.
- [ ] Sicherungen, Load-Switch (LED) und Schalter auslegen; Schutz des LED-Zweigs ist noch nicht auf der Rohplatine bestückt.
- [ ] Vorläufiges Pin-Mapping an echte Schaltplansymbole koppeln und KiCad-Schaltplan erstellen.
- [ ] PCB aus validiertem Schaltplan neu importieren, routen, Ground Plane und ausreichende Leiterbahnbreiten für bis zu 3A auslegen.
- [ ] KiCad ERC/DRC mit installiertem `kicad-cli` ausführen; das war in dieser Umgebung noch nicht möglich.
- [ ] Erst danach Fertigungs-Gerbber erzeugen. Keine Akkus bei ersten Durchgang ohne strombegrenzte Labornetzteilprüfung anschließen.
- [ ] LED-Last, Wärmeeintrag, Spannungsabfall, Boot, Standby und Power-Path bei Laden prüfen.
- [ ] Glasmechanik: V0.3d erfolgreiche Passnut (1.3mm) geometrisch unverändert übernehmen und mit Technikgewicht kippsicher testen.
