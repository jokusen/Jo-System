# JoMeasure

JoMeasure bündelt die Entwicklung einer Messbox und deren Auswertung. Dieses öffentliche Beispiel zeigt die Auswertung einer CSV-Datei mit **frei erfundenen** Werten. Es benötigt Python 3.10 oder neuer und keine zusätzlichen Pakete.

Vom Hauptverzeichnis des Repos aus:

```sh
python3 -m JoMeasure.summary
```

Die Ausgabe enthält pro Kanal die Einheit, die Anzahl der Werte, Minimum, Maximum, Mittelwert und den abgedeckten Zeitbereich. Für `demo_b` meldet das Beispiel drei Werte von 18 bis 20 Grad Celsius und den Mittelwert 19.

Optional kann man eine eigene lokale Datei als Argument übergeben. Die vier Spalten heißen `second,channel,value,unit`. Pro Kanal muss die Einheit gleich bleiben und die Zeit streng steigen. Ungültige Zeilen werden gemeldet statt stillschweigend ignoriert. Der Befehl liest nur die lokale Datei und steuert keine Hardware.

Reale Messdaten sind nicht Teil dieses Beispiels. Es ist kein Messgeräte-, Kalibrierungs- oder Sicherheitsnachweis.

## Historischer Hardware-Entwurf

Die zusammengehörige fünfteilige Entwurfsstufe vom 04.12.2026 ist unter [hardware/archive-2026-12-04](hardware/archive-2026-12-04/README.md) mit editierbaren Originalquellen, Prüfmodellen und aktualisierten Offline-Prüfnachweisen verfügbar. Sie ist ausdrücklich nicht zur Fertigung oder Inbetriebnahme freigegeben und nicht die spätere einfache passive Messbox.

Die separate [historische PCB01-V1.3-Layoutvorbereitung](hardware/pcb01-v1.3-placement-archive/README.md) enthält den originalen PCB-Generator und reproduzierbare Platzierungsdaten. Die echte KiCad-Prüfung zeigt 91/91 übereinstimmende Pad-Netze, aber auch eine Courtyard-Kollision und offene Verbindungen. Kein Fertigungsstand.

Der [vollständige historische V4.3-KiCad-Entwurf](hardware/v4.3-review-archive/README.md) ergänzt fünf tatsächliche Layouts und den Master-Schaltplan mit Original-Prüfbelegen und reproduzierbarem Offline-Abgleich. Er bleibt ausdrücklich NO_GO; dies ist nicht der spätere passive ARTA-Entwurf.

Der darauf aufbauende [historische V4.4-Wandler-Review](hardware/v4.4-wandler-review/README.md) enthält den gewählten PCB04-Routing-Kandidaten, zwei vorherige bzw. verworfene Varianten und die reproduzierbare ursprüngliche Routingsoftware. Auch dieser Stand bleibt NO_GO.

Die [historischen V5.5-Schaltplanentwürfe](hardware/v5.5-active-schematic-review/README.md) erhalten die spätere aktive Vereinfachung mit zwei editierbaren Entwürfen und dem reproduzierten ursprünglichen Generator. 194 Positionen und 497 Pins stimmen überein; fünf ERC-Befunde bleiben ausdrücklich sichtbar. Kein Layout- oder Fertigungsstand.

Die [ursprünglichen idealisierten SPICE-Teilmodelle](spice/README.md) für
PCB01–PCB05 lassen sich mit ngspice offline reproduzieren (75 Lastfälle
plus 15 Leerlauf-Kalibrierungen und vier separate Teilmodelle).
Keine realen Mess- oder elektrischen Sicherheitsnachweise.

## Historische V5.6-Schutzprüfungsentwürfe

Die [V5.6-Folgeentwürfe](hardware/v5.6-protection-review/README.md)
enthalten die ursprünglichen bearbeitbaren PCB02-/PCB03-Schaltpläne,
technischen Daten und die reproduzierbare analytische Prüfung
auf Basis der schon veröffentlichten V5.5-Quellen. Der Entwurfsstand
bleibt ausdrücklich **NO_GO**; weder elektrische Qualifikation noch
Layout-, Fertigungs- oder Anschlussfreigabe.
