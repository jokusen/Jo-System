<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLamp Hybrid – Offline-Steuerung und Lampengruppen

Originalentwicklung vom 11.12.2026: 179-Kanal-RGBW-Frame-Encoder für
42 LEDs (6 × 7), MusicFire V0.1, erweiterter MusicFire-V0.2-Vertrag
und Planung von Lampengruppen. Das Paket verarbeitet AudioFeatures
aus dem vorhandenen JoLight-Modell; es greift nicht auf Audiohardware
oder Musikdateien zu. Es sendet keine Netzwerkpakete, programmiert keine
Geräte und enthält keine Firmware zum Flashen.

* `artnet_frame.py`: Encoder für logische Pixel, DMX-Frame und ArtDmx.
  Universum und Adresse müssen bewusst gewählt werden.
* `musicfire.py`: geglättete Audio-Energie, Frequenzbänder, Tempo,
  Beat- und Section-Information in Effektparameter.
* `musicfire_v02.py`: zusätzliche Parameter Höhe, Wind, Ausbreitung
  (CH12–14, CH15 = 0xA2, Modus 160). Nur nach explizitem, extern
  nachgewiesenem V0.2-Protokoll; kein Rückfall auf V0.1.
* `group_fire.py`: synchron, organisch oder räumliche Wellen,
  eindeutige Lampen-IDs, nicht überlappende Adressen und ausschließlich
  für die Gruppe reservierte Universen. Die übrigen Slots werden mit
  Null befüllt: keinesfalls gemeinsam mit fremden Fixtures nutzen.
* `jolamp_core.h` / `jolamp_v02.h`: reine C++17-Logik (kein
  WLED-Adapter), lokale Armierung, Dunkelzustand, 2,5-s-Lease,
  lokale Generation und Mailbox mit Dunkel-Priorität.

## Status und Grenzen

V0.2 ist ein Offline-Vertrag, keine Flash- oder Hardwarefreigabe.
Die Helligkeitsbegrenzung 28/255 stammt aus dem Versuchsaufbau und
beweist keine elektrische oder thermische Eignung. Die lokalen
Generationswerte sind keine Authentifizierung oder Netzwerk-Replay-
Abwehr. Der Adapter müsste insbesondere lokale Bedienung, exklusiven
Sender, atomare Mailbox, ausstehende Presets, alle WLED-Ausgabewege
und Startzustand tatsächlich absichern; weder dieser noch ein realer
Blackout-Nachweis ist enthalten. Ein expliziter Dunkelbefehl sperrt
den Managed-Vertrag; ohne erneute lokale Armierung wird nicht
automatisch freigeschaltet. Die Bibliothek sendet auch bei positivem
Ergebnis selbst nichts.

Aus dem Repository-Stamm: Python 3.11+, für den synthetischen
Audio-Pipeline-Test NumPy gemäß `JoLight/requirements-audio.txt`.

```sh
python -m unittest discover -s tests -p 'test_jolamp_*fire*.py'
python -m unittest discover -s tests -p test_jolamp_commissioning.py
python -m unittest discover -s tests -p test_jolamp_audio_pipeline.py
python -m unittest discover -s tests -p test_jolamp_hybrid_boundaries.py
g++ -std=c++17 -Wall -Wextra -Werror -pedantic JoLamp/hybrid/test_v02.cpp -o /tmp/jolamp_contract
/tmp/jolamp_contract
```

Der ursprüngliche Test der Audio-Pipeline nutzt ausschließlich
synthetisch erzeugte Signale und den bereits veröffentlichten
JoLight-Analysator. Der C++-Test umfasst 65.792 exhaustive Fälle
und weitere Zustands-, Zeit- und Mailboxfälle. Die Gruppenprüfung
enthält zehn virtuelle Lampen. Für die Veröffentlichung wurden
private Checkout-Abhängigkeiten durch die vorhandenen öffentlichen
Module ersetzt; Prüfdaten sind synthetisch. Unveränderte Original-
SHA256 und Zuordnung siehe [SOURCE_MANIFEST.json](SOURCE_MANIFEST.json).

Bei Regressionstests wurden vier Fehlerbereiche korrigiert:
nicht eindeutig aktivierte Gates, ungültige Beat-/Section-Werte,
Null-Master vor positivem Rampenstart sowie boolesche Adresswerte
im Encoder. Zusätzlich werden gerundete Nullwerte beim Anlauf nicht
als Dunkelbefehl codiert; nach positiver Ausgabe wird Null explizit
verriegelt. Die erweiterten Filter speichern ungerundete Zwischenwerte,
damit die Audio-Abtastrate das Filterziel nicht verfälscht. Der ursprüngliche EUPL-1.2(-or-later)-Hinweis bleibt
erhalten; neue eigene Änderungen EUPL-1.2. Kein externer WLED-Code,
private Gerätekonfiguration oder Produktionsdaten enthalten.
