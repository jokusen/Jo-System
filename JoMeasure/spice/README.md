# JoMeasure – historische idealisierte SPICE-Teilmodelle

Die zwei ursprünglichen Modellskripte gehören zum früheren fünfteiligen
Messbox-Entwurf, **nicht** zur späteren einfachen passiven ARTA-Messbox.
Original-Quellhashes stehen in `ORIGINAL_SOURCES.json`. Die fest eingebauten
Schaltungen, Modellparameter und Berechnungen wurden übernommen; nur
die Bedienung, die Bibliotheksanbindung und Fehlerbehandlung geändert.
Die veröffentlichten Skripte und Originale lieferten im lokalen Linux-Test
für beide vollständigen JSON-Berichte identische numerische Ergebnisse.

- PCB01: 75 feste idealisierte Lastfälle und 15 Leerlauf-Kalibrierungen;
  Abgleich der Impedanzformel mit simulierten Spannungsverhältnissen.
- PCB02/03: acht bzw. zwei idealisierte lineare RC-/Verstärkerfälle.
- PCB04: vereinfachtes RC-Entlademodell.
- PCB05: idealisierte Filterantwort im Zeit- und Frequenzbereich.

Die Modelle enthalten keine vollständigen IC-Modelle, realen Messdaten,
Toleranz-/Fehlerfall-Abnahme oder elektrische Schutzqualifikation.
Insbesondere sind die modellierten Entlade- und Schwellwerte **keine**
Aussagen über tatsächlich sichere Spannungen, Wartezeiten oder Schutzfunktionen.
Kein Fertigungs-, Anschluss-, Netzspannungs- oder Inbetriebnahmenachweis.

## Reproduzieren

Linux mit Python 3.10+ und `libngspice.so.0`
(z. B. Distributionspaket `libngspice0`). Keine eigene
ngspice-Binärdatei oder Fremd-Modelldatei enthalten. Siehe die
[offizielle ngspice-Shared-Library-Dokumentation](https://ngspice.sourceforge.io/shared.html).
Aus dem Repo-Hauptverzeichnis jeweils einen eigenen Prozess starten:

    python3 -m JoMeasure.spice.spice_pcb01 --output pcb01-new.json
    python3 -m JoMeasure.spice.spice_partial --output partial-new.json

Die Ergebnisdateien müssen neu sein, ihr Zielverzeichnis bereits existieren.
Nur die vorgegebenen idealen Modelle werden simuliert; keine fremden
Netzlisten als CLI-Eingabe, keine Hardware, kein Netzwerk. Import allein
startet keine Simulation. Prüfungen sind auch mit `python3 -O` wirksam.

    JO_MEASURE_REQUIRE_SPICE=1 python3 -m unittest discover -s tests -p test_jomeasure_spice.py -v

Bei fehlender Bibliothek meldet der verpflichtende SPICE-CI-Job einen
Fehler, der allgemeine Offline-Test darf diese optionalen Fälle überspringen.
Das jeweilige originale Hardware-Archiv bleibt unverändert NO_GO.

Software und Tests: EUPL-1.2; diese Anleitung: CC-BY-SA-4.0.
