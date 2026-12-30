<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Beat This! Live – lokaler JoLight-Inferenzbaustein

Die vorhandene CPU-Streaming-Entwicklung vom 12. und 19. Dezember
ist hier als zusammenhängender, explizit aufrufbarer Kandidat verfügbar.
Die Originalhashes stehen in [ORIGINAL_SOURCES.json](ORIGINAL_SOURCES.json).
Verwendet wird der externe, MIT-lizenzierte
[Beat This! Live Quellstand 353065f](https://github.com/CPJKU/beat_this_live/tree/353065f154b50442b1bddfa5c020a40f0e64c564)
mit den [Original-Lizenzhinweisen](UPSTREAM-LICENSE.txt). Der
Quellcode des fremden Projekts, Modellgewichte und Trainings-/Testmusik
sind nicht enthalten. Die Integration analysiert explizit übergebene
PCM-Daten, erzeugt keine Musik und hat keine Geräteausgabe.

- `streaming_audio`: begrenzter 20-ms-PCM-Eingang, Streaming-Resampling
  und Log-Mel-Frames. `zero_post`: ursprünglicher kausaler
  Beat/Downbeat-Postprozessor mit Shift 3 und einem Lookahead-Schritt.
- `incremental`: tatsächliche schrittweise kausale Modellinferenz mit
  begrenztem K/V-Ringpuffer; `optimized`, `chunk_rotary` und
  `norm_fold` enthalten die Original-CPU-Optimierungen. Nur isolierte
  Modelle auf der CPU, float32, eval/inference; keine Laufzeitänderung
  an einem produktiven Modell.
- `zero_safe_probe`: Loader für eine **bereits vorhandene, separat
  vertrauenswürdig geprüfte lokale** Zero-Checkpointdatei und deren
  erwartete SHA-256. Er liest exakt diese Bytes begrenzt ein, akzeptiert
  nur die erwartete kausale Modellarchitektur und verwendet
  `weights_only=True`. Keine automatischen Modell-/Audiodownloads,
  kein allgemeiner Sandbox-Ersatz für unbekannte Checkpoints.
- `session_worker`: vorhandener binärer Sitzungs-/Sequenzvertrag
  aus `session_protocol` über Standard-Eingabe und -Ausgabe, mit
  expliziten Segmentgrenzen und Neustart. Ereignisse eines
  nachgeholten alten PCM-Blocks werden nicht zurückgegeben.
  Der Aufrufer prüft weiterhin Deadline, Epoche und Ausgangsschutz;
  der Worker selbst gibt keine Show, Hardware oder Lichtsignale frei.
  Host-spezifische Prozess-/Frequenzbeobachtungen des alten Piloten
  werden nicht übernommen.
- `advisory`: ursprünglicher lokaler Shift-1-Vorläufer mit getrennten
  Ereignis- und Ankunftszeiten und Fehlerverriegelung. Nicht mit dem
  Shift-3-Zero-Worker als zweiter gleichzeitiger Rhythmuslieferant
  betreiben.

## Reproduzierbare Tests

Die separate, nur bei Änderungen am Inferenzbaustein ausgeführte
GitHub-CI holt ausschließlich den festgeschriebenen upstream
Python-Quellcode und MIT-Lizenz per Sparse-Checkout, **keine Musik,
keine Gewichte**. CPU-PyTorch 2.7.1 + torchaudio 2.7.1, NumPy 2.3.5,
einops 0.8.0, rotary-embedding-torch 0.8.9. Befehle stehen in
[beatthis-offline.yml](../../../.github/workflows/beatthis-offline.yml).
Mit diesen installierten Abhängigkeiten und upstream-Quellordner
im PYTHONPATH:

```sh
OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python3 -B -m unittest discover -s JoLight/music_research/beatthis/tests -p 'test_beatthis*.py' -v
```

Die Tests instanziieren tatsächlich das upstream CPU-Modell mit
zufällig initialisierten Parametern, vergleichen die Ausgaben auf
520 synthetischen Merkmalsframes einschließlich Ringpuffer-Umlauf,
prüfen die Puffergrenzen und den Wiederanlauf. Die Log-Mel- und
Postprozessor-Tests vergleichen mit upstream. Zusätzlich wird der
binäre CLI-Einstieg mit einem künstlichen lokalen Checkpoint geprüft.
Die Vergleiche beweisen numerische Gleichwertigkeit für diese
Testfälle, nicht die Qualität realer Beat-Erkennung oder eine
garantierte Echtzeit-Latenz. Die Produktionsintegration und
reale Audio-Abnahme bleiben separat.

Eigene Software/Tests EUPL-1.2; diese Anleitung und Quellenzuordnung
CC-BY-SA-4.0. Fremde Rechte bleiben erhalten.
