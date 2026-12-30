<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Optionale lokale Tonart- und MusicFM-Kontextmodelle

Die ursprünglichen lokalen prüfbaren Inferenz-Lader aus dem
Dezember-Versuch, [Quellhashes](ORIGINAL_SOURCES.json).
Keine Modellgewichte, Musik, Audio-/Testdatensätze oder private
Modelldateien im Repository. Keine automatischen Downloads.

**Lizenzgrenze:** Das [S-KEY-Projekt von Deezer](https://github.com/deezer/skey/blob/main/README.md)
stellt seinen Code unter MIT bereit, aber die von Deezer bereitgestellten
vortrainierten Gewichte ausschließlich für nichtkommerzielle Forschung.
Solche Gewichte sind daher **nicht** Teil des frei auch kommerziell
nutzbaren JoLight-Quellpakets. Der optionale Forschungs-Lader fordert
eine ausdrückliche nichtkommerzielle Forschungsnutzung; das ist keine
Lizenzfreigabe durch JoLight. Für kommerzielle Nutzung der Tonarterkennung
muss ein separat dafür lizenzierter Modellweg verwendet werden.

[MusicFM](https://github.com/minzwon/musicfm) hat eigene
Code-Lizenzbedingungen (MIT/Apache-2.0) und ein separat
[veröffentlichtes Modell](https://huggingface.co/minzwon/MusicFM)
mit MIT-Angabe. Die Originalhinweise für Code stehen in
[SKEY-LICENSE.txt](SKEY-LICENSE.txt) und
[MUSICFM-LICENSE.txt](MUSICFM-LICENSE.txt). Auch die MusicFM-
Gewichte werden hier nicht ausgeliefert. Eigene neue
JoLight-Adapter: EUPL-1.2; diese Anleitung und Quellenzuordnung:
CC-BY-SA-4.0. Der lokale MusicFM-Patch erhält alle upstream
MIT-/Copyright-Hinweise; upstream Kontext ist MIT-lizenziert,
eigene neue Änderungen gemäß EUPL-1.2. Kein Relabeln fremder Dateien.

## Lokale Anbindung

Die ursprünglichen Probe-Lader und der modellbezogene Quellpatch
wurden auf explizite, vertrauenswürdig bereitgestellte lokale Checkpoints
mit erwarteter SHA-256 umgestellt. Nur weights_only=True, kein Fallback
auf beliebige Deserialisierung, begrenzte Dateigrößen, keine automatischen
Modell- oder Konfigurationsdownloads. Der große MusicFM-Checkpoint
wird gestreamt geprüft; Prüfsumme und Deserialisierung erfolgen
über denselben geöffneten Dateideskriptor. Der Besitzer muss
währenddessen Änderungen ausschließen. Diese Schnittstelle ist
kein allgemeiner Sandbox-Ersatz für unbekannte Checkpoints.

S-KEY: geprüftes Sampleformat 22050 Hz, 15 Sekunden Mono,
24 gültige Wahrscheinlichkeiten, bekannter Labelvektor.
MusicFM: Originalpatch aus dem festgeschriebenen Quellstand,
explizite lokale Statistik- und Konfigurationsdateien, ursprüngliche
Legacy-Weight-Norm-Umbenennung und exakte State-Key-/Shape-/dtype-
Prüfung; 4 Sekunden PCM bei 24 kHz, Ergebnis 100×1024, aus
dem bestehenden Beobachtungs-Worker lediglich Norm statt Rohvektoren.
Kein Rhythmus-, Cue- oder Lichtausgang.

## Reproduzierbare lokale Prüfung

Die neue pfadbezogene CI installiert die festgeschriebenen CPU-
Abhängigkeiten und bezieht nur die benannten Python-Quellen
der upstream-Commits (Sparse-Checkout, **keine Modelle oder Musik**).
Sie wendet den veröffentlichten [MusicFM-Offlinepatch](musicfm-offline.patch)
auf den nachweislich identischen upstream Dateistand an.
Quell-/Abhängigkeitsschritte im
[Workflow](../../../.github/workflows/context-models-offline.yml).

Prüfungen verwenden die tatsächlich instanziierten S-KEY-
Komponenten mit zufällig initialisiertem lokalen Testcheckpoint
sowie die echte MusicFM-Architektur mit reduzierter Tiefe
(eine statt zwölf Conformer-Schichten, 1024 Embeddingbreite) und
synthetischem lokalem State-Checkpoint. Beide verarbeiten nur
künstliche PCM-Stille. Getestet werden Programm- und CLI-Pfade,
Checkpoint-Digest, Ablehnung unzulässiger Globals,
Legacy-State-Umbenennung und die Ausgabeform. Vortrainierte
Modellgewichte und echte Musikerkennungsqualität sind nicht
abgenommen.

Wenn die Abhängigkeiten installiert und die geprüften Quellen
im PYTHONPATH eingebunden sind:

```sh
python3 -B -m unittest discover -s JoLight/music_research/context_models/tests -v
```

Der explizite lokale Worker bietet die bekannte JSONL-Schnittstelle
mit den Feldern seq/gen/end, siehe [REPLAY.md](../REPLAY.md):

```sh
python3 -B -m JoLight.music_research.context_models.worker \
  --mode key --audio local-22050.npy --checkpoint local-research.pt \
  --sha256 <vertrauenswürdiger-hash> --noncommercial-research

python3 -B -m JoLight.music_research.context_models.worker \
  --mode context --audio local-24000.npy --checkpoint local-musicfm.pt \
  --sha256 <vertrauenswürdiger-hash> --stats local-stats.json --config local-config.json
```

Nur Dateien nutzen, für die die jeweilige Nutzung rechtmäßig ist.
Der Worker wird vom normalen JoLight-Betrieb nicht automatisch
gestartet; keine Internetverbindung, keine Geräteausgabe und
keine Systeminstallation durch diese Veröffentlichung.
