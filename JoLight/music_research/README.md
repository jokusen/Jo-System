<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLight – Rhythmus-Kontinuität und Musik-Kontext

Dieses zusammengehörige Quellpaket übernimmt die vorhandenen
Rhythmus-Kandidaten vom 12. Dezember und deren nachgelagerte
Musik-Kontext-Auswertung vom 19. Dezember. Die ursprünglichen
Datei-Prüfsummen sind in [ORIGINAL_SOURCES.json](ORIGINAL_SOURCES.json)
festgehalten. Verwendet werden die vorhandenen öffentlichen
`AudioFeatures`, `ShowIntent` und `LightingBrain`; die spätere
öffentliche Audio-Aufnahme mit Loopback- und Lifecycle-Schutz bleibt
unverändert.

**Kein externer Modellstart, keine laufende Aufnahme, kein
Lichtausgang.** Modellantworten und Merkmalsmatrizen kommen explizit
vom Aufrufer. Weder Audioaufnahmen, Musikdateien, echte Motivvorlagen
noch Modelle oder persönliche Testdaten sind enthalten.

## Rhythmus-Kontinuität

- `JoLight.rhythm_trust` prüft die Konsistenz tatsächlich beobachteter
  Taktanfänge (3–7 Schläge). Unbekannt bedeutet nicht Takt 4/4.
- `rhythm_bridge` nimmt frische Ereignisse höchstens einmal an. Ein
  falscher Zeitpunkt, eine fehlende Freigabe oder eine ungültige Quelle
  stoppt den Rhythmuszustand. Ein zu früh beobachtetes Ereignis bleibt nur
  bis zu seiner gültigen Ausgabezeit im aktuellen Zustand.
- `rhythm_continuity` verarbeitet frische 20-ms-Audio-Merkmalsblöcke
  und exakt zugeordneten Modellantworten mit 17-ms-Antwortfrist. Fehlt
  die Analyse, bleibt nur frische Energieinformation verfügbar.
  Vor der Wiederaufnahme der Rhythmusinformation müssen 25 frische
  Anlaufblöcke durchlaufen werden; der 26. darf wieder Rhythmus melden.
- `rhythm_recovery` kann ausschließlich einen überprüften, unmittelbar
  vorherigen Modellzustand bestätigen, nicht dessen verspätetes Ereignis.
  `rhythm_restart` begrenzt Vorschläge für den Neustart des optionalen
  Arbeiters auf drei Versuche mit Wartezeiten 0,5/1/2 Sekunden. Start und
  Reaping des tatsächlichen Prozesses bleiben Aufgabe des bestehenden
  Besitzers.
- Das ursprüngliche Brain-Update respektiert explizit unbekannte
  Taktphase und löscht Beat-Akzent/Strobe bei Rhythmusdegradation. Der
  bisherige öffentliche Arbeitslichtmodus und das Warten auf den
  nächsten Beat bei Abschnittswechsel bleiben erhalten.

Die Module sind keine eigenständige Show- oder Ausgangsfreigabe. Bei
`source_valid=False` muss der vorhandene Show-Owner die Quelle
ablehnen und den bestehenden Ausgangsschutz verwenden. Der
Konsistenztest ist keine kalibrierte Modellwahrscheinlichkeit und
erkennt nicht alle plausibel falschen Taktanfänge.

## Musik-Kontext und Ressourcen

Die ursprünglichen reinen Forschungskomponenten arbeiten ohne
Hardware oder Modell-Downloads:

- `base_track`, `flex`, `stream_v2`: spektrale Salienz aus übergebenen
  Daten, begrenzte Merkmalsfenster und Dauer-/Transpositionsvergleich
  zu ausdrücklich bereitgestellten Merkmalvorlagen; kausale
  Entscheidung und Duplikatunterdrückung. Keine Musikgenerierung.
- `fusion`: begrenzte Gültigkeit von langsamen Kontextsignalen und
  Motivereignissen; nicht als Rhythmus- oder Ausgangserlaubnis nutzbar.
- `palette_smooth_v2`: rein semantische Farbüberblendung mit begrenztem
  LRU-Speicher, nur bei bereits vertrauenswürdigem beobachtetem
  Rhythmus; keine Änderung von Dimmer, Bewegung, Hazer oder Strobe.
  Ältere unbeschränkte Palette aus dem Forschungsstand wird nicht
  zusätzlich als zweiter Codepfad angeboten.
- `budget`, `core_policy`, `health_policy`, `telemetry`,
  `session_protocol`: begrenzte Vorschläge für Rechenbudget und
  Prozesszuordnung, Messstatistik und Sitzungs-/Sequenz-/Epochengrenzen.
  Die CPU-Paare sind feste Werte des ursprünglichen Versuchs, keine
  automatisch gültige Topologie anderer Rechner. Keine CPU-Affinität
  wird gesetzt, kein Worker gestartet, kein Socket geöffnet.

Die externen Worker und ihre Modelle beziehungsweise echte Audio-
und Lichtausgaben wurden in diesem Paket nicht aktiviert. Die
modell-/rechnergebundene praktische End-to-End-Abnahme bleibt separat;
Messwerte im Test dienen nicht als Beweis tatsächlicher Musikqualität
oder garantierter Live-Latenz.

## Reproduzierbare Offline-Tests

Vom Repository-Wurzelverzeichnis mit Python 3.11+ und NumPy:

```sh
python3 -B -m unittest discover -s tests -p 'test_jolight_rhythm*.py' -v
python3 -B -m unittest discover -s tests -p 'test_jolight_music_research.py' -v
python3 -B -m unittest discover -s tests -p 'test_jolight_research_original_*.py' -v
```

Tests verwenden eigene künstliche Merkmalsmatrizen, leere Blöcke und
abstrakte Ereigniszeiten. Sie prüfen echte Wiederanlauffälle, Beat-
und Farb-Fallback, Zeit- und Freigabegrenzen, die 200.000
Budgetbeobachtungen und 500.000 Histogrammbeobachtungen aus den
Originaltests. Keine reale Musik, keine Lampen, kein Netzwerk.

Neue eigene Software und Tests: EUPL-1.2. Diese Anleitung und
Quellenzuordnung: CC-BY-SA-4.0. Vorherige Rechte bleiben gemäß
[Projektlizenz](../../LICENSE.md) bestehen.

Der ursprüngliche lokale CPU-Modell- und IPC-Worker ist als optionaler
[Beat This! Live Inferenzbaustein](beatthis/README.md) mit
eigenständigen synthetischen Modelltests verfügbar.

Der ursprüngliche virtuelle Vergleich und der lokale langsamere Beobachtungs-Worker sind in [REPLAY.md](REPLAY.md) dokumentiert.

Der getaktete lokale Dateiversuch mit tatsächlichem CPU-Worker und optionaler Motivbeobachtung ist in [SESSION.md](SESSION.md) beschrieben.

Optionale tatsächliche lokale S-KEY-/MusicFM-Modelladapter mit getrennten Gewichtslizenzen: [context_models/README.md](context_models/README.md).

[Rhythmus-Referenz und Operator-Replay diagnostizieren](REPLAY_DIAGNOSTICS.md):
Originale Offline-Auswertung von Treffern, Phasenhypothesen und
Rechenzeitgruppen mit bereits vorhandenen, vom Aufrufer übergebenen Daten.

[Akustische Kontext-, Motiv- und Arrangement-Beobachtung](acoustic_context/README.md):
zusammenhängende ursprüngliche experimentelle Analyse mit begrenztem
Palettengedächtnis. Nur Offline-Merkmale und Vorschläge, keine Show-Steuerung.

Der ursprüngliche [zeitbasierte Struktur-Kandidat](../TIMED_STRUCTURE.md)
steht als getrennte Offline-Heuristik einschließlich der sechs
synthetischen Vergleichsszenarien zur Verfügung. Er ersetzt nicht die
bestehende Show-Struktursteuerung und erhält keine Ausgangsfreigabe.

Der [virtuelle Dramaturgievergleich](DRAMATURGY.md) verbindet beide
Strukturvarianten mit den vorhandenen JoLight-/JoLamp-Bausteinen
ausschließlich über NullOutput und reine V0.1-Gruppen-Bytevorschauen.
Blackout, ausbleibender Wiederanlauf nach Release und expliziter
virtueller Neustart werden getrennt geprüft.

Der [Original-Motivbenchmark vom 14. Dezember](MOTIF_BENCHMARK.md) macht die
bereits veröffentlichte Dauer-/Transpositionsauswertung mit künstlichen
Testsignalen und dem V2-Scanner unabhängig reproduzierbar. Schwache
Erkennungsraten und Fehler bleiben ausdrücklich im Bericht sichtbar.
