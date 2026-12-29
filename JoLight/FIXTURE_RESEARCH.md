# Zusammenhängende Fixture-Forschung und Lernaufbau

Das vollständige ursprüngliche Planungs- und Auswertungsmodul
`fixture_research.py` ergänzt die öffentlich vorhandene Lernkette. Es
berechnet Suchpläne, Beam-Ziel und Messbereiche, bündelt synthetische
Messreihen und erstellt **Kandidaten**, keine bestätigten Geräteprofile.
Die vorhandene Profilsemantik in `research_hints.py` verweist auf
dieselbe Implementierung; es gibt keine zweite Hint-Tabelle.

`passive_learning_research.py` verbindet die vorhandene Research-
Auswertung und Kandidatenablage mit einem explizit übergebenen
CalCam-Provider. Ein Anbieter muss eine bereits vorbereitete
`calcam`-Schnittstelle mit `frame_id`, `lock_measurement()`,
`device_status()`, `read_fresh()`, `enable_auto()` sowie eine
`_calcam_identity()` und `capture()` bereitstellen. Die Bibliothek
öffnet selbst keine Geräte und stellt keine Kamera- oder Netzwerkadresse
bereit. Der Messpfad prüft Lock, tatsächliche Bildgeometrie, 8-Bit-BGR,
monoton steigende Frame-IDs und die unveränderte Referenzgeneration.
Bei fehlenden oder widersprüchlichen Daten müssen neue Referenzen
gebildet werden. Cleanup betrifft nur den Stream mit einem versuchten
Messlock.

`autonomous_learning_factory.py` setzt den vorhandenen Executor,
Planer und Knowledge-Speicher zusammen. Der erzeugte Executor nutzt
`NullOutput`; es erfolgt kein DMX-Ausgang und im Offline-Modus keine
Übernahme in produktives Fixture-Wissen. Ohne Beobachtungsprovider
kann ein Plan vorbereitet, aber kein Lernlauf gestartet werden.

**Offline-Grenze:** Die rohen Forschungspläne enthalten auch Reset-,
Strobe- und Programmwerte, sind ausdrücklich keine Ausgabeerlaubnis
und dürfen nicht an einen realen Ausgang übergeben werden. Nebel-
und Lüfterinteraktionen sind ohne separate ausdrückliche Freigabe
ausgeschlossen. Die bestehenden strengeren Freigaberegeln des
Executors bleiben unverändert. Es werden weder aktive Kamera-/DMX-
Dienste gestartet noch Hardware, reale Optik, Geräte-Identität oder
produktive Lernfreigabe abgenommen.

```bash
python3 -m pip install -r JoLight/requirements-audio.txt -r JoLight/requirements-camera-opencv.txt
python3 -m unittest discover -s tests -p test_fixture_research.py -v
python3 -m unittest discover -s tests -p test_passive_learning_research.py -v
python3 -m unittest discover -s tests -p test_calcam_research_samples.py -v
python3 -m unittest discover -s tests -p test_autonomous_learning_factory.py -v
```

Die Tests nutzen ausschließlich künstliche Messreihen und explizite
Testadapter. Sie prüfen insbesondere den Hazer-Schutz auch bei
Interaktionsplänen, Messlock und Frame-Frische, den Referenzverlust
nach ungültigen Werten sowie den Abbruch ohne ungenutzte Kamera.
