# JoMeasure PCB01 V0.2 — Entwicklungsentwurf, 04.12.2026

**Nicht zur Fertigung oder zum Anschluss einer Soundkarte freigegeben.** Kein PCB-Layout, keine Gerber, keine elektrische Abnahme. Ziel: interne, passive ARTA-Messplatine mit austauschbarem Audiointerface und externer Mikrofonvorverstärker-/Endstufenplatine.

## Dateien
- PCB01.sch: editierbarer KiCad-Legacy-Schaltplan (Format 4). Im selben Ordner belassen: JoMeasure.lib, PCB01-cache.lib, sym-lib-table. In KiCad öffnen und in aktuelles Format konvertieren. KiCad ist in dieser Umgebung nicht installiert; Import und ERC nicht geprüft.
- Schaltplan_Vorschau.svg: unabhängig erzeugte Vorschau mit gleichen Netznamen, keine KiCad-Ausgabe.
- Stueckliste.csv: vorläufige Bauteile/Anschlüsse; keine Einkaufsfreigabe. Netze.json: explizite Pin-Netz-Zuordnung.
- Pruefmodell.py / Pruefergebnisse.txt: Schaltmatrix und rein ohmsches Modell; Python 3, keine Zusatzpakete. Keine SPICE-Simulation, keine Messdaten.

## Funktion
J1: AMP_A/AGND, nur interne massebezogene Class-AB-Endstufe. J2: DUT_P/AGND. J3: MIC_IN/AGND (Line, nicht XLR/P48). J4: ADC_R, ADC_L, AGND, zu den zwei Line-Eingängen; individuelle geschirmte Kabel. J5: DPDT, FR 1-2 und 4-5, Z 1-3 und 4-6. J6: Leistungskontakt, MEAS geschlossen, CAL offen. J7: DP3T, 10:1 1-2 und 5-6; 21:1 1-3 und 5-7; 44:1 1-4 und 5-8. J8–J10 optionale Prüfpunkte.

Z: AMP_A → R1 (27 Ohm) → SENSE_B → J6 → DUT_P. Rechter ADC misst AMP_A, linker ADC misst SENSE_B über die gleichen Teiler. FR: R1 umgangen, ADC_L erhält Mic-Line. CAL für Z: DUT getrennt, beide Teiler bleiben an ihren Messpunkten; Software führt offene Kalibrierung aus. FR-CAL ist kein Impedanzkalibriermodus. Separate Loopback-Umschaltung bleibt für eine spätere Integrationsplatine vorgesehen. Keine externe Endstufe in diesem Entwurf. Keine parallelen Audioausgänge. Ausgang und Eingang der Soundkarte werden am Adapter entsprechend Herstellerbeschaltung verbunden; keine aktive symmetrische Ausgangsstufe, kein Kurzschließen unbekannter symmetrischer Ausgangstreiber.

## Baugruppen und offene Punkte
- Widerstände R2–R9: 0,1%, 0,25 W oder größer, geringer TK; R1 induktionsarm 10 W, tatsächlichen Wert messen, thermisch absetzen. R10 = 820 Ohm vorläufig, abhängig von Mic-Ausgangsimpedanz. Schaltkontakte im Lastpfad und Kabel/Stecker ausreichend für mindestens 5 A und DC-Abschaltbedingungen dimensionieren, Kontaktwiderstand erfassen. BBM-Schalter nur bei stummgeschalteter Endstufe betätigen. Der Muting-Interlock ist noch zu entwickeln. 44:1 als Startbereich, bei maximaler Lautsprecher-Messspannung 8 Vrms vorläufig. Kein Freigabewert für unbekannte Line-Eingänge.
- D1–D4 sind antiserielle Zener-Platzhalter (Kathoden jeweils verbunden), DNP bis Schutzkonzept validiert; auch originaler Zener-Schutz begrenzt nicht automatisch auf ADC-Vollaussteuerung und kann Klirr erzeugen. R10 und Mic-Ausgang müssen bei Fehlerfällen strom-/energiebegrenzt werden. Integrierte Endstufe benötigt DC-Schutz, unabhängige Spannungs-/Strombegrenzung und Mute. Bei 25 V DC über 27 Ohm ca. 23 W: 10-W-Widerstand nicht dauerfest. Bei Schaltfehlern, offenen Kontakten, Einschaltimpulsen, defekten Widerständen und abgeschaltetem ADC separat prüfen. Vor Freigabe kein Anschluss echter Soundkarte.
- AGND ist vorläufig ein gemeinsamer Signalmasseknoten für integrierte Baugruppen mit separaten Leistungs-/Messrückleitungen zum definierten Sternpunkt. Die originale ARTA-Box hat 1 kOhm zwischen Verstärker- und Soundkartenmasse; diese externe Topologie nicht ungeprüft auf integrierte Architektur übertragen. Gehäuse-/USB-/Schirm-/Versorgungsmasse und Fehlerschutz noch zu prüfen. Niemals Schutzleiter unterbrechen. BTL-Ausgänge verboten.
- Stromversorgung, Mic-Preamp, sichere Umschaltung und Endstufe sind separate Entwürfe. Mechanische Abmessungen, Footprints und Leiterbahnbreiten nicht festgelegt. THT bevorzugt.

## Prüfplan
1. KiCad-Import, ERC, Pin-/Schalterprüfung gegen Netze.json; Footprints anhand konkreter Teile auswählen. Erst danach Layout.
2. Mit strombegrenzter Kleinspannung und Dummy-Eingängen (5/10/47 kOhm) Teiler und FR/Z/CAL prüfen. Maximalen zulässigen ADC-Pegel aus Datenblatt/Hersteller oder vorsichtiger Clipping-Messung klären; Clipping ist kein Nachweis der absoluten Schadensgrenze.
3. Schutzkonzept und Worst-Case-Tests mit Dummy-Lasten, Mute und Fehlerabschaltung abschließen. Oszilloskop nur mit sicherer Massebezugstopologie. Erst nach Freigabe ESI anschließen.
4. Interface-Loopback pro Abtastrate/Pegel, dann offene Z-Kalibrierung pro Teilerbereich und Prüflasten 4/8/16/27/100 Ohm. Akustische Kalibrierdatei getrennt anwenden. Ziel <1% an geeigneten ohmschen Referenzen, ±0,1 dB 20 Hz–20 kHz nach Kalibrierung; keine zugesicherte Genauigkeit. Frequenz-/Phasengang, Klirr und Rauschen real prüfen. Empfindliche Treiber nur mit angemessenem Kleinsignal.

## Quellen
ARTA Application Note 1, deutsch Rev.05, S. 3, 5–7, 10: https://artalabs.hr/AppNotes/AN1_SwitchBox-Rev05Ger.pdf — Originalprinzip, Teiler, Referenzkanal, CAL, Einfluss der Schutzdioden. Eigene Ergänzungen: drei Bereiche, Steckerschnittstellen, gemeinsame interne Signalmasse als Entwurf, Prüfmodell.
ESI: https://www.esi-audio.com/products/u22xt/ — tatsächliche Eingangsgrenzen noch offen.
