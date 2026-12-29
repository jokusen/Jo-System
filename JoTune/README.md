# JoTune 0.1

Erster eigenständiger Mess- und Einstellassistent für REW + dbx DriveRack PA2.
Der ursprüngliche JoTune-Prototyp ist hier als zusammenhängender Quellstand
veröffentlicht: Oberfläche, FRD-Leser, REW-Client, Analyse, Laufzeitvergleich,
JSON-Export und Startdatei. Die private ursprüngliche Anlagenkonfiguration
wurde durch ein fiktives Beispiel ersetzt. Lizenz: [MIT](../LICENSES/MIT.txt).

## Start

Python 3.11 oder neuer mit Tk, eine eigene virtuelle Python-Umgebung und
die in `requirements.txt` angegebenen Pakete werden benötigt. Vom
Repository-Hauptordner:

```sh
python3 -m venv .venv-jotune
# Die eigene Umgebung mit deren Python verwenden (unter Windows entsprechend).
.venv-jotune/bin/python -m pip install -r JoTune/requirements.txt
.venv-jotune/bin/python -m JoTune.jotune.app
```

Unter Windows kann eine entsprechend eingerichtete Python-Umgebung
aus dem Ordner JoTune mit `python -m jotune.app` starten. Der
mitgelieferte Batch-Start installiert nichts automatisch.
Die optionale Angabe `--setup pfad-zum-privaten-profil.json` verwendet
eine eigene lokale Kopie der Struktur aus `config/setup.example.json`.
Die Beispielbänder sind nur Suchbereiche für die Analyse, **keine
Frequenzweichen- oder Lautsprechereinstellungen**.

- Offline: eigene REW-Exportdatei FRD/TXT laden (UTF-8, max. 2 MiB,
  2–12.000 streng aufsteigende positive Frequenzpunkte; zwei oder drei
  numerische Spalten, Dezimalpunkt oder Dezimalkomma, Kommentarzeilen
  mit `*`, `#` oder `;`). Nur vollständige gültige Phasenspalten
  werden übernommen. Unvollständige Phase bleibt unbekannt.
- REW 5.40: Die eigene lokale API manuell in REW aktivieren. Dann in
  JoTune “Mit REW verbinden” und eine vorhandene Messung auswählen.
  Der Original-Lesepfad verwendet ausschließlich die lokale HTTP-API
  (`127.0.0.1:4735`, keine Proxies oder Weiterleitungen), GET für
  Messlisten, Frequenzgang, Gruppendelay und Filter. Mess-IDs müssen
  eindeutig sein. Keine Messung, kein Generator und keine
  Konfigurations- oder Schreibbefehle werden gestartet. Die offizielle
  [REW-API-Dokumentation](https://www.roomeqwizard.com/help/help/html/api.html)
  beschreibt Float32-Daten in Big-Endian-Base64 und beide Frequenzachsen.
- Messrolle LOW, MID oder HIGH wählen und Analyse starten. Aus lokalen
  Überhöhungen werden ausschließlich begrenzte negative PEQ-Vorschläge
  berechnet (maximal 6 dB, bis zu acht separat liegende Filter).
  Null Filter bedeutet keine Vorschläge. Tiefe Einbrüche werden nicht
  hochgezogen. Die Heuristik simuliert keinen Lautsprecher und prüft
  keine tatsächlichen akustischen oder elektrischen Grenzwerte.
- Laufzeitvergleich: vorläufige Differenz der dokumentierten IR-Peakzeiten
  zweier Messungen. Nur mit gleicher Timing-Referenz und unveränderter
  Mikrofonposition interpretieren. Kein automatischer Delay-Abgleich.
- Vorschläge in eine **neue** JSON-Datei exportieren. Keine bestehende
  Datei überschreiben. Messdaten, Anlagenprofile und Ergebnisse privat
  halten. Der Export ist kein importierbares PA2-Geräteprofil.

## Test- und Entwicklungsstand

Die 0.1-Oberfläche bleibt ein früher Desktop-Prototyp; lokale Daten werden
nur nach Auswahl geladen. Ein neuer Messwert oder eine neue Rolle entwertet
die bisherige Empfehlung, auch bei fehlgeschlagenem Ladevorgang.
Einzelne ungültige Zeilen, nicht-endliche Werte, widersprüchliche
Datenachsen und mehrdeutige REW-IDs werden nicht stillschweigend in
vermeintlich gültige Messungen umgewandelt.

Die Regressionstests verwenden künstliche Frequenzgänge und einen echten
lokalen HTTP-Testserver mit künstlichen REW-Antworten. Sie prüfen
Dekodierung, FRD, Peakvorschläge, Laufzeitvergleich, Ablehnung von
Weiterleitungen/fremden Endpunkten sowie exklusiven Export. Die ursprüngliche GUI-Auswahlbehandlung liegt als unabhängige Callback-
Funktion vor und wird ohne Display oder Tk-Installation geprüft; Tk ist
nur für den Desktop-Start erforderlich. Eine tatsächliche
REW-/PA2-Installation, grafischer Desktop und physische Messung wurden
bei dieser Veröffentlichung nicht abgenommen.

```sh
python3 -m unittest discover -s tests -p test_jotune.py -v
```

Crossover-/Polaritäts-/Delay-Optimierung, Messwizard und Hardwaresteuerung
gehören **nicht** zum aktuellen Funktionsumfang. JoTune schreibt nicht an
den PA2 oder an REW. Prüfe jeden Vorschlag fachlich und messe nach, bevor
du Einstellungen manuell übernimmst.
