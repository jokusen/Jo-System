<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLight – virtueller Vergleich und langsame Kontextbeobachtungen

Die Originalbausteine `preview.py`, `shadow.py` und der
`slow_worker_v2.py` aus dem Musikversuch vom 19. Dezember werden
als eigenständige, rein lokale Forschungskomponenten mit den
[Quellhashes](REPLAY_ORIGINAL_SOURCES.json) weitergeführt.
Keine reale Musik-, Modellgewichts-, Patch- oder Messdatei wird
mitgeliefert. Kein Netzwerk, keine Aufnahme, keine Geräteausgabe.

## Vergleich der Farbentscheidung mit der tatsächlichen virtuellen DMX-Ausgabe

```sh
python3 -B -m JoLight.music_research.preview --synthetic
```

Dieser Befehl erzeugt ausschließlich 150 künstliche **Merkmalszeilen**,
keine Musik. Zwei Instanzen des vorhandenen JoLight-Brains und
LightingEngine vergleichen Referenz gegen begrenzte Motiv-Farbpalette;
beide erhalten identische Merkmale und nutzen exakt NullOutput. Kein
Engine-Thread wird gestartet. Die Ausgabe zählt insbesondere
`color_intent_changes`, `dmx_diff`, `fixture_dmx_diff` und
`color_intent_without_dmx_diff`, damit eine semantische Farbänderung
nicht irrtümlich mit tatsächlich veränderten DMX-Bytes gleichgesetzt wird.

Im reproduzierten synthetischen Test sind 70 Farbänderungen sichtbar
bei einer WashQ-Raumlichtrolle ohne überdeckendes Farbrezept, **0** bei
der Party-Rolle (Referenzrezept setzt seine eigene Farbe) und **0**
beim virtuellen Hazer. Hazer-Kanäle bleiben in jedem Frame Null. Das
ist ein konkreter Integrationsbefund, keine reale Lampenabnahme.
Die normale Rezept-/Ausgangslogik bleibt unverändert. Die bereits
öffentliche Farbüberblendung wirkt nur auf Primär-/Sekundärfarbe;
Bewegung, Intensität und Strobe bleiben identisch, und bei
Rhythmusdegradation wird der Overlay sofort verworfen.

Eigene bereits vorliegende private JSON-Aufnahmen lassen sich mittels
`--rows rows.json --events events.json --patch virtual-patch.json`
explizit lokale vergleichen. Die Python-Funktion `compare` bekommt
geordnete `{"now": ..., "features": {...}}`-Zeilen, die bekannte
`AudioFeatures`-Felder enthalten, und Ereignisse
`{"completion": ..., "kind": "motif", "event": {"end": ...,
"generation": ..., "id": ..., "kind": "repeat"}}`.
Weitere unterstützte Ereignisarten sind `key` (`key`, `end`) und
`context` (`norm`, `end`). Eine Invalidierung
`{"kind":"invalidate","completion":...,"event":{"generation":...}}`
lässt alle weiteren Ereignisse der beendeten Worker-Generation
unwirksam. Nur ein explizit virtueller, überschneidungsfreier
1-Universum-FixturePatch wird genutzt; kein Gerätescan und keine
bestehende Host-Konfiguration. Der Bericht bleibt lokal; für die
vollständige private Zeitleiste ist `--include-timeline` erforderlich.
Daten-/Zeilenlimit und strikte Zeitreihenfolge gelten auch für
explizite Eingaben.

`shadow.Shadow` führt eine diagnostische Taktphasenkonsistenz
unabhängig vom autorisierten Rhythmusweg nach. Allein eine von der
bestehenden Continuity bestätigte, zeitlich passende Beobachtung
zählt; kein vorausgesagter oder alter Beat kann als Cue dienen.

## Langsamere Beobachtungen

Der eigentliche Motif-Scanner läuft über die ursprüngliche
einzelne Request/Reply-Schnittstelle. Das optionale CLI
`python3 -B -m JoLight.music_research.slow_worker --audio local.npy --gallery local-gallery.json`
erfordert ausdrücklich eine eigene lokale Mono-float32-PCM-Datei
bei 24 kHz und eigenes lokales Merkmalsvorlagen-JSON. Es lädt keine
Dateien aus externen Quellen. Die JSONL-Eingabe besteht aus den
Feldern `seq`, `gen`, `end` (absolute Sampleposition); die Antwort
enthält `seq`, `gen`, `events` und `ms`. Nur abgeschlossene
200-ms-Fenster werden verarbeitet. Fehlende PCM-Intervalle setzen
den Scanner zurück, alte/tiefer generierte oder wiederholte
Requests werden abgelehnt. Ungültige Eingaben/Dekodierung stoppen
den Worker; keine künstliche Wiederholung.

Die ursprünglichen Key- und MusicFM-Fenster sind über explizit
bereitgestellte Inferenz-Callbacks nutzbar: Key 15 s bei 22050 Hz,
normalisierte PCM-Eingabe und 24 gültige Wahrscheinlichkeiten;
Kontext 4 s bei 24000 Hz und Tensorform 1×100×1024, nach außen
ausschließlich Norm statt Roh-Embedding. Der alte dynamische
`exec`-Loader wird nicht übernommen. Keine automatische
Modellsuche oder automatische Installation eines S-KEY/MusicFM
Modells; reale Modell- und Gewichtsprüfung bleibt separat.
Die lokalen Tests prüfen diese beiden Vertragsgrenzen mit künstlichen
Callbacks, nicht mit den vortrainierten Modellen.

```sh
python3 -B -m unittest discover -s tests -p 'test_jolight_research_preview.py' -v
python3 -B -m unittest discover -s tests -p 'test_jolight_research_slow_worker.py' -v
```

Eigene neue Software und Tests EUPL-1.2, diese Anleitung und
Quellenzuordnung CC-BY-SA-4.0.
