<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Rhythmus-Referenz und Operator-Replay getrennt auswerten

Die beiden ursprünglichen Auswertungen vom 19. Dezember 2026 sind als
eigenständige Funktionen für bereits vorhandene Referenzzeitpunkte und
Replay-Messdaten verfügbar. Die vorhandenen Module für Rhythmus, Matcher,
CPU-Worker und Session bleiben unverändert.

```python
from JoLight.music_research.replay_diagnostics import beat_diagnostics, aggregate_scores
result = beat_diagnostics([4.2, 4.7, 5.2], [4.325, 4.825, 5.325], 6.0)
print(result["baseline"])
print(result["best_phase"])  # Originaler Score bleibt unverändert.
print(aggregate_scores([result["baseline"]]))
```

- Originales festes Zeitfenster: ab Sekunde 4 bis ausschließlich
  Audiodauer minus 100 ms; streng aufsteigende Referenz, ein Treffer pro
  Referenzzeitpunkt, ±70 ms wie im vorhandenen Matcher. Fehlende Referenzen
  sind unbekannt, nicht Null; außerhalb der Audiodauer liegende Referenzen
  werden gezählt. Duplikate oder rückwärts eingetroffene Vorhersagen
  verschlechtern den Basisscore und verhindern die Periodeninterpretation.
- Die ursprünglichen fünf Phasenverschiebungen (−½, −¼, 0, ¼, ½
  der beobachteten Periode) und Referenzausdünnung (Schritt 1–4, alle Phasen)
  stehen ausdrücklich **nur** als nachträgliche Hypothesen mit eigenem
  Treffer-/Vorhersage-/Referenzzählwert zur Verfügung. Die Hypothesen verschieben die gesamte übergebene Vorhersageliste
  vor der Wertung im festen Fenster; auch ursprünglich außerhalb liegende
  Ereignisse können so in das Fenster gelangen. Randverschiebungen
  können die Zahl der wertbaren Ereignisse ändern. Sie sind keine
  Modellverbesserung, keine automatische Tempoänderung und kein
  Freigabekriterium.
- `aggregate_scores` summiert tatsächliche Treffer/Referenzen/Vorhersagen
  statt ungewichteter Mittelwerte von F1. Unbekannte Referenzen werden nicht
  still als Null eingerechnet; Aufrufer müssen sie separat ausweisen.

## Rechenzeitdiagnose

`operator_comparison(baseline, profile, alternatives)` verarbeitet die
vorhandene Form des Operator-Replay-JSON (bereits eingelesene Python-Dicts).
`alternatives` ist ein Dict benannter Vergleichsläufe. Jeder Lauf enthält
`rows` mit fortlaufendem `k`, Modellposition `pos`, Frameanzahl
`frames` (0/1) sowie `logits` (ein numerischer Vektor je Frame),
`events` (Tickindex, Zeit, boolesches Downbeat-Flag), `wall`/`cpu`
(Median, p95, p99, Maximum und Zahl über 12 ms) und `cache` in Bytes.
Der Profil-Lauf enthält zusätzlich Stufennamen `names` und je Zeile
`stages`, `mel`, `post`, `cpu` in ms. Verglichen werden identische
Tick-/Positions-/Frame-Folgen, vollständige Logitdimensionen,
Ereignisgleichheit und maximale absolute Logitabweichung.
Frontend-Frequenz/Zeit/Conv, Main-Attention/FF und übrige Stufen sind
wie im originalen Bericht gruppiert; normale und >12-ms-CPU-Frames
sowie die vier ursprünglichen Positionsfenster werden getrennt ausgewertet.
Wall-Fälle sind nicht CPU-Fälle. Gleiche Modellereignisse belegen keine
musikalische Korrektheit oder Ende-zu-Ende-Latenz.

## Originale und Prüfung

Bytegenaue SHA-256-Abgleiche gegen die ursprünglichen eingefrorenen
Quellmanifesten auf dem Entwicklungsrechner:

| Eigene Originalquelle | SHA-256 |
| --- | --- |
| `metric.py` | `e4cf3dcdfe704a61028cf2a18e3ff69bd59d1eb9f55a5eae17bd5328bde6f9ce` |
| `verify.py` (Zählaggregation) | `d60f230da9eaa2fab91e439ffea6a909e71f3aac4b3df089ca57c956471c8166` |
| `telemetry.py` (Matcher, bereits öffentlich) | `8c56e73e30c5bd6fadc75fd36aae3ee16c56de3a17dfb4f84d1229348bd54b53` |
| `analyze.py` | `75260e405f57fff2e4014fe61e84b1937c5c21c9114712b024940e70530ddf72` |
| `stage_bench.py` (nur Eingabeformat verifiziert) | `213d2648556d46125e8b04d76b6192d15f1eaff68a2015569ad808f7d01c50e7` |

Die historischen Versuche verwendeten unter anderem ARTBeaT von Rico
Rosenbusch (FAU, 2024); hier sind weder Originalaufnahmen,
Annotationen, Modellgewichte, private Replay-Daten noch Ergebnisse
enthalten. Keine automatische Beschaffung, keine Wiedergabe oder
Modell-/Hardwareaktion. Die Prüfungen verwenden vollständig künstliche
Zeitpunkte und Replay-Messwerte, keine Musik.

```sh
python -B -m unittest discover -s tests -p test_jolight_replay_diagnostics.py -v
```

Eigene Software/Tests EUPL-1.2, diese Anleitung CC-BY-SA-4.0,
Namensnennung Jo-System / jokusen.
