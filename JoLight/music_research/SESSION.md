<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLight – vollständiger lokaler Dateiversuch mit CPU-Rhythmusworker

Die ursprünglichen Teile der Datei-Testpipeline `workers.py` und
`wide.py` vom 19. Dezember werden als expliziter lokaler
[Dateiversuch](SESSION_ORIGINAL_SOURCES.json) weitergeführt. Statt
fester privater Modellpfade und CPU-Zuordnung werden nur die bereits
öffentlichen JoLight-Worker über deren eigene Protokolle verwendet.

`local_child` besitzt genau seine beiden möglichen lokalen
Kindprozesse (Rhythmus, optional Motiv), mit jeweils **einer** laufenden
Anfrage. Alte Antworten werden ausschließlich gelesen und verworfen,
niemals als aktuelle Antwort erneut benutzt. Begrenzte Pipes und
exakte Sitzungs-/Sequenz-/Epochengrenzen; keine Verbindungen oder
allgemeine Befehlsausführung. Bei einer verspäteten Antwort bleibt
die alte Anfrage nur bis zum Ablesen als pending markiert, danach
wird erst eine neue zulässige Nachricht gesendet. Ein ausgefallener
optionaler Motiv-Worker wird invalidiert (bei Stillstand nach 0,9 s
Signal an diesen eigenen Prozess, keine Warteoperation im Tick).
Die umgebende Instanz beendet und reap't die eigenen Kinder am Ende.
Kein automatischer Start anderer Modelle oder produktiver Dienste.

`session_driver` übernimmt den vorhandenen 20-ms-Dateitakt mit
harte 12-ms-Rhythmusantwortsgrenze relativ zur geplanten Ankunft:
Ist keine aktuelle Antwort vorhanden, arbeitet die vorhandene
RhythmContinuity mit frischen Energie-Merkmalen weiter, nicht mit
alten Beat-Ereignissen. Pro neuer Segmentgrenze wird das Modell-
/Cue-Epoch und die Audioanalyse neu begonnen. Der Shadow-Diagnosepfad
kann nur tatsächlich akzeptierte Ereignisse bestätigen. Das bereits
öffentliche Budget und die begrenzten Histogramme erfassen
Verarbeitungsdauer und übersprungene Arbeit. Die alte CPU-Bindung,
Druckprozesse und tatsächlichen privaten Aufnahme-/Playlist-Daten
sind nicht Gegenstand dieses Pakets.

## Ausführung

Mit der zuvor installierten [CPU-Modellumgebung](beatthis/README.md)
und bewusst bereitgestellten lokalen Dateien:

```sh
python3 -B -m JoLight.music_research.session_driver \
  --audio /eigene/datei-22050.npy \
  --checkpoint /eigene/verifizierte-zero.ckpt \
  --sha256 <vertrauenswürdiger-64-stelliger-sha256> \
  --boundaries 0 --fold --virtual-preview
```

Der Eingabepfad ist explizit: fertige Mono-float32-PCM-Arrays mit
22050 Hz, 441 Samples pro Block; maximal 4650 Blöcke (der ursprüngliche
Versuchsumfang), keine Aufnahmegeräte. Segmentgrenzen sind
Blocknummern ab 0. Die Option `--motif-audio` plus `--gallery`
bindet einen bereits vorhandenen, zeitlich exakt gleich langen
24-kHz-PCM-Bestand und eine lokale eigene Merkmalvorlage ein.
Die optionalen externen Key/MusicFM-Modellcallbacks sind separat
in [REPLAY.md](REPLAY.md) dokumentiert, werden hier **nicht**
automatisch instanziiert. Die Lizenz der optionalen Modellgewichte
ist getrennt zu beachten: [Deezers S-KEY](https://github.com/deezer/skey/blob/main/README.md)
stellt den Code unter MIT, erlaubt die bereitgestellten Gewichte jedoch
nur für nichtkommerzielle Forschung. Diese Gewichte werden nicht mit
JoLight ausgeliefert oder für kommerzielle Nutzung freigegeben.
[MusicFM](https://github.com/minzwon/musicfm) hat eine eigene Code-
und [Modellveröffentlichung](https://huggingface.co/minzwon/MusicFM);
auch diese wird nicht Bestandteil dieses Pakets.

`--virtual-preview` vergleicht **nach** dem zeitgetakteten Lauf die
akzeptierten Merkmale mit künstlichen Fixtures in NullOutput;
simulierter Framevergleich zählt nicht zur gemessenen Tickzeit.
Hazer bleibt Null. `--include-features` gibt zusätzlich die privaten
Merkmalszeilen/Ereignisse für lokale Weiterverarbeitung aus, ohne
diese Option nur der zusammengefasste Bericht. Keine echte
Lichtausgabe und keine vorhandenen Host-/Geräte-/Dienständerungen.

## Prüfungen

```sh
python3 -B -m unittest discover -s tests -p test_jolight_research_transport.py -v
OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python3 -B -m unittest discover -s JoLight/music_research/beatthis/tests -p test_beatthis_file_driver.py -v
```

Die erste Prüfung nutzt reale lokale Pipes und einen echten
Motiv-Kindprozess aus Stille, deterministische Clock-/Deadline-
/Generationstests sowie einen binären Testantworter. Die zweite
startet den tatsächlichen gepinnten CPU-Beat-This-Worker mit einem
synthetischen zufällig initialisierten Checkpoint, optionalem
Motivworker und 40 künstlichen Stille-Blöcken, inklusive
NullOutput-Vergleich und Beendigung der eigenen Prozesse.
Sie prüft die komplette lokale Datei-/Protokoll-/Fallback-Kette.
**Keine garantierte Live-Latenz oder Aussage über die Erkennung
tatsächlicher Musik**: Eventuelle verpasste Deadlines werden
ausgewiesen, nicht als Erfolg fingiert. Reale Modellgewichte,
Geräteanbindung und echte Showabnahme bleiben separat.

Eigene Software/Tests EUPL-1.2, Anleitung und Quellenzuordnung
CC-BY-SA-4.0. Vorherige Rechte bleiben erhalten.
