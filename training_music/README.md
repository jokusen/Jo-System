# JoLight – reproduzierbarer synthetischer Musikkorpus

Die drei ursprünglich in JoLight v1.8 entwickelten algorithmischen CC0-Testkompositionen sind jetzt als Quellcode verfügbar. Die generischen Akkorde, Rhythmen und Energieverläufe werden direkt aus mathematischen Signalen erzeugt, ohne Samples, fremde Aufnahmen oder Netzwerkzugriffe.

- Dinner: 84 BPM, ruhiger instrumentaler Verlauf
- Rock: 116 BPM, Verse/Break/Drop
- Party: 128 BPM, Groove/Break/Build/Drop

## Lokaler Test

Im Wurzelverzeichnis von Jo-System, in der normalen Python-Testumgebung:

```sh
python -m pip install -r JoLight/requirements-audio.txt
python -m training_music.generate_cc0_training_tracks /tmp/jolight-synthetic-corpus
python -m JoLight.music_corpus /tmp/jolight-synthetic-corpus
python -m JoLight.music_lab_batch /tmp/jolight-synthetic-corpus --split training
```

Der angegebene Zielordner muss neu sein (unter Windows entsprechend einen neuen lokalen Pfad angeben). Vorhandene Musikdateien und Manifeste werden nicht überschrieben. Bei einem Fehler kann ein unvollständiger neuer Ordner zurückbleiben; die vollständige Manifestdatei wird erst nach dem Rendern geschrieben. Die drei WAV-Dateien sind jeweils 30 Sekunden, mono, 48 kHz, PCM16. Das Original nutzt feste Zufallsseeds; bitgleiche Ergebnisse sind nicht über alle NumPy-/SoundFile-Plattformversionen garantiert.

Die erzeugten Dateien sind **synthetische Trainingsreferenzen**, keine unabhängige Validierung und kein Urteil über den musikalischen Geschmack. Der bestehende öffentliche Music Lab analysiert sie über den echten lokalen Audiopfad und rendert ausschließlich eine fiktive Referenzbühne. Keine Wiedergabe, Lampenausgabe, Netzwerk- oder Hardwaresteuerung.

Die WAV-Dateien werden lokal erzeugt und nicht mitgeliefert. Generatorcode: MIT (siehe Repository-Lizenz); die ursprünglichen drei eigenen Testkompositionen: CC0 1.0 gemäß ursprünglichem Manifest. [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Externe Musik, private Musikbibliotheken und historische Testdateien ohne zugeordneten Generator sind nicht Bestandteil dieses Pakets. Eigene lokale, rechtmäßig vorhandene Vergleichsaufnahmen können mit dem vorhandenen Music Lab und einem eigenen Manifest ausgewertet werden.
