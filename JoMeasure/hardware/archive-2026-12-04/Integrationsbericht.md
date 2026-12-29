# JoMeasure – Integrationsstand 04.12.2026
NICHT ZUR FERTIGUNG ODER VERDRAHTUNG FREIGEGEBEN.

Historischer Originalstand: Fünf byte-verifizierte Legacy-Kernpakete, native KiCad-9-Arbeitskopien unter native-v2/, 25 Originaldateien, 12 geprüfte Schnittstellen, 170 Symbole, 463/463 Pin-Netz-Zuordnungen. KiCad 9.0.8; ngspice-Bibliothek 45.2; Keine Installation oder Hardwareänderung.

| Platine | Pins | ERC-Fehler | Warnungen |
|---|---:|---:|---:|
| PCB01 | 59 | 0 | 0 |
| PCB02 | 97 | 2 | 0 |
| PCB03 | 48 | 4 | 0 |
| PCB04 | 112 | 1 | 0 |
| PCB05 | 147 | 0 | 0 |

PCB02: zwei nicht getriebene Versorgungspins. PCB03: zwei Versorgungspins und zwei Temperaturanschlüsse. PCB04: CHASSIS-Netz. PCB05 ist noch ein Funktionsplan mit Platzhaltern, kein nachgewiesener Schutz. Die ERC-Meldungen wurden nicht unterdrückt.

## Historisch simulierte Teilmodelle (libngspice)
PCB01: 75 Lastfälle, 15 offene Kalibrierungen, jeweils 37 AC-Punkte. Max. verbleibende Belastungsabweichung 0.3010073 / 0.1438475 / 0.0678906 Prozent für 8.2k / 18k / 39k Serie. Ideal-ohmsches Modell.
PCB02: 8 ideale RC-Fälle, 20 Hz relativ 1 kHz max. -0.03284 dB, bis +6.78° Phase; ohne INA217-Makromodell.
PCB03: zwei ideale RC-Fälle, 20 Hz -0.01138 dB, bis +3.97° Phase; kein LM1875-Makromodell.
PCB04: zwei Filterkondensatoren (22u und 47u), idealisierte P48-Entladung unter 1 V nach 1.263 s; keine Aussage über Mikrofonpins oder tatsächliche Sicherheit.
PCB05: 18V DC-Sprung erreicht Schwelle im Filter nach 31.965 ms; 10 Hz / 12 V Spitze ergibt 0.324 V eingangsbezogene Restamplitude. Ohne Komparator/Relais und Fehlerlogik.

## Paketinhalt und Abgrenzung
- original_zip: unveränderte vollständige fünf Originalpakete inkl. ursprünglicher Dokumentationen und Prüfmodelle.
- native: lokal mit identischer Konverterversion erzeugte native Arbeitskopien. UUIDs sind neu generiert; die oben genannten KiCad-Prüfungen liefen auf den gesonderten Host-Arbeitskopien mit gleicher Verschaltung, nicht auf diesen Byte-Dateien.
- convert_legacy.py: ursprünglich identisch zum verwendeten Konverter (SHA256 d43405611aafd3ab208741f0ea6523d096a27f4801fbe1d3e75a5c684b6fe49c); die öffentliche Fassung verweigert vorhandene Zielverzeichnisse.
- Gesamtstueckliste_ENTWURF.csv: Zusammenführung der bisherigen Original-Entwurfslisten, keine Einkaufsfreigabe.
Die historischen Rohberichte und SPICE-Prüfskripte sind nicht im Archiv enthalten.

## Nächste Schritte
PCB04 thermisch optimieren (beide LM350 nominell etwa 19.2 W Verlust bei je 1.6 A), ADC- und P48-Schutz vervollständigen, reale Supervisor-Logik entwickeln, Sternpunkt/Chassis/Temperaturanschlüsse klären. Erst dann echte Bauteilmodelle, gemeinsame Integration, Footprints und Leiterplattenlayout. Keine echte Hardware anschließen.
