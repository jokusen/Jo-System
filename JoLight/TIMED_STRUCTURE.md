<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLight – zeitbasierte Musikstruktur (Offline-Kandidat)

Der ursprüngliche zeitbasierte RMS-Hüllkurven-Kandidat vom 12. Dezember
ist nun neben dem unveränderten bisherigen framebasierten
`MusicStructureTracker` verfügbar. Er nutzt echte Zeitabstände statt
fixer Frameanzahlen für kurze und lange Energiehüllkurven sowie
Hysterese. Die Heuristik gibt lediglich die lichtrelevanten Zustände
`unknown`, `steady`, `break`, `build`, `drop` zurück, keine
semantischen Strophen/Refrains, keine Vorhersage und keine kalibrierte
Wahrscheinlichkeit.

`TimedMusicStructureTracker` ist **nur ein ausdrücklich ausgewählter
Offline-Kandidat**, nicht in Brain, ShowEngine oder Ausgabetreiber
eingeschaltet. Eine bestätigte leise Phase hält die Vorher-Hüllkurve fest.
Ein Drop benötigt eine schnelle und anhaltende Rückkehr. Gegenüber
dem ursprünglichen Kandidaten wird der Rückkehrtimer erst oberhalb
von 12 % der eingefrorenen Leistung aktiviert (Break-Eintritt unter
10 %); fällt die Rückkehr wieder unter die Schwelle, wird der Timer
gelöscht. Eine unverändert leise Passage beendet daher nicht wegen
überlappender Schwellen den Break. Bei längerer Stille werden alte
Referenzen und Drop-Kontext verworfen.
Ungültige, fehlende, rückwärts laufende, zu alte oder nicht
normalisierte Beobachtungen liefern unbekannt und verwerfen
die Historie. Beide Zeitangaben müssen dieselbe monotone Zeitbasis
verwenden, mit höchstens 0,2 s Abstand (1 µs numerische
Rundungstoleranz auch für die Zeitfensterintegration). Explizite Abschnittsannotationen
sind standardmäßig deaktiviert und nur mit `allow_explicit=True`
für ausdrücklich übergebene bekannte Labels möglich. Sie sind keine
Modellerkennung.

Die Bestätigung eines Breaks erfolgt ab 0,8 s durchgehend niedriger
Hüllkurve. Auch hier gilt die numerische Zeitstempeltoleranz von 1 µs.
Die Leistungsschwellen und die Rückkehrhysterese bleiben unverändert.

## Erweiterter synthetischer Vergleich

```sh
python3 -B -m JoLight.timed_structure_benchmark --extended
python3 -B -m JoLight.timed_structure_benchmark --extended --case quick_return
```

Der erweiterte Lauf kombiniert die 24 ursprünglichen Varianten mit den
Zeitbasen 0 und 1 800 000 000 s sowie regelmäßigen und unregelmäßigen
Beobachtungsabständen (96 Kombinationen). Die unregelmäßige Variante
verwendet wiederholt die Schrittweiten 1, 2, 1, 3, 2 in Blockeinheiten.
Sie überspringt dabei synthetische Blöcke auf der ursprünglichen
Abtastzeitachse. Der größte Abstand beträgt 128 ms bei 2048 Samples.

Alle drei Heuristiken erhalten dieselben Beobachtungen. Die Auswertung
verwendet relative Samplezeiten für Zielabdeckung, erste Verzögerung,
unerwünschte Zustandsframes und Zustandsintervalle. `time_base`, `cadence`,
`hop_blocks` und `observations` kennzeichnen jede Variante. Abdeckung und
Fehlerzahlen beziehen sich auf beobachtete Frames. Bei unterschiedlichen
Blockabständen entsprechen sie keinen Zeitanteilen. Der Lauf ohne
`--extended` behält die ursprünglichen 24 Kombinationen bei.

## Originalvergleich wiederholen

```sh
python3 -B -m JoLight.timed_structure_benchmark
python3 -B -m JoLight.timed_structure_benchmark --case quick_return
```

Der ursprüngliche Benchmark mit sechs künstlichen Hüllkurven,
zwei Verstärkungen (0,4/1,0) und zwei Blockgrößen (512/2048 bei 48 kHz)
verwendet vorhandenen `AudioAnalyzer` ausschließlich mit im Speicher
erzeugten einfachen diagnostischen Testtönen. Verglichen werden die
bestehende Legacy-Heuristik, der ursprüngliche Zwischenkandidat
(nur zum Benchmark) und der zeitbasierte Kandidat. Keine Musikdateien,
Audioaufnahme oder Tonausgabe, kein DMX, keine Lampe.

Tatsächlicher Offline-Lauf am 30.12.2026 (24 Versuchskombinationen):

| Heuristik | Zielintervalle mit Treffer | Unerwünschte Zustandsframes | Betroffene Fehlerfenster |
| --- | ---: | ---: | ---: |
| Legacy | 18/20 | 424 | 3 |
| Zwischenkandidat | 20/20 | 886 | 12 |
| Zeitbasierter Kandidat | 20/20 | 154 | 4 |

Die Framezahlen ergeben sich aus den beiden tatsächlichen Blockraten
und sind keine unabhängigen Ereigniszahlen oder Zeitanteile. Vier
Fehlerfenster des neuen Kandidaten bleiben offen: nach schneller
Rückkehr wurde in allen vier Varianten unerwünscht erneut
`build` gemeldet. Die langsamere Rückkehr, lange Stille, kurze
Lücke und der leise Start provozierten im neuen Kandidaten keinen
unerwünschten Drop. Der Benchmark zeigt keine reale Musikanalysequalität
und rechtfertigt keine Umschaltung im Showbetrieb. Ein realer
chronologischer Vergleich mit unabhängigen Markierungen steht aus.
Die vollständige Ausgabe enthält Zielabdeckung, erste Verzögerung,
Fehlerzählung und Zustandsintervalle für jede Variante.

[Originalquellen](TIMED_STRUCTURE_ORIGINS.json) sind per SHA-256
zugeordnet. Eigene Software und Tests EUPL-1.2, diese Anleitung
CC-BY-SA-4.0. Vorherige Rechte bleiben unverändert.
