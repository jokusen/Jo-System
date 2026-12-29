# JoMeasure PCB04 V0.1 – gemeinsame Stromversorgung
Stand 04.12.2026. **Entwurf, keine Bau-, Anschluss- oder Fertigungsfreigabe.** PCB01–03 unverändert. Kein Netzspannungsaufbau, keine Hardware angesteuert. Dieses Paket ist ein editierbarer KiCad-Legacy-Entwurf mit Funktionsanschlüssen externer Baugruppen, keine vollständige geprüfte Schaltung oder Leiterplatte.

## Architektur und Schnittstellen
Extern: 24 V DC / 5 A, z.B. Mean Well GST120A24-R7B (Steckerbelegung, Nennstrom, Erdbezug, Zulassung für tatsächlichen Einsatz prüfen). Keine offene Netzspannung. J1 Eingang, F1 Sicherung und J2 Eingangsschutz (Verpolung, Einschaltstrom, Überspannung, koordinierte Strombegrenzung; genaue Umsetzung offen). J3 externer galvanisch isolierter 24V/60W DC/DC (Kandidat Mean Well DDR-60G-24, nominell 2.5 A; Rückspeisung, Lastsprünge, Temperatur, maximale Kapazität und Ausgangsbezug prüfen). J2/J3 sind Funktionsports, keine Modul-Pinnummern. Keine künstliche Mittelspannung. Ein echter niederimpedanter Sternpunkt J4 verbindet PGND und AGND; Laststrom und Messrückleiter separat führen. J12 ist nur eine Planungsschnittstelle: Chassisbindung, XLR-Pin1/P48-Rückstrom, USB-Schirme, DC-Adapter-Erdung und Schleifen vollständig prüfen. Schutzleiter nie trennen.

- J8: 1 VP18, 2 AGND, 3 VN18 -> PCB03 J6.
- J9: 1 P48_RAW, 2 VP15, 3 VN15, 4 AGND -> PCB02 J1.
- J10: BUS24, VP18, VN18, VP15, VN15, P48_RAW, AGND -> PCB05 hochohmige Überwachung; keine Leistungsleitung. J11: V12_CTRL, PGND -> PCB05.
- J6: externer P48-Interlock-Kontakt von PCB05: 1 common P48_RAW, 2 NC P48_DIS, 3 NO P48_SRC. Stromlos Quelle getrennt und über R7 entladen. Keine Brücke. PCB02-Schalter bleibt zusätzlich vorhanden. P48-Freigabe nur bei stabilen Analogschienen und MUTE; bei Fehler sofort abfallen, dabei Analogschienen sicher halten oder Eingangsenergie separat begrenzen. Bei Ausfall der Versorgung, festhängendem Kontakt und Rückspeisung ist das noch nicht nachgewiesen.

## ±18 V
Zwei LM350A-Positivregler mit je 120R / 1k60, nominal 18.00 V bei Iadj 50uA. Positivzweig aus BUS24. Negativzweig: galvanisch getrennte Quelle zwischen ISO_P und VN18, Regler OUT an AGND, lokale Referenz VN18. Damit ist VN18 relativ zu AGND negativ; bei 24V Modulausgang liegt ISO_P bei ungefähr +6 V relativ AGND, NICHT +24 V. Kondensatoren und Schutzdioden beziehen sich auf die jeweilige lokale Referenz. Keinesfalls negative Sekundärklemme mit Primär-GND verbinden. TO-220 Tab=OUT; alle Kühlflächen elektrisch isolieren, Montage messen. Diode K=Pin1, A=Pin2 in eigener Bibliothek. Reverse-Dioden schützen Regler nur nach Impulsqualifikation; sie lösen die Rückspeisungsfrage nicht. Die 1000u je Schiene sind Startwerte, nicht validiert. Schutzdioden gegen falsche Polarität der Schienen, Rail-Sink/OVP, Softstart, Sicherungen je Schiene und Abschaltsequenz sind offen (PCB05). Keine Freigabe bei Einzelschienenfehler.

Thermik: bei 24V und 1.6A (1.5A AMP + 0.1A Analog) ca. 9.6 W pro LM350 plus Eigenbedarf, am Eingang 25.2V ca. 11.52W im positiven Regler. Ziel pro Regler eigener Kühlkörper <=1.5 K/W, isolierte Montage <=1 K/W, Rjc konservativ 4 K/W. Bei 40°C Umgebung nur Rechenmodell; gemeinsame Erwärmung, Derating und SOA prüfen. Abwärme kommt zusätzlich zum LM1875. Falls im Gehäuse nicht beherrschbar, effiziente Vorregelung/isolierte 18V-Module als Revision prüfen. 2.5A Modulnennstrom ist keine 3A Spitzenfreigabe. 8Vrms/4Ohm erst nach Lastsprung- und Thermiktest; zunächst 4Vrms/4Ohm aus PCB03.

## ±15 V
Je 2R2 und 100u Vorfilter, LM2940T-15 (IN1 GND2 OUT3) und LM2990T-15 (GND1 IN2 OUT3). 47u Ausgangskondensatoren, ESR/Temperaturbereich laut konkretem Datenblatt auswählen; die 4700u pro Schiene auf PCB02 beeinflussen Start und Stabilität. Negative Elkos: Plus an AGND. Bei 100mA Filterabfall 0.22V. Eingangsspannung, Dropout inkl. Toleranz/Ripple/Reglerlast und thermische Reserve prüfen. P48-Fehlerenergie und rückgespeiste Ströme aus PCB02 müssen sicher aufgenommen werden; INA217 ±18V absolute Grenze ist keine Arbeitsspannung. Schutz und Kapazitätskonzept PCB02/04/05 gemeinsam abschließen. Keine Schiene darf bei Phantomfehler unkontrolliert steigen. D5/D6 vorläufige Rückstrompfade, nicht validiert.

## P48 und Steuerung
J5: Funktionsanschluss eines isolierten 24->48V DC/DC, 25mA nutzbar, Ausgangsstrombegrenzung und unabhängige OVP noch auszuwählen; LM5155 wäre ein Controllerkandidat für eine eigenständige Entwicklung, kein fertiges Modul und ohne zusätzliche Isolation nicht 1:1 einsetzbar. Keine Modulpins erfunden. Kein zweiter PGND/AGND-Bond über einen nichtisolierten Wandler. 48V am Speiseknoten PCB02 unter Last prüfen; der 47R Filter in PCB02 verursacht z.B. 0.47V bei 10mA. P48-Ripple nach realer Messung optimieren. C16 22u/63V, R7 4k7/2W über NC. Rechenmodell der Entladung von 22u + 47u ignoriert Mikrofon, separate Koppelkondensatoren, Relais- und Widerstandstoleranzen. Vor Stecken beide XLR-Signalpins messen, Ziel <1V, kein Timer allein. J7: 12V-Modul Kandidat Traco TSR 1-24120 (15–36V Eingang, 1A), tatsächliche Pinbelegung und Kondensatoren nach Datenblatt. 5V später optional; nicht Bestandteil V0.1.

## Abnahme vor Anschluss
1. KiCad-Import/ERC, Symbol-/Footprint-/Pinprüfung und reale Modulschaltungen ergänzen. Keine Fertigung aus diesem Entwurf. Keine Freigabe für externe Endstufe.
2. Mit isolierter, strombegrenzter Laborspeisung und Ersatzlasten: Eingangs- und Ausgangsgrenzen, Stromlimit, Inrush, Dropout, thermische Dauerlast und symmetrische/asymmetrische Lastsprünge prüfen. DC/DC-Rückstrom und Ausfall je Schiene separat prüfen; keine unkontrollierten Spannungen am INA217. PCB05 Schutz vorher fertigstellen oder getrennten Laborprüfaufbau nutzen.
3. Zielwerte als Plan: ±18V innerhalb ±5%, ±15V innerhalb ±3%, P48 am Speiseknoten 48V ±4V, Analog-Ripple <1mVrms (20Hz–20kHz), P48-Ripple <1mVrms als ambitioniertes Ziel, HF-Ripple separat mit Oszilloskop/20MHz Bandbreite prüfen. Keine Garantiewerte. Brumm, Spektrallinien und THD+N am Gesamtsystem gegen Referenz mit externer Laborversorgung vergleichen. Falls Störung sichtbar: Filter/Schirmung/Topologie anpassen.
4. Kein echter Lautsprecher, Mikrofon oder ESI vor vollständiger Schutzprüfung. PCB01-ADC-Grenzwerte weiterhin offen. PCB05 Rail-Good, P48-Interlock, DC-, Überstrom-, Temperatur- und Mute-Logik als nächste Stufe. Bei abruptem Versorgungsausfall muss Fehlerenergie sicher abgeführt werden.

## Quellen (Hersteller)
- Mean Well GST120A: https://www.meanwell.com/Upload/PDF/GST120A/GST120A-SPEC.PDF
- Mean Well DDR-60: https://www.meanwell.co.uk/power-supplies/dc-dc-power-supplies/ddr-60-series
- TI LM350A: https://www.ti.com/product/LM350A
- TI LM2940-N: https://www.ti.com/product/LM2940-N
- TI LM2990: https://www.ti.com/product/LM2990
- TI LM5155 (optionaler Entwicklungskandidat): https://www.ti.com/product/LM5155
- Traco TSR 1: https://www.tracopower.com/products/tsr1.pdf

Dateien: PCB04.sch, PCB04-cache.lib, JoMeasure04.lib, sym-lib-table gemeinsam halten. Netze.json enthält Pin-Netz-Zuordnung und Hinweise; Stueckliste.csv ist Entwurfsstückliste. Pruefmodell.py erzeugt reproduzierbare Rechenwerte, keine SPICE- oder Hardwaremessung. KiCad/ngspice im aktuellen Container nicht verfügbar. Kein Projektakte-Update (eigenständiger JoMeasure-Entwurf im Chat).
