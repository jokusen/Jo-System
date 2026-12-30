# JoMeasure V4.4 – historischer Wandler-Review (06.12.2026)

**NO_GO – historischer Entwurf, keine Bau-, Bestell-, Fertigungs-, Anschluss-
oder Betriebsfreigabe.** Nicht die später gewählte passive ARTA-Messbox.

Der [vollständige V4.3-Entwurf](../v4.3-review-archive/README.md) stellt
die unveränderten Schaltpläne, übrigen vier Leiterplatten und lokalen
Bibliotheken bereit. V4.4 korrigiert nur die Routinggeometrie auf PCB04:

| Originaldatei unter boards/ | Historischer Status |
| --- | --- |
| PCB04_wandler_local.kicad_pcb | Zwischenstand: vier Tracks ersetzt; 31 Kupferelemente hinzugefügt |
| PCB04_wandler_return_width.kicad_pcb | **VERWORFEN**: direkte Verbreiterung, Clearance-Verletzungen |
| PCB04_pgnd_parallel.kicad_pcb | historisch ausgewählter Review-Kandidat, weiterhin NO_GO |

Der ausgewählte Kandidat bewahrt alle 411 Kupferelemente des lokalen
Zwischenstands und fügt 46 PGND-Segmente hinzu. Alle 42 Footprintobjekte
bleiben exakt gleich (38 technische Positionen plus Montagelöcher);
93 logische Pins und die Funktionen bleiben unverändert. Die fünf
ursprünglichen KiCad-Boards werden nicht erneut kopiert. Alle drei Varianten
nutzen dieselbe Projektregeldatei; Duplikate sind nicht enthalten.
Zur visuellen Betrachtung ist der ausgewählte PCB04 direkt in KiCad zu
öffnen; die vollständigen lokalen Bibliotheken liegen im V4.3-Archiv.

Die analytisch auf die nominelle THL-Gehäuseprojektion begrenzte
Leiterbahn-Mittellinienlänge sinkt für PCB04 von 37,438 über 15,413
auf 17,930 mm (rund 52 % weniger als V4.3); der frühere Abtastbericht
ergab 37,443 / 15,418 / 17,935 mm. Die verbleibenden Leiterbahnen
und die theoretische parallele Rückstromführung sind keine vollständige
Kupfer-, Kontakt-, Strom-, EMV-, Isolations- oder Temperaturqualifikation.
Keine reale Strom-, Geräteschutz- oder mechanische Abnahme.

## Prüfung (offline)

```sh
python3 JoMeasure/hardware/v4.4-wandler-review/verify_archive.py
# Optional: KiCad CLI, pcbnew, NumPy und g++ lokal:
 /usr/bin/python3 JoMeasure/hardware/v4.4-wandler-review/verify_archive.py --native
```

Der native Modus kompiliert den originalen A*-Routing-Kern aus V4.1
im temporären Verzeichnis (kein vorcompiliertes Binary enthalten).
Er führt die beiden historischen Routingquellen nur dort mit den
Originaleingaben aus und vergleicht Netze, Koordinaten, Breiten und
Lagen der Kupferelemente. UUIDs/Formatversion dürfen sich bei erneutem
KiCad-Speichern ändern. Anschließend erfolgt DRC aller drei tatsächlich
archivierten Varianten einschließlich der verworfenen. KiCad 10.0.8
meldet für die ersten und letzten gewählten Stände je 0 Verstöße /
0 unverbunden, für die verworfene direkte Verbreiterung 11 Verstöße
(historischer KiCad 9.0.8 Bericht: 12). Keine Gerber, Gerätezugriffe oder
Produktionsdaten. Sämtliche Originalquellen sind in SOURCE_MANIFEST.json
gepinnt. Die historische README und Belege dienen der Dokumentation,
nicht als Bedienungsanweisung. Lizenzzuordnung wie V4.3:
eigene Hardwarequellen und Hardware-Prüfbelege [CERN-OHL-S-2.0](../../../LICENSES/CERN-OHL-S-2.0.txt),
eigene Routingsoftware, Verifier und Tests [EUPL-1.2](../../../LICENSES/EUPL-1.2.txt);
eigenständige Dokumentation [CC BY-SA 4.0](../../../LICENSES/CC-BY-SA-4.0.txt).
Copyright (c) 2026 jokusen, Namensnennung Jo-System / jokusen.
Eingebettete Standardbibliotheken behalten die
[KiCad-Bibliothekslizenz mit Design-Ausnahme](https://www.kicad.org/libraries/license/).
