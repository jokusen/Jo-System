<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Originaler synthetischer Motivbenchmark – 14.12.2026

Die ursprünglich separat ausgeführten `compare.py` und `benchmark.py`
werden als ein reproduzierbarer, nebenwirkungsfreier Teststarter angeboten.
Er verwendet die vorhandenen `base_track`, `flex` und `stream_v2` statt
weitere Erkennungsalgorithmen oder eine Live-Engine anzulegen. Die sechs
eigenen künstlichen Tonmuster, Dauer-, Transpositions-, Mischungs- und
Jittervarianten sowie die ursprünglichen fünf Stream-Seeds bleiben
unverändert. Kein Musikdownload, keine reale Aufnahme, keine Modellgewichte,
kein Ausgabegerät, keine Speicherung von Audiodateien. Die frühere
V1-Scanner-Variante wird nicht erneut mitgeliefert; die Auswertung verwendet
bewusst die öffentliche V2 mit korrigierter 800-ms-Grenze. Prüfsummen der
Originale stehen in [MOTIF_BENCHMARK_ORIGINS.json](MOTIF_BENCHMARK_ORIGINS.json).

Vom Repository-Stamm mit NumPy:

```sh
python3 -B -m JoLight.music_research.motif_benchmark --mode all > motif-report.json
python3 -B -m unittest discover -s tests -p test_jolight_motif_benchmark.py -v
```

`--mode transfer` führt nur den Vergleich vollständiger Testabschnitte aus,
`--mode stream` nur deren kausale Blockauswertung. Der Starter schreibt das
JSON ausschließlich auf Standardausgabe; eine Datei entsteht nur durch die
explizite Umleitung des Aufrufers. Enthalten sind Erwartungen und
Erkennungsresultate, Fehlerfälle, Rechenzeiten und Stream-Puffermetriken.
Beim Stream werden weder Vorgriffe auf zukünftige Zeitpunkte noch doppelte
Referenzzuordnungen als Treffer gewertet. Eine Übereinstimmung erfordert
identische Motiv-ID und mindestens 0,6 zeitliche Überschneidung relativ zur
Vereinigung beider Intervalle (IoU). Eine richtige ID mit falschem
Repeat-/Variation-Typ bleibt getrennt sichtbar. Negative Streams haben
keine erwarteten Treffer. Nicht vollständig gefüllte PCM-Blöcke am Ende
werden wie zuvor nicht an den Scanner übergeben.

## Tatsächlich ausgeführter isolierter Vergleich

30.12.2026, Python 3.12 / NumPy 2.3.5, aktuelle öffentliche V2:

| Vollständige Tonabschnitte | Korrekter Typ und ID | Versuche |
|---|---:|---:|
| Wiederholung | 106 | 108 |
| Variation | 50 | 54 |
| Unbekannt | 54 | 54 |
| Gesamt | 210 | 216 |

Keine falsche ID-Zuweisung in diesen synthetischen Fällen. Die fünf
Streams lieferten 18/18 zeitlich zugeordnete ID-Treffer, davon 14/18 mit
richtiger Repeat-/Variation-Kategorie. Beide Negativ-Streams blieben ohne
Vorhersage; kein zusätzlicher Fehlalarm, maximal 240 gespeicherte
Merkmalsframes. Die vollständigen Kennzahlen können mit dem obigen
Befehl erneut ermittelt werden. Diese Zahlen sind keine realen
Musik-Erkennungsraten und keine Garantie für Echtzeit-Latenz. Die lokale
99. Perzentil-Rechenzeit pro 20-ms-Block lag je Stream bei rund 45–53 ms;
damit sind die Live-Fristen in diesem Offline-Test gerade nicht belegt. Die
synthetischen Tests wurden nicht zu einer Show-Ausgangsfreigabe verwendet;
die unvollständige Typklassifikation bleibt eine offene Forschungsfrage.

Software/Tests EUPL-1.2, Anleitung/Quellenmanifest CC-BY-SA-4.0.
