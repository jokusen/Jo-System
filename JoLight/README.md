# JoLight / JoStage: Offline-Demo

**Desktop:** Die ursprüngliche Hauptoberfläche mit lokalen Audio-, Show-, Patch-, Raum- und Laborfunktionen ist in [DESKTOP.md](DESKTOP.md) beschrieben. Standalone-Start mit explizitem privaten Arbeitsordner, optionaler fester Art-Net-Route und ohne automatische Hardwareaktivierung.

Die Demo zeigt, wie künstliche Musikmerkmale in eine Einschätzung der Musikstruktur und in abstrakte Lichtvorgaben übersetzt werden. Sie spielt keine Musik ab, steuert keine Lampen und sendet weder DMX noch Netzwerkanfragen.

Aus dem Hauptordner starten, mit Python 3.10 oder neuer. Es sind keine zusätzlichen Python-Pakete nötig.

```sh
python3 -m JoLight.demo
```

Die Ausgabe enthält 20 Zeitpunkte mit Abschnitt, Konfidenz, Farben, Intensität und weiteren abstrakten Szenenwerten. Das Beispiel ist kein vollständiger Simulator und enthält weder Geräteprofile noch eine Live-Ausgabe.

- `models.py`: Eingabewerte und semantische Lichtvorgaben.
- `structure.py`: Erkennung der Musikstruktur aus vorgegebenen Merkmalen.
- `scenes.py`: Regeln zur Anpassung der Szenenwerte.
- `demo.py`: Beispieldaten, Verarbeitung und JSON-Ausgabe.

Die Python-Dateien dieses Moduls stehen unter der [MIT-Lizenz](../LICENSES/MIT.txt).

## Raumgeometrie: Lichtstrahl und Hindernisse

`collision.py` und `avoidance.py` sind die geometrischen Berechnungen aus der JoLight-Entwicklung, jetzt ohne private Raum- oder Geräteprofile verfügbar. Sie arbeiten ausschließlich mit Koordinaten und Quadern in Metern, auch um die Z-Achse gedrehten Objekten. Kein DMX, keine Netzverbindung und keine Hardwarezugriffe.

Beispiel mit einer fiktiven Wand:

```python
from types import SimpleNamespace as NS
from JoLight.collision import beam_visibility
from JoLight.avoidance import find_clear_target

wall = NS(id="wall", name="Wand", type="box", x=4, y=3, z=0,
          width=.4, depth=.2, height=2.5)
room = NS(objects={"wall": wall})
zone = NS(x=2, y=4, width=4, depth=2)
origin = (4, 1, 2)
print(beam_visibility(room, origin, (4, 5, 0)))
xy, hit, changed = find_clear_target(room, origin, (4, 5), zone)
print(xy, changed)
```

Der ursprüngliche virtuelle Strahl trifft die Wand; die Suche liefert einen nahegelegenen freien Punkt in der Zielzone. Falls kein solcher Punkt gefunden wird, bleiben der ursprüngliche Treffer und Zielpunkt erhalten. Die Berechnung modelliert nur eine Linie und vereinfachte Geometrie, keine echte Strahlbreite, Photometrie, Körpererkennung oder Sicherheitseinrichtung. Nicht als Freigabe zur Bewegung realer Geräte oder zur Beleuchtung von Personen verwenden.

Test: `python3 -m unittest discover -s tests -p test_jolight_beam_geometry.py -v`.

## Szenenrezepte: Farben und Bewegung pro Musikabschnitt

`recipes.py` und `teacher.py` enthalten die ursprüngliche semantische Rezept- und Profilberechnung aus JoLight. Ein Rezept wählt anhand von Szene, Musikabschnitt und abstrakter Lampenrolle Farben, Positionsmuster und Skalierungsfaktoren. Es gibt keine Geräteadressen, DMX-Ausgabe oder Netzwerkzugriffe.

Ein eigenständiges Beispiel ohne Dateien oder Geräte:

```python
from JoLight.models import ShowIntent
from JoLight.recipes import ColorPreset, PositionPreset, Recipe, RecipeLibrary, RecipeEngine

library = RecipeLibrary(
    {"blue": ColorPreset("blue", (0, 40, 255), (40, 80, 255))},
    {"fan": PositionPreset("fan", "fan_out")},
    [Recipe("Chorus wash", "Demo", ("chorus",), ("wash",),
            color="blue", position="fan", intensity_scale=.8,
            strobe_scale=0, haze_scale=0)],
)
intent = ShowIntent(scene="Demo", section="chorus", intensity=.75)
result = RecipeEngine(library).resolve(intent, ["wash"])
print(result.recipe, result.primary, result.position, round(result.intensity, 2))
```

Erwartet: `Chorus wash (0, 40, 255) fan_out 0.6`.

`RecipeLibrary.from_root(root)` kann eigene vertrauenswürdige lokale JSON-Dateien unter `presets/library.json` und `recipes/library.json` laden; optionales Overlay `config/learned_recipes.json` oder die explizite Umgebungsvariable `JOLIGHT_RECIPE_OVERLAY`. Es werden keine privaten Produktionsrezepte, Kalibrierungen oder Lernstände mitgeliefert. `TeacherLibrary` stellt abstrakte Profilvorgaben bereit, etwa die Anzahl Takte für einen Look. Rezeptwerte und Profilvorgaben sind keine Sicherheitsgrenzen; Live-Ausgabe, Stroboskop und Hazer sind nicht Bestandteil dieses Offline-Moduls.

Test: `python3 -m unittest discover -s tests -p test_jolight_recipes.py -v`.

## Virtuelle 3D-Raumansicht

Der vorhandene Tk-Renderer (`venue3d.py`) und die Objektbibliothek (`venue_objects.py`) sind mit einem künstlichen Raumbeispiel verfügbar. Das Beispiel zeigt zwei virtuelle Strahlen, davon einen mit einem geometrischen Wandtreffer. Es nutzt die vorhandene Kollisionserkennung, keine echten Geräteprofile.

Auf einem Desktop mit Python 3.10+ und installiertem Tkinter (unter Linux ggf. das Distributionspaket python3-tk):

```sh
python3 -m JoLight.venue_demo
```

Linke Maustaste ziehen: Ansicht drehen. Rechte Maustaste ziehen: verschieben. Mausrad: zoomen. Doppelklick: Kamera zurücksetzen. Das Beispiel ist keine vollständige Raumplanung oder photometrische Simulation, sondern eine vereinfachte 3D-Vorschau; keine Geräte oder Netzverbindungen.

Die automatisierten Tests prüfen Kameramathematik, Objektvorlagen, den synthetischen Treffer und die Canvas-Zeichenaufrufe ohne Desktopfenster. Eine grafische Abnahme auf einem Desktop steht noch aus.

Test: `python3 -m unittest discover -s tests -p test_jolight_venue.py -v`.

## JoLight-Kern: Musikmerkmale in Lichtvorgaben übersetzen

`brain.py` enthält die bestehende regelbasierte JoLight-Kernlogik (`LightingBrain`), die öffentliche Struktur- und Profilberechnung tatsächlich miteinander verbindet. Automatische Moduswahl, Takt-/Abschnittswechsel, Farben und abstrakte Lichtwerte werden aus vorgegebenen `AudioFeatures` berechnet. Die Rolle einer Leuchte wird anschließend mit dem vorhandenen `SceneEngine` berücksichtigt. Es handelt sich nicht um das vollständige Live-System.

```sh
python3 -m JoLight.brain_demo
```

Der Befehl erzeugt 20 JSON-Datensätze mit jeweils Grundvorgabe sowie den Varianten Tisch-/Partylicht. Die ersten Merkmale sind ruhig, die letzten energiereich; der Modus wechselt von Dinner zu Party. Das Tischlicht bleibt unbewegt. Kein Mikrofon, kein Netzwerk, keine Ausgabe an Geräte. Eine explizit übergebene lokale JSON-Datei kann bei Aufruf von `feedback()` persönliche Präferenzfaktoren speichern; im Beispiel wird nur ein temporärer Pfad verwendet. Keine privaten Präferenzen werden mitgeliefert. Abstrakte Strobe- und Haze-Werte sind keine Freigabe zur realen Ausgabe.

Test: `python3 -m unittest discover -s tests -p test_jolight_brain.py -v`.

## Audiomerkmale aus einer eigenen WAV-Datei

`audio.py` enthält den bestehenden AudioAnalyzer aus JoLight. Er berechnet Pegel, relative Bass-/Mitten-/Hochtonanteile, spektralen Fluss und eine regelbasierte Beat-/Temposchätzung. Der neue lesende Dateieinstieg verarbeitet 16-Bit-PCM-WAV (mono oder stereo, 8–192 kHz) blockweise:

```sh
python3 -m pip install -r JoLight/requirements-audio.txt
python3 -m JoLight.audio_file "beispiel.wav"
```

Jede Zeile enthält einen JSON-Datensatz mit Zeit in Sekunden seit Dateibeginn. Die Datei wird nur gelesen. Bei einem Fehler endet die Auswertung mit Status 2; möglicherweise bereits ausgegebene Zeilen sind dann nur ein unvollständiges Ergebnis. Es werden weder Audiodateien noch private Musiklisten mitgeliefert, keine Dateien übertragen und keine Mikrofone oder Lampen geöffnet. Die optionalen Methoden für Systemaudio und Mikrofone in `audio.py` sind nicht Teil dieses Tests; hierfür fehlen noch echte Geräteabnahmen. Die einfache Beat-Schätzung ist eine Referenzbasis, keine validierte Erkennung für beliebige Musik oder ein Ersatz für die laufende Musikforschung. Die Tests verwenden ausschließlich erzeugte PCM-Signale.

Test mit NumPy: `python3 -m unittest discover -s tests -p test_jolight_audio.py -v`.

## Feedback und JoLight-Referenzrezepte

Unter [examples/recipe_reference](examples/recipe_reference) stehen nun die unveränderten allgemeinen Ausgangsrezepte für Dinner, Rock, Party und Arbeitslicht bereit: 14 Rezepte, 10 Farb- und 9 Positionspresets. Sie sind abstrakte Showparameter, keine überprüften Geräteprofile oder Sicherheitsgrenzen. Keine lokalen Lern-Overlays, persönlichen Bewertungen, Musik oder Raumdaten sind enthalten. Die JSON-Referenzdateien stehen unter MIT.

`taste.py` enthält den bestehenden lokalen Feedbackspeicher und die Bewertungsfunktion. Damit können Entwickler vergleichen, welche Rezeptvariante einer Rückmeldung besser entspricht. Beispiel mit einem temporären Feedbackspeicher:

```python
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from JoLight.taste import TasteStore, taste_score

root = "JoLight/examples/recipe_reference"
with TemporaryDirectory() as temp:
    path = str(Path(temp) / "taste.json")
    with patch.dict(os.environ, {"JOLIGHT_RECIPE_OVERLAY": str(Path(temp) / "absent.json")}):
        store = TasteStore(path, root=root)
        store.add_event("movement_too_much", "Party", "drop", ["Party Drop"])
        baseline, _ = taste_score(root, {}, path)
        calmer, _ = taste_score(root, {"Party Drop": {"movement_scale": .55, "speed_scale": .55}}, path)
        print(baseline, calmer)
        assert calmer > baseline
```

Der Score ist ein Vergleich der semantischen Präferenz, kein Qualitäts- oder Sicherheitsnachweis einer realen Show. Die Auswertung schreibt keine Änderungen an den Rezepten und aktiviert keine Geräte. Für eigene Bewertungen einen expliziten privaten Pfad verwenden; `add_event()` und `clear()` verändern die Feedbackdatei. Wie der bestehende Rezeptloader erwartet das Modul vertrauenswürdige lokale JSON-Daten und ist nicht für fremde/unvalidierte Eingaben oder gleichzeitige Schreiber vorgesehen. Notizen und Feedbackhistorien können persönliche Informationen enthalten; nicht mitveröffentlichen. Das vollständige automatische Lernverfahren ist noch nicht Teil dieses Releases.

Test: `python3 -m unittest discover -s tests -p test_jolight_taste.py -v`.

## VisionLab: mehrere Kamerabeobachtungen auswerten

`vision_fusion.py` ist die bestehende, geräteunabhängige Vorher-/Nachher-Auswertung aus JoLight. Der Aufrufer liefert bereits erhobene Helligkeits- und Qualitätsmerkmale. Das Modul verknüpft Beobachtungen anhand der Kamera-ID, gewichtet die Qualität und liefert pro Kamera nachvollziehbare Belege. Ein starker Helligkeitsanstieg unterstützt die angenommene Lichtreaktion, ein starker Rückgang widerspricht ihr. Fehlende, fehlerhafte oder stark widersprüchliche Beobachtungen bleiben unaufgelöst.

Ein ausführbares Beispiel mit fiktiven Kameras:

```python
from JoLight.vision_fusion import fuse_fixture_observations

def frame(camera, brightness, quality=1.0):
    return {"camera_id": camera, "frame_valid": True,
            "quality": quality, "features": {"brightness": brightness}}

before = [frame("a", .1), frame("b", .2)]
after = [frame("a", .6), frame("b", .7)]
decision = fuse_fixture_observations(before, after)
print(decision.outcome.value, decision.confidence, decision.contributor_ids)
conflict = fuse_fixture_observations(before, [frame("a", .6), frame("b", .05)])
print(conflict.outcome.value)
```

Erwartet: `supported 1.0 ('a', 'b')` und `unresolved`. Standardmäßig beträgt die geforderte Helligkeitsänderung 0,02 bei vergleichbar skalierten Eingaben. Qualität kann explizit als normierter Wert von 0 bis 1 übergeben oder aus vorhandenen Bildqualitätsmerkmalen abgeleitet werden. Ein ausdrücklich gesetzter, nicht numerischer oder nicht endlicher Qualitätswert wird als ungültig behandelt und erhält kein Stimmgewicht; fehlende Werte in einfachen Legacy-Beobachtungen behalten den bisherigen Standard. Bei Kamera-Beobachtungen mit Gesundheitsmerkmalen erwartet die Schärfeheuristik die rohe Laplace-Varianz (einheitlich durch 100 normiert, bei 1 begrenzt), keinen bereits normierten Schärfewert. Der Aufrufer muss echte, frische, eindeutig zugeordnete Beobachtungspaare mit eindeutigen IDs, gleicher Messskala und kontrollierter Belichtung bereitstellen. Die Funktion selbst prüft weder zeitliche Zuordnung noch Kausalität, erfasst keine Kamerabilder und identifiziert keine Leuchten. Ein hoher Score ist kein kalibrierter Wahrscheinlichkeitswert und kein Nachweis mechanischer oder optischer Sicherheit; nicht zur Freigabe einer Hardwareaktion einsetzen. Keine Produktionsbilder oder Kalibrierdaten enthalten.

Test: `python3 -m unittest discover -s tests -p test_jolight_vision_fusion.py -v`.

## Semantische Raumplanung

`spatial.py` enthält das vorhandene Raum-/Zonenmodell und die virtuelle Kalibration samt Bewegungs- und Abdeckungsmetriken, getrennt von der privaten DMX- und Kamera-Integration. `spatial_planner.py` übersetzt die bereits öffentlichen ShowIntent-Positionsmuster in Zielpunkte und normierte Pan-/Tilt-Werte. Die Leuchtenreferenz benötigt nur Name und Seite, keine Kanalzuordnung.

```sh
python3 -m JoLight.spatial_demo
```

Der künstliche Raum enthält einen Lautsprecher im direkten Strahl. Das bestehende Ausweichverfahren sucht einen alternativen Zielpunkt; die Ausgabe zeigt ursprüngliches und geplantes Ziel, normierte Achsen und geometrische Metriken. Ohne nachgewiesenen freien Ersatz bleibt der ursprüngliche Treffer erhalten (obstacle_avoided=false). Die lineare virtuelle Kalibration, Begrenzung der Achsenwerte und Hindernisheuristik sind keine mechanischen oder optischen Sicherheitsnachweise. Insbesondere können Achsenbegrenzungen den tatsächlichen modellierten Zielpunkt verändern. Keine Freigabe zur Bewegung realer Geräte. `RoomModel.load(path)` erwartet explizit ausgewählte vertrauenswürdige lokale JSON-Raumdaten mit positiven, endlichen Abmessungen; keine private Raumdatei wird mitgeliefert. Die Metriken setzen eine regelmäßige Abtastung mit positivem fps voraus und sind keine physischen Motor- oder Lichtmessungen.

Test: `python3 -m unittest discover -s tests -p test_jolight_spatial_planner.py -v`.

## Fixture Knowledge: Gerätewissen nachvollziehbar speichern

`fixture_knowledge.py` enthält den bestehenden geräteunabhängigen Wissensspeicher aus VisionLab. Er trennt Modell- und Einzelgerätewissen, versieht Beobachtungen mit Herkunft, Zeitpunkt und Profil-/Algorithmusidentität und hält widersprüchliche bzw. veraltete Erkenntnisse fest. Der JSON-Speicher unterstützt Schema-Migration, Wiederladen und atomaren Dateiaustausch. Keine Hardware wird geöffnet.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from JoLight.fixture_knowledge import Capability, ChannelRange, Coverage, Evidence, FixtureIdentity, FixtureKnowledgeStore

with TemporaryDirectory() as temp:
    path = Path(temp) / "knowledge.json"
    identity = FixtureIdentity("Example", "Synthetic Mover", "11ch", 11)
    store = FixtureKnowledgeStore(path)
    knowledge = store.create(identity, profile_fingerprint="example-profile", algorithm_fingerprint="example-algorithm")
    knowledge.record_observation("dimmer", Capability.DIMMER,
        Evidence("synthetic", "linear", .7, coverage=Coverage((0, 64, 255))),
        location=ChannelRange(8))
    store.save()
    fact = FixtureKnowledgeStore.open(path).query(identity, "dimmer")
    print(fact.state.value, fact.confidence, fact.executable_authorization)
```

Erwartet: `suspected 7000 False`. Auch bei explizit bestätigten Erkenntnissen bleibt die Ausgabeautorisierung immer falsch. Die Vertrauenswerte und Bestätigungsflags werden vom Aufrufer geliefert, nicht unabhängig verifiziert. Nur vertrauenswürdige lokale Daten und eigene Speicherpfade verwenden. Die Datei enthält möglicherweise private Gerätekennungen, Messwerte, Notizen und Referenzen; solche Daten nicht mitveröffentlichen. Das Modul ist keine manipulationssichere Belegsignatur oder Freigabe zur DMX-Ausgabe. Keine tatsächlichen Gerätekonfigurationen, Lernarchive oder Kameradaten enthalten.

Test: `python3 -m unittest discover -s tests -p test_jolight_fixture_knowledge.py -v`.

## Eigene Raumscans importieren

`scan_import.py` übernimmt den bisherigen lokalen Import von OBJ-Vertices, PLY-Punktwolken (ASCII und binär, skalare Vertex-Eigenschaften, Vertex-Daten zuerst) und den unterstützten RoomPlan-JSON-Strukturen. Es erzeugt eine vereinfachte Raumgeometrie mit virtuellen Objekten in Metern; Punktwolken werden über den gesamten Indexbereich mit erhaltenen Koordinatenextrema gesampelt und in Zellen zusammengefasst. RoomPlan übernimmt die positive X/Z→X/Y-Drehung und erhält relative Höhen auch bei negativen Weltkoordinaten; die Raumgrenzen berücksichtigen gedrehte Objektgrundrisse. Bei mehrdeutigen verschachtelten Transform-Matrizen ohne unterscheidbare Translation wird Apples Spaltenformat angenommen.

```sh
python3 -m JoLight.scan_import eigener-scan.ply --up-axis Y --output neuer-raum.json
```

Der Befehl erzeugt ausschließlich eine neue Datei und überschreibt weder Scan noch vorhandene Raumdatei. Y oder Z kann für OBJ/PLY als Hochachse angegeben werden; RoomPlan nutzt die eigene Koordinatenkonvention. Der öffentliche `RoomModel.load("neuer-raum.json")` kann die Geometrie laden. Die Raumdimensionen werden grob geschätzt und auf Mindestwerte gesetzt; Eingaben müssen in Metern vorliegen. Verwende vertrauenswürdige eigene lokale Dateien (maximal 64 MiB; OBJ und PLY maximal eine Million Vertices). OBJ-Zeilen mit Leerzeichen oder Tabs werden vollständig erfasst; beschädigte Vertex-Koordinaten und unvollständige Vertex-Zeilen brechen den Import ab, statt die Raumgrenzen unbemerkt zu verkleinern. Fehlerhafte RoomPlan-Geometrielisten werden ebenfalls als Importfehler behandelt. Andere PLY-Layouts und beschädigte Vertexdaten werden abgewiesen. Die importierten Hindernisse sind geometrische Näherungen: insbesondere vereinfachte Geometrie, unvollständige Scans und Stichproben können die Abmessungen oder Sichtbarkeit verfälschen; keine automatische Sicherheitsfreigabe. Private Raumscans und erzeugte Raumdateien nicht veröffentlichen. Keine Kamera-, Netzwerk- oder Hardwareausgabe.

Test: `python3 -m unittest discover -s tests -p test_jolight_scan_import.py -v`.

### Korrekturen an der virtuellen Zielgeometrie

Bühnen- und Raum-Wash-Muster nutzen ihre tatsächlich gewählte Zone auch für die Begrenzung und Hindernissuche. Die inverse Kalibrierung bleibt auf die konfigurierte Fixture-Zone bezogen, passend zur Rückrechnung; entsprechend bezieht sich die Kennzahl `target_zone_hit_pct` weiterhin auf diese konfigurierte Zone. Beschleunigung wird nur aus vollständig besetzten Glättungsfenstern geschätzt; `target_accel_sample_count` nennt die Zahl der dafür nutzbaren Differenzen (0 bedeutet keine Messbasis, nicht gemessene Nullbeschleunigung).

Test: `python3 -m unittest discover -s tests -p test_jolight_spatial_review.py -v`.

## Lokale 3D-HTML-Vorschau

`venue3d_report.py` übernimmt die bestehende perspektivische SVG-Vorschau ohne den privaten Simulator und ohne Tkinter. Sie verbindet die öffentlichen Raum- und Planungsmodule: links die gewünschten virtuellen Ziele, rechts die aus den normierten Pan-/Tilt-Vorgaben zurückgerechneten Ziele mit erneuter Hindernisprüfung. Ein Treffer wird rot markiert, ohne einen Boden-Lichtkreis vorzutäuschen.

```sh
python3 -m JoLight.venue3d_report --output demo.html
```

Die neue HTML-Datei lokal im Browser öffnen. Das künstliche Beispiel zeigt einen Treffer vor der Planung und keinen danach. Für einen eigenen vertrauenswürdigen Raum (z. B. aus dem Scanimport):

```sh
python3 -m JoLight.venue3d_report --room neuer-raum.json --output raumvorschau.html
```

Alternativ kann die vorhandene kombinierte lokale Patch-/Raum-Kopie aus dem
Desktop-Editor verwendet werden:

```sh
python3 -m JoLight.venue3d_report --setup setup-vorschau.json --pattern cross --output kreuz-vorschau.html
```

Dieser Weg nutzt dieselben validierten Patchdaten wie Music Lab und Virtual
Venue: Seitenrollen links, Mitte und rechts fließen in Kreuz-/Fächermuster ein.
Nur aktivierte bewegliche Leuchten werden modelliert. Deaktivierte Geräte,
manuelle Hazer/Lüfter, Leuchten ohne Pan/Tilt und nicht zugeordnete Raumposen
erzeugen keine modellierten Strahlen. Der Bericht weist die Ausschlusszahlen
des Patches aus. Fehlende oder widersprüchliche Bewegungsposen und unbekannte
Seitenrollen werden abgewiesen. Die Vorschau zeigt normalisierte virtuelle
Ziele, keine physisch kalibrierten oder invertierten DMX-Werte. Im
Raum-only-Modus ohne Patch ist die Seitenrolle für alle Posen weiterhin Mitte.

Ohne virtuelle Leuchten wird nur die Geometrie angezeigt. Mit explizit hinterlegten `FixturePose`-Daten können Positionsmuster via `--pattern` und Phase via `--phase` variiert werden. Die Vorschau enthält keine Live-DMX-Frames, kein echtes Lichtmodell, keine Netzwerkverbindung und keine Gerätefreigabe. Vorhandene Dateien werden nicht überschrieben; Raumdaten und daraus erzeugte Berichte können privat sein.

Test: `python3 -m unittest discover -s tests -p test_jolight_venue_report.py -v`.

## Lokale Kamera-Warnungen auswerten

`runtime_diagnostics.py` enthält die bestehende JoLight-Warnungsanalyse der nativen Kamerabibliotheken als eigenständiges, rein lesendes Werkzeug. Es zählt JPEG-Warnungen mit zusätzlichen Bytes (Anzahl, Summe, Maximum) und MSMF-Warnungen zum Kameraindex. Keine Kamera, kein Netzwerk, kein Mitschnitt und keine Änderung am Protokoll.

```sh
python3 -m JoLight.runtime_diagnostics eigenes-kameraprotokoll.log
```

Der Befehl liest eine ausdrücklich angegebene lokale Textdatei (maximal 2 MiB) und gibt nur JSON-Zähler und die Eingabegröße aus. Bei fehlender oder zu großer Datei meldet er einen Fehler statt Nullwerte vorzutäuschen. Die Zähler erkennen ausschließlich die beiden bekannten Meldungsmuster, nicht alle Kamerafehler. Mehrere Meldungen können zum selben Bild gehören; die Anzahl ist weder eine Bildfehlerrate noch eine Qualitätsbewertung. Keine echten Protokolle veröffentlichen. Die automatische Windows-Stderr-Erfassung und die Geräteintegration bleiben separat.

Test: `python3 -m unittest discover -s tests -p test_jolight_runtime_diagnostics.py -v`.

## Geräteprofile und virtuelle Kanalwerte

`fixtures.py` und `generic_profiles.py` enthalten die bisherige JoLight-Kanalberechnung: fünf eingebaute Geräteprofile (SpotOne, WashQ, Crown FX, Superfly und Hazer), benutzerdefinierte JSON-Profile, 8-/16-Bit-Kanalwerte und einfache Patch-Adressprüfung. Hier werden die Daten nur offline berechnet. Es gibt keinen DMX-/Art-Net-Sender und keine Verbindung zu einem Gerät.

```sh
python3 -m JoLight.fixture_demo
```

Der Aufruf verbindet die bestehende semantische Showlogik mit einem virtuellen Spot (11 Kanalwerte) und einem virtuellen RGBW-Tischlicht (5 Kanalwerte). Die 20 künstlichen Merkmalszeitpunkte durchlaufen Dinner bis Party; im letzten Datensatz beträgt der Tischlicht-Masterkanal 64 von 255. Stroboskop, Nebel und Accent sind für diese Vorschau auf null gesetzt. Keine Audioaufnahme und keine Ausgabe an Geräte.

Die [generische Beispieldefinition](examples/fixture_reference/EXAMPLE_generic_rgbw_par.json) ist absichtlich deaktiviert. Eigene Profile und Patch-Dateien sind nur aus vertrauenswürdigen lokalen Quellen zu lesen. Die bestehende Profilbibliothek verwendet ein globales Register und überspringt einige fehlerhafte Profil-Dateien; die Prüfung erkennt insbesondere überlappende Adressen und Bereiche oberhalb Kanal 512, ist aber keine vollständige Prüfung unbekannter Geräteprofile. Kanalbelegungen und als `safe_value` bezeichnete Werte sind Modellannahmen und keine nachgewiesenen sicheren Hardwarezustände. Die Hazer-Berechnung ist lediglich ein bestehender Mapper; in JoStage darf Nebel nur manuell und über die separate betriebliche Freigabekette ausgelöst werden. Die Vorschau darf nicht direkt an physische Geräte gesendet werden. Die produktive Ausgabe, Blackout- und Freigabelogik sind nicht Bestandteil dieses Ausschnitts.

Test: `python3 -m unittest discover -s tests -p test_jolight_fixture_profiles.py -v`.

### Korrekturen an der Showlogik und Geräteprofilen

Die Rezeptwahl verwendet für alle Kandidaten dieselben Rollen, auch wenn sie als Iterator übergeben wurden. Leere Filter sind allgemeine Fallbacks, nicht spezifische Treffer. Eine explizite Rückmeldung kann auch in einer lokalen Datei ohne Verzeichnispfad gespeichert werden. Der erste Beat nach Eintritt in einen Drop bleibt auch dann als Abschnittswechsel erkennbar, wenn der Eintritt zwischen Beats lag. Arbeitslicht behält eine statische Position ohne Beat-Akzente.

Generische Pan/Tilt-Profile übernehmen statische Zielwerte ohne Phasenoszillation; explizite Pan/Tilt-Ziele haben Vorrang. UV-Kanalwerte folgen der Intensität (bei generischen Profilen ohne separate Masterdimmer-Berechnung). Beim Crown FX werden bei Intensität null auch UV, Ring und Strobe-Anforderungen auf null gesetzt. Der Ring ist im bestehenden Mapper binär, kein proportionaler Dimmer. Diese Ergebnisse betreffen ausschließlich die virtuelle Kanalberechnung, nicht geprüfte physische Gerätefunktionen oder Freigaben.

Test: `python3 -m unittest discover -s tests -p test_jolight_core_review.py -v`.

## Komplette virtuelle Frameberechnung und Show-Simulation

`offline_frames.py` übernimmt den bisherigen Rendering-Kern (semantische Rollen, optionales Rezept, Raumplanung, geglättete Bewegung und Zielkoordinaten, bestehende Geräteprofile). Er berechnet im Speicher ein virtuelles Universum mit 512 Kanalwerten und dekodiert die bekannten Profile für die Auswertung. Der echte Ausgabethread, Gerätezugriffe, Freigaben und Blackout-Betriebslogik gehören nicht dazu. Die virtuelle Nullanzeige ist ausdrücklich kein physischer Blackout. Nebel wird in dieser Offline-Berechnung nicht angefordert.

`simulator.py` verwendet die bisherigen vier deterministischen Szenarien und die bestehende Teacher-Bewertung, mit zwei fiktiven Leuchten und einer fiktiven Raumgeometrie:

```sh
python3 -m JoLight.simulator --output neuer-simulationsbericht.json
```

Der lokale JSON-Bericht (Version `offline-preview-v2`) enthält 5.160 Frames als Auswertungsgrundlage (30 Hz, 172 s), vier Szenarien, berechnete Bewegungs- und Intensitätskennzahlen, virtuelle Zielzonen und Hindernisse, Einzelprüfungen und Teacher-Scores. Die Beat-Zähler (`beat_events`) folgen den aufeinanderfolgenden Beat-Indizes; im 48-s-Rock-Szenario bei 120 BPM sind es 96. `intent_metrics` und `section_means` bleiben Diagnosewerte vor Geräte-/Rollen-/Rezeptauflösung. `show_metrics` bewertet die je Leuchte endgültig aufgelösten semantischen Vorgaben (ohne Hazer); die tatsächlichen virtuellen Kanal- und Geometriekennzahlen stehen separat in `fixtures`. Vollständig dunkle Vorgaben bestehen die Show-Prüfung nicht. `resolved_section_instances` hält gleichnamige Abschnitte getrennt. Eigene Szenarien müssen lückenlos und chronologisch geordnete Abschnitte haben. Jeder Break mit Vorgänger wird relativ zum unmittelbar vorherigen Abschnitt bewertet; nur ein direkt folgender Drop erhält einen zusätzlichen Drop-Kontrastwert. Die Masterintensität wird nach Rollen und Rezepten angewandt. Die einzelnen Kanalframes bleiben im Speicher; der Bericht enthält Kennzahlen und geometrische Stichproben, keine Audiodateien. Vorhandene Berichte werden nicht überschrieben; Rückgabecode 2 bedeutet, dass mindestens ein Bewertungskriterium nicht erfüllt ist. Standardmäßig verwendet die Vorschau die öffentliche Basis-Teacher-Logik ohne persönliche Lernwerte oder Rezept-Overlay. Ein explizites `RecipeEngine`-Objekt kann an `run_simulation(patch, room, recipes=...)` übergeben werden.

Alle Ergebnisse beruhen auf numerischen, künstlichen Audio-Merkmalen, nicht auf aufgenommener Musik oder einem echten Lichtaufbau. Die Szenario-Bewertung akzeptiert nur die fünf vorhandenen eingebauten Profile mit passendem Decoder; unvollständig dekodierbare generische Profile bekommen keinen Score. Der bekannte Kanaldecoder, die virtuellen Raummaße und Bewertungsgrenzen sind Näherungen. Ein guter Score misst die Modellkriterien im Beispiel, nicht die Qualität realer Shows und nicht die Zulässigkeit einer echten DMX-Ausgabe. Keine Live-Ausgabe, keine Gerätefreigabe, keine privaten Lern- oder Kameradaten.

Test: `python3 -m unittest discover -s tests -p test_jolight_offline_simulator.py -v`.

### Öffentliche Weiterentwicklung

Für die hier freigegebenen Offline-Komponenten (Modelle, Audioanalyse, Strukturtracker, Szenen, Kernlogik, Rezepte/Profile, Geräteprofil-Kanalberechnung, virtueller Rendering-Kern und Show-Simulation, Feedbackbewertung, Fusion von Kamerabeobachtungen, lokale Kamera-Warnungsanalyse, Raumgeometrie/-ansicht, semantische Raumplanung, Fixture Knowledge, Raumscanimport und HTML-Raumvorschau) sollen neue fachliche Änderungen in diesem öffentlichen Ordner mit Tests und Pull Requests erfolgen. Die private Geräteintegration, lokalen Einstellungen, Messungen und Betriebsnachweise bleiben separat. Die bestehende Installation wird dadurch nicht automatisch aktualisiert; deren Anbindung an die öffentlichen Komponenten ist ein eigener noch offener Schritt.

## Geschmacksbewertungen als lokalen HTML-Bericht ansehen

Der vorhandene Taste-Lab-Bericht fasst gespeicherte semantische
Nutzerbewertungen nach Art, Szene und Recipe zusammen. Die Bewertung
der vorgelegten Recipe-Variante verwendet dieselbe Score-Funktion wie
`taste_score` (0–100), einschließlich der Recipe-Standardwerte.

```sh
python3 -B -m JoLight.taste_report eigene-geschmacksdaten.json --output neuer-taste-bericht.html
```

Eingabe ist eine vertrauenswürdige lokale Kopie einer vorhandenen
TasteStore-JSON-Datei (Version 1, höchstens 500 Events, je bis zu 128
Recipe-Snapshots mit den acht semantischen Feldern). Die mitgelieferte
neutrale Referenzbibliothek ist voreingestellt. Für die eigene Bibliothek
`--recipes eigene-recipe-bibliothek.json` verwenden; eine separat zu
bewertende Variante lässt sich mit `--overlay eigene-variante.json`
angeben (Schema `{"overrides":{"Recipe-Name":{"movement_scale":0.55}}}`).
Ohne explizite Variante wird kein Overlay geladen, auch nicht aus der
Umgebung. Hier wird rein semantisch verglichen, nicht anhand tatsächlich
gerenderter Presets oder Lichtausgabe; ein Score ist weder
Lichtqualitätsnachweis noch Hardwarefreigabe. Die angegebenen
Recipe-Bewertungen im Score werden separat von der Gesamtzahl angezeigt.

Nur die eigene neue Ausgabedatei wird geschrieben, nichts überschrieben
oder am bestehenden TasteStore bzw. an Recipes verändert. Eingabedateien
(maximal 2 MiB je Datei), ungültige oder unvollständige Snapshots werden
geprüft, ungültige Eingaben ergeben Code 2. Numerische Skalen müssen
endlich und im Bereich 0–10 sein. Keine Quellenpfade oder persönlichen
Notizen in der HTML-Datei, alle angezeigten Bezeichnungen werden als
Text maskiert; trotzdem können Szenen- oder Recipe-Namen persönlich
sein und der Bericht bleibt privat. Keine Geräte, kein Netzwerk.

## Räumlichen Simulationsbericht als Draufsicht öffnen

Der vorhandene räumliche JoLight-Bericht ist jetzt an das öffentliche
`offline-preview-v2`-Format des Simulators angebunden. Er liest bereits
gespeicherte simulierte Frames und Raum-Zonen, ohne die Geräte oder
Simulation erneut zu starten.

```sh
python3 -B -m JoLight.simulator --output neuer-simulationsbericht.json
python3 -B -m JoLight.spatial_report neuer-simulationsbericht.json --output neue-draufsicht.html
```

Die Simulation liefert eine neue JSON-Datei mit vier fiktiven Szenarien;
der zweite Befehl erzeugt ausschließlich eine neue lokale HTML-Datei.
Diese im Browser öffnen. Bei einem im Bericht gemeldeten geometrischen
Treffer endet der rote Strahl am Trefferpunkt (Kreuz statt Zielring).
Blau kennzeichnet ein virtuelles Ziel ohne gemeldeten Treffer, grau eine
Leuchtenposition ohne Zielgeometrie. Die Darstellung verwendet keine
tatsächlichen Lichtfarben. Trefferanteile, Raumüberschreitungen,
Blockierungsanteile, Zieltempo, Beschleunigung und abgedeckte 0,5-m-Zellen
werden aus den gespeicherten Kennzahlen übernommen. Ohne gemessene
Beschleunigungsstichprobe steht "nicht gemessen" statt 0 m/s².
PASS/FAIL und Teacher-Score sind Aussagen des gespeicherten Berichts,
keine unabhängige Neubewertung. Die Momentaufnahmen sind keine
vollständige Objektszene; der Bericht enthält keine Objektgeometrie.

Eingabe reguläre lokale UTF-8-JSON-Datei bis 8 MiB, höchstens 32 Szenarien,
je 128 Momentaufnahmen und 128 Leuchten, bis 128 Zonen. Der Renderer
prüft die verwendeten Felder und lehnt widersprüchliche Treffer,
ungültige Kennzahlen sowie doppelte JSON-Schlüssel ab. Er erzeugt keine
fehlenden Daten. Exit 0 bedeutet lokal erzeugter Bericht, nicht
bestandenes Szenario; Exit 2 bedeutet ungültige Eingabe oder kein
geschriebener vollständiger Bericht. Bestehende Dateien werden nicht
überschrieben. Keine Skripte oder externe Ressourcen in der HTML-Datei;
keine Netzverbindung, keine DMX-Ausgabe, keine Gerätefreigabe. Eigene
geometrische Daten und Ergebnisse privat halten. Reale Kalibrierung,
Photometrie und Sicherheitsprüfung bleiben separat.

### Recipe-Tournament als rein virtuelle Vergleichsprüfung

Der vorhandene JoLight-Recipe-Trainer funktioniert jetzt mit der öffentlichen
Referenzbibliothek und dem Offline-Simulator, ohne persönliche Dateien oder
ein aktives gelerntes Overlay:

```sh
python3 -B -m JoLight.recipe_learning --generations 1 --candidates 2 --seed 90421
```

Der Trainer verändert ausschließlich semantische Rezeptparameter (Intensität,
Bewegung, Geschwindigkeit, Akzent und Strobe-Skalierung) in einem temporären
Kandidaten im Arbeitsspeicher sowie zugelassene Farb-/Positionspresets.
Originale Rezeptidentitäten, Rollen, Szenen, Prioritäten und Haze-Skalierung
bleiben unverändert. Standardmäßig kein Zugriff auf Audioaufnahmen oder
persönliche Geschmacksdaten; kein Zugriff auf Geräte, Konfigurations-Overlays
oder DMX-Ausgaben.

Verglichen werden die vier Standard-Szenarien und die vier vorhandenen
abweichenden synthetischen Songformen bei identischem 30-fps-Zeitraster.
Die ursprüngliche synthetische Fitnessformel bleibt erhalten. Nur Kandidaten
mit bestandenen **Simulationsprüfungen** und besserer Fitness werden als
Vorschlag ausgewählt. Identische Kandidaten verwenden vorhandene
Auswertungsergebnisse, statt nochmals alle Szenarien zu simulieren.
Optional kann der Trainer einen ausdrücklich angegebenen lokalen Music-Lab-Korpus
einbeziehen:

```sh
python3 -B -m JoLight.recipe_learning --training-root /pfad/zum/lokalen/korpus --generations 1 --candidates 2
```

Der Korpus verwendet das bereits dokumentierte Manifest unter
`training_music/manifest.json`. Nur Titel mit `use_for_training: true`
werden mit den jeweiligen Kandidatenrezepten tatsächlich analysiert.
Die Originalformel gewichtet Standard/Simulation-Vergleich/gewichtete
Audio-Scores/schlechtesten Einzelwert mit 42/28/24/6 Prozent.
Die virtuellen Prüfungen müssen bestanden sein und jeder Trainings-Score
mindestens 82 erreichen; fehlende oder unbewertete Titel brechen den Lauf ab.
Dasselbe Manifest und dieselben Dateimetadaten werden vor und nach jeder
Audioanalyse abgeglichen (kein kryptografischer Inhalts- oder Rechtebeleg).
Vergleichsaufnahmen werden nicht dekodiert. Der Bericht enthält nur
aggregierte Audio-Scores und Rezeptvorschläge, keine Titel oder Pfade;
kein automatisches Übernehmen in die aktive Konfiguration.
Auch ein vollständig bestandener Lauf ist kein realer Lampentest oder
unabhängiger Musikvergleich.

Das vorhandene Taste-Lab-Feedback kann ebenfalls ausdrücklich lokal
einbezogen werden. Dieselbe validierte, einmal eingelesene semantische
Feedback-Kopie wird für Basis und alle Kandidaten verwendet. Die Originalformel
mischt den Geschmacks-Score mit zehn Prozent in die Fitness (90 Prozent
bisherige Fitness, vor den Fehlerabzügen); bestandene virtuelle Prüfungen
und die Mindestwerte der Audioauswertung bleiben zwingend.
Nicht zuordenbare Recipe-Snapshots werden nicht bewertet und als fehlende
Zuordnung erkennbar, statt als null Punkte zu gelten. Keine implizite
Suche im Benutzerprofil, keine Änderung der Feedback-Datei.

```sh
python3 -B -m JoLight.recipe_learning --taste-feedback private-taste.json --html-output neuer-privater-bericht.html
```

Der ursprüngliche Tournament-HTML-Bericht ist damit auch für den öffentlichen
Trainer verfügbar. Der optionale HTML-Pfad muss neu sein; die Ausgabe
enthält Basis/Final-Kennzahlen, ausgewählte Generationen und vorgeschlagene
Overrides, aber keine persönlichen Notizen, Musikdateien oder Quellpfade.
`--taste-feedback` und `--training-root` können kombiniert werden.
Der Bericht bleibt privat; er ist keine aktivierbare Konfiguration und
belegt keine tatsächliche Lampenwirkung.

Die Vergleichsszenarien werden zur Auswahl verwendet und sind daher
keine unabhängige Validierung. Die Ausgabe sind nachvollziehbare
`suggested_overrides`, Einzelscores und Auswahlentscheidungen, keine
automatische Aktivierung. Exit 0 bedeutet die finalen virtuellen Checks
sind bestanden, nicht die Eignung für einen realen Saal oder eine
physisch sichere Ausgabe. Reale Musik- und Lichtakzeptanz bleiben getrennt.

### Music Lab: vorhandene semantische Bewertung ohne Audio-Ausgabe

Die bisherige Music-Lab-Bewertung für Bewegung, Helligkeit, Lookwechsel,
Akzent-/Strobe-Anforderungen, erkannte Abschnittstypen, BPM und virtuelle
Reset/Auto/Sound-Treffer ist als eigenständige Offline-Auswertung nutzbar.
Sie verwendet die mitgelieferten Teacher-Referenzprofile und die ursprüngliche
Score-Formel. Sie benötigt lediglich ausdrücklich bereitgestellte
Analysekennzahlen, keine Musikdateien und keine Geräte.

```sh
python3 -B -m JoLight.music_lab eigene-analyse.json
```

Beispiel für einen rein synthetischen Eingabedatensatz (keine Messung):
```json
{
  "training_only": true,
  "tracks": [{
    "reference": {
      "expected_mode": "Rock", "expected_bpm": 120,
      "expected_sections": ["verse", "chorus"], "use_for_training": true
    },
    "metrics": {
      "duration": 30, "analysis_blocks": 600, "detected_bpm": 120,
      "movement_mean": 0.145, "intensity_mean": 0.465,
      "accent_duty_pct": 6.3, "strobe_request_duty_pct": 0,
      "look_changes_per_min": 8, "sections": {"verse": 300, "chorus": 300},
      "unsafe_hits": 0
    }
  }]
}
```

`training_only: true` wertet nur Trainingseinträge aus; `false` nur die
explizit nicht als Training markierten Einträge. Das ist keine unabhängige
Validierung der Auswahl. Fehlende Messzusammenfassungen werden mit
`metrics: null` angegeben. Zu kurze Analysen (maximal 1 Sekunde oder 20
Blöcke) erhalten keinen Score. Leere/fehlende Auswertungen können weder den
Gesamttest noch die künstlerischen Checks bestehen. `average_score` ist der
Mittelwert der tatsächlich bewerteten Einträge; bei `complete: false` ist er
nur ein Teilwert. Null BPM bedeutet keine Erkennung, nicht 0 Fehler.
Null unerlaubte Treffer und die Strobe-Schwelle sind Softwarekriterien aus
den gelieferten Daten, kein Nachweis sicherer Lichtausgabe.

Eingabe: lokale JSON-Datei bis 4 MiB, keine zusätzlichen Felder oder
doppelten Schlüssel; Abschnittszahlen entsprechen den Analyseblöcken.
Keine Musikdateien, Titellisten, personenbezogene Daten, automatisches
Lernen, Speicherung, Netz- oder Hardwarezugriff. Exit 0 bedeutet
erfolgreiche Auswertung; die Ergebnisse stehen in den JSON-Statusfeldern.
Exit 2 bedeutet ungültige Eingabe. Eigene Messdaten bleiben privat.

### Music Lab: lokale WAV-Datei bis zur virtuellen Lichtbewertung

Die ursprüngliche Music-Lab-Analyse verbindet jetzt den vorhandenen WAV-Leser,
AudioAnalyzer, LightingBrain, die Referenzrezepte, den OfflineFrameRenderer
und die bestehende Bewertungsfunktion. Eine eigene, rechtmäßig vorhandene
PCM-WAV-Datei (16 Bit, mono/stereo, 8–192 kHz) lässt sich ohne Audio- oder
Lichtausgabe unmittelbar auswerten:

```sh
python3 -B -m JoLight.music_lab_wav eigene.wav --mode Rock --bpm 120 --section verse --section chorus
```

BPM und Abschnittstypen sind optionale Referenzwerte. Der Bericht enthält
echte aus der Datei berechnete Analyseblöcke, Beat-/BPM-Schätzungen,
semantische Rezept-, Bewegungs-, Helligkeits- und Strobe-Anforderungen,
virtuelle Reset/Auto/Sound-Treffer und die vorhandene Softwarebewertung.
Standardmäßig verwendet er die fiktive Referenz-Patchung; keine aktive
Lernkonfiguration, keine physischen Geräte, keine Netzverbindung. Die
Prozentwerte sind blockbezogene Anforderungen, keine gemessenen realen
Lichtzeiten. Ein nach Mono-Mischung exakt stummes Signal erhält keinen Score.
Zu kurze Analysen sind unbewertet, beschädigte Dateien werden abgewiesen.
Grenzen: 20 Minuten, 192 MiB und 100.000 Analyseblöcke pro Datei.
Keine Audiodateien, Pfade oder Titel werden in den Bericht übernommen.
Der Test belegt weder tatsächliche Musiksynchronität noch physische Sicherheit.

#### Eigene virtuelle Aufbaukopie

Wie im ursprünglichen Music Lab kann die Auswertung den eigenen
virtuellen Aufbau berücksichtigen, ohne eine aktive Konfiguration zu öffnen.
Wähle explizit eine lokale JSON-Kopie mit den Feldern `patch` (Patch-Objekt)
und `room` (Raum-Snapshot, wie beim öffentlichen Raumeditor).
Das vollständig fiktive [Beispiel](examples/music_lab_setup_copy.json)
zeigt das Format:

```sh
python3 -B -m JoLight.music_lab_wav eigene.wav --mode Rock --setup-copy aufbau.json
python3 -B -m JoLight.music_lab_batch eigenes-arbeitsverzeichnis --split comparison --setup-copy aufbau.json
```

Die Kopie verwendet die vorhandenen geprüften Softwareprofile, eine
virtuelle DMX-Universums-Patchung und gültige Raumgeometrie. Bewegliche
Leuchten benötigen ihre passende Raumposition. Deaktivierte Geräte und
Hazer/Lüfter (manuell) werden nicht ausgewertet; reine statische Aufbauten
haben kein Bewegungsniveau. Kein aktiver Patch, Kamera, gelernter Override,
fremde Profilbibliothek oder Gerät wird geladen. Bei ungültiger oder fehlender
expliziter Kopie gibt es keinen stillen Rückfall auf die Referenz. JSON
`setup_scope` und `fixture_counts` unterscheiden gewählten Aufbau und
Referenz, ohne private Leuchten-/Raumnamen oder Quelldateipfade auszugeben.
Das ist eine virtuelle Bewertung, keine Validierung eines realen Aufbaus.

Herkunft dieser wiederhergestellten Originalfunktion: private
JoLight-Entwicklungsquelle `jolight/music_lab.py`, Stand
`bb7b10a2e935562137fdf4a150cdab294e90ebc0`, SHA256
`5d7eec53f2028f40b37625cd9686a1508df44cbcfeae2bc7bdf03b4128bf582b`.
Dort lud `analyze_track` die lokale Patchung und Raumgeometrie; die öffentliche
Version nutzt dieselbe vorhandene interpretierte Semantik, aber nicht die
impliziten privaten Pfade, den unbeschränkten Audio-Cache oder eine Live-Engine.
Software und Tests dieser Ergänzung: EUPL-1.2; Beispiel/Dokumentation CC-BY-SA-4.0.

### Music Lab: ganzen lokalen Musikkorpus bewerten

Die vorhandene Stapelauswertung nutzt das private Manifest wie der
Korpusstatus, die reale Dateidekodierung und dieselbe virtuelle Pipeline.
Die Manifest-Markierung `use_for_training` legt ausdrücklich fest, welchem
Bestand eine Datei angehört. Es wird genau ein Bestand verarbeitet:

```sh
python3 -m pip install -r JoLight/requirements-audio.txt
python3 -B -m JoLight.music_lab_batch eigenes-arbeitsverzeichnis --split comparison
(umask 077; python3 -B -m JoLight.music_lab_batch eigenes-arbeitsverzeichnis --split training --html > music-lab.html)
```

Mit --html entsteht statt JSON ein lokaler statischer HTML-Bericht.
Die optionale --setup-copy gilt für sämtliche Titel dieses Durchlaufs;
auch der HTML-Bericht kennzeichnet ausdrücklich die gewählte Aufbaukopie.
Unterstützt werden PCM-WAV wie oben sowie FLAC, OGG, MP3 und AIFF, soweit
der lokale SoundFile/libsndfile-Decoder das Format unterstützt. Maximal
zwei Kanäle, 8–192 kHz; blockweise Mono-Mischung bei nativer Abtastrate,
dieselben Datei- und Analysegrenzen wie oben. M4A wird als nicht unterstützt
ausgewiesen. Ein gültiger Decoder-Rückgabewert beweist nicht die vollständige
Integrität einer Aufnahme, insbesondere bei verlustbehafteten Formaten.
Dateien und Manifest sollten während der Auswertung unverändert bleiben.

Fehlende, leere, nicht reguläre, nicht unterstützte, fehlerhafte, stumme
oder zu kurze Dateien bleiben mit eigenem Status unbewertet. Identische
Datei-Inodes werden auch über beide Bestände hinweg ausgeschlossen.
Das beweist keine Dublettenfreiheit auf Aufnahmeebene. Die ursprüngliche
arithmetische Durchschnittsbewertung enthält nur tatsächlich bewertete
Dateien und ist bei unvollständigem Bestand lediglich ein Teilwert.
Ein leerer oder unvollständiger Bestand kann nicht bestehen.
Der Bericht enthält lokale IDs und Kennzahlen, keine Titel, Pfade,
Quell-URLs oder Audioinhalte. Keine Downloads, keine automatische
Korpusänderung, kein Lernen und keine physischen Geräte.

### Music Lab im Desktop

Im öffentlichen JoLight-Desktop öffnet **Music Lab** ein eigenes Fenster
mit einer vom aktuellen Patch und Raum abgetrennten Sitzungskopie.
Wähle eine eigene lokale Audiodatei (WAV, FLAC, OGG, MP3 oder AIFF je nach
Decoder) oder den Ordner mit `training_music` und dem Manifest; für den
Korpus ist Training oder Vergleich ausdrücklich auszuwählen. Eine
vorhandene JSON-Zusammenfassung kann weiterhin bewertet werden.
Die Dateianalyse läuft im eigenen lokalen Offline-Prozess, lässt sich
abbrechen und zeigt den Bericht an. Der vollständige JSON-Bericht kann
unter einem neuen Namen gespeichert werden; bestehende Dateien bleiben
unverändert. Für eine geänderte Aufbaukopie das Fenster neu öffnen.
Kein Audio-Abspielen, keine Netzverbindung, keine Geräteausgabe und
keine automatische Änderung von Lernwerten oder aktiven Einstellungen.

Die Desktop-Einstiege stellen vorhandene Funktionen der ursprünglichen
`jolight/app_ui.py` wieder her (Original-SHA256
`e415e42107e20800f5c049364dc65fdf68750dd39252915e750d0101117c2a29`),
angepasst an die öffentlichen, rein virtuellen Module.

### Bibliotheksübersicht für Rezepte und Fixtureprofile

Die vorhandenen Recipe- und Fixture-Berichte liegen als gemeinsame,
statische HTML-Übersicht vor. Der Bericht zeigt alle mitgelieferten
14 semantischen Rezepte, Farb- und Positionspresets sowie die fünf
eingebauten Softwareprofile. Die separat mitgelieferte deaktivierte
RGBW-PAR-Beispieldefinition wird ausdrücklich als Vorschau angezeigt,
einschließlich der angegebenen Kanäle und deklarierten Rückfallwerte
(Standard 0 bei fehlendem Wert).

```sh
python3 -B -m JoLight.library_report bibliothek.html
```

Die neue HTML-Datei in einem vorhandenen vertrauenswürdigen Verzeichnis
erstellen und lokal im Browser öffnen; vorhandene Dateien werden nicht
überschrieben. Die Ansicht zeigt die Rezeptfaktoren für Intensität,
Bewegung, Geschwindigkeit, Akzent, Strobe und Haze sowie Priorität und
semantische Rollen. Die Farbflächen sind Vorschauen, kein Farbabgleich.
Bei eigenen bereits geladenen Python-Bibliotheken kann
`render_library_report(library, profiles)` eine HTML-Zeichenkette erzeugen;
die ausdrücklich übergebenen Objekte werden nicht verändert. Eigene
Bibliotheken und Ergebnisse privat halten.

Die Standardübersicht liest nur die mitgelieferten Referenzdateien, keine
gelernten Overrides, keine installierte Patch-Liste und keine lokale
QXF/GDTF-Bibliothek. Sie verändert die globale Profilregistrierung nicht,
rendert keine DMX-Frames, aktiviert keine Profile und steuert weder
Lampen noch Hazer. Deklarierte Kanäle/Faktoren sind keine physische
Vorführung oder Sicherheitsabnahme.

### QLC+-Fixturedefinitionen als Importvorschau

Der vorhandene QXF-Importer ist nun als rein lesende, lokale Vorschau
verfügbar. Er zeigt die Modi, Kanalnummern, ursprünglichen
Wertebereiche und vorgeschlagenen semantischen Zuordnungen
(z. B. Dimmer, RGB, Pan/Tilt, Strobe, Farb- und Goborad).

```sh
python3 -B -m JoLight.fixture_import eigene-definition.qxf
```

Der JSON-Bericht wird auf der Standardausgabe angezeigt. Die Zuordnungen
sind Heuristiken, die vor einer tatsächlichen Geräteintegration geprüft
werden müssen. Unbekannte Kanäle bleiben als solche gekennzeichnet;
`unverified_default` ist ausdrücklich **kein** sicherer DMX-Wert.
Jeder Modus ist deaktiviert und hat `hardware_verified: false`.
Der Bericht ist kein aktivierbares Geräteprofil. Es gibt keine
Registrierung aktivierter Profile, Netz- oder DMX-Ausgabe. Eine optionale
Speicherung deaktivierter Vorschauen ist unten beschrieben.

Unterstützt werden einfache UTF-8-QXF-Dateien (bis 1 MiB, 32 Modi,
512 lückenlos nummerierte Kanäle pro Modus) einschließlich des leeren
FixtureDefinition-DOCTYPEs. Andere DTD/Entity-Deklarationen, ungültige
Wertebereiche und mehrdeutige Kanalnummern werden abgewiesen. Komplexe
und mehrteilige Geräte sind noch nicht Bestandteil dieser Vorschau.
Eigene Definitionen und Berichte bleiben lokal.

### GDTF-Gerätedateien als Importvorschau

Auch die vorhandene GDTF-Auswertung ist über denselben lokalen Befehl
erreichbar:

```sh
python3 -B -m JoLight.fixture_import eigene-definition.gdtf
```

Der Bericht zeigt die expliziten DMX-Offsets der einfachen Modi,
erkannte Attribute (z. B. Dimmer, RGBW, Pan/Tilt), zusätzliche Bytes,
nicht zugeordnete Nummern und die Anzahl nicht ausgewerteter virtueller
Kanäle. Mehrdeutige oder noch nicht unterstützte Kanalattribute werden
nicht als bestätigte Funktion ausgegeben. Ein erkannter Pan-/Tilt-Kanal
mit zwei Bytes erhält eine vorläufige Grob-/Fein-Zuordnung.
Die GDTF-Vorschau ist deaktiviert, keine aktivierbare Profil-Datei.
Auch der deklarierte Rückfallwert 0 ist nicht sicherheitsgeprüft.

Nur einfache Modi für DMXBreak 1 ohne Geometriereferenzen werden
unterstützt. Keine vollständige Auswertung von Geometrie, komplexen
Kanalfunktionen, Kanalbereichen, 3D-Modellen oder Gobodateien.
Es wird ausschließlich die eindeutige `description.xml` im
Archivwurzelverzeichnis gelesen (Archiv bis 32 MiB/2048 Einträge,
XML bis 1 MiB, bis 32 Modi). Keine Extraktion, keine DTD oder
Entity-Deklarationen, kein Laden anderer Dateien, keine Registrierung
oder Ausgabe an Geräte. Eigene Herstellerdateien und Ergebnisse
bleiben lokal.

### Lokale Fixture-Importdateien und Prüfbericht speichern

Der ursprüngliche JoLight-JSON-Import und die Speicherung je Gerätemodus
sind jetzt mit dem öffentlichen QXF/GDTF-Importer verbunden:

```sh
python3 -B -m JoLight.fixture_import eigene-definition.json --export-dir neue-fixture-vorschauen --html-output neuer-importbericht.html
```

Derselbe Befehl funktioniert mit QXF und GDTF. Die JSON-Eingabe
(bis 1 MiB) enthält die bestehende JoLight-Profilstruktur mit
`key`, `channels` und `mapping`. Kanalnummern, deklarierte Bytebereiche,
Semantik und unbekannte oder unzugeordnete Felder bleiben prüfbar.
Doppelte Kanalnummern, ungültige Dateinamenkennungen und widersprüchliche
Rückfallwerte werden abgelehnt. Ein übergebener `safe_value` wird
als `unverified_default` dokumentiert, nicht als bestätigter sicherer
Ausgangswert. Auch angeblich aktivierte oder geprüfte importierte
Profile werden ausschließlich zu deaktivierten Vorschauen.

`--export-dir` speichert alle erkannten Modi in einem ausdrücklich
neuen privaten Ordner. `--html-output` erzeugt den bisherigen
Fixture-Importbericht mit ungeprüften Kanälen und Warnungen in einer
neuen Datei. Beide Optionen sind unabhängig optional. Vorhandene
Dateien werden nicht überschrieben; ein unterbrochener Export kann
einen Teilordner hinterlassen. Reimport zur erneuten Prüfung ist möglich.
Der bestehende generische Profil-Lader lehnt Vorschau-Schemata bzw.
explizit hardware-unverifizierte Profile selbst bei versehentlich
aktiviertem `enabled` ab. Eine qualifizierte Gerätezuordnung und
tatsächliche Lampen-/Sicherheitsprüfung sind separate Arbeitsschritte.
Es erfolgt keine Registrierung, Steuerung oder automatische Freigabe.
Eigene Herstellerdateien und Vorschauen privat und lokal halten.

Im öffentlichen Patch-Fenster öffnet **Profil importieren (Vorschau)**
denselben vorhandenen Importer. Der Modus lässt sich wählen und Kanäle,
Rückfallwerte, nicht zugeordnete Felder und Warnungen erscheinen als
lokale ungeprüfte JSON-Vorschau. Einzelne Modi können ausschließlich
als neue deaktivierte JSON-Dateien exportiert werden; alternativ ein
neuer HTML-Gesamtbericht. Die bestehende Profilbibliothek und der Patch
bleiben unverändert. Damit steht die ursprüngliche Import-/Modusauswahl
wieder im Desktop zur Verfügung, ohne die ursprüngliche automatische
Registrierung oder das Überschreiben aktiver Geräteprofile.
Original `jolight/patch_editor.py` (bb7b10a2), SHA256
`fbdd9aa2e1604b35b0a1c03d8de9e3d3200079c85545ade9058deb242ba1f8d5`.


### Eigenen Music-Lab-Korpus vorbereiten

Die lokale Korpusverwaltung aus JoLight prüft die vorhandene
Manifeststruktur und die benannten Dateien, ohne Musik abzuspielen,
zu kopieren oder herunterzuladen. Lege in einem eigenen privaten
Arbeitsverzeichnis `training_music/manifest.json` und darunter
`training_music/audio/` mit deinen rechtmäßig vorhandenen Dateien an.

**Fiktiver** Manifesteintrag (keine Musikdatei enthalten):

```json
{"tracks":[{"id":"test-a","title":"Eigenes Beispiel",
  "filename":"test-a.wav","use_for_training":false,
  "expected_mode":"Rock","expected_bpm":120,
  "expected_sections":["break","drop"],
  "redistribute_with_jolight":false,"license":"unknown"}]}
```

```sh
(umask 077; python3 -B -m JoLight.music_corpus eigenes-arbeitsverzeichnis > korpusstatus.json)
```

`use_for_training` muss ausdrücklich true oder false sein. Pro Eintrag
enthält der Bericht die ID, einen Dateistatus und das mit
`JoLight.music_lab` kompatible `reference`-Objekt. Für die spätere
Auswertung mit eigenen Offline-Messwerten lässt sich dieses Objekt
unverändert übernehmen. Fehlende, leere, nicht reguläre und mehrere
Einträge derselben beobachteten Dateiidentität werden getrennt
angezeigt; Dateinamen mit Verzeichniswechsel oder doppelte IDs werden
abgewiesen. Vorhandene Dateien sind nur als vorhanden, nicht als
abspielbar oder gleiche/verschiedene Aufnahmen bestätigt.

Keine unabhängige Validierung allein durch die Training-/Vergleichs-
Zuordnung, keine Rechteprüfung aus Lizenztexten oder booleschen Angaben.
Keine Audiodaten, privaten Pfade oder Quellen-URLs im Status; selbst
IDs und Referenzdaten können privat sein. Die Ausgabe nicht öffentlich
hochladen. Der Befehl liest nur das explizit gewählte, während der
Prüfung unveränderte lokale Verzeichnis und keine Musikdateiinhalte;
keine Änderung der Lichtsteuerung.

## Patchplanung und Raumzuordnung ohne Geräteausgabe

`setup_model.py` übernimmt die bestehende JoLight-Setup-Logik für die
fünf eingebauten Profiltypen, Rollen, freie DMX-Adressbereiche und
Fixture-Positionen. Es prüft Überschneidungen, Kanalgrenzen und mehrdeutige
Namen, zeigt fehlende/überzählige Raumpositionen und unbekannte Zielzonen.
Deaktivierte Geräte reservieren keinen Kanal. Eine ungültige Bearbeitung
verändert das Modell nicht mehr; beim Umbenennen bleibt die zugeordnete
Position erhalten.

Beispiel für einen ausdrücklich angegebenen lokalen JSON-Schnappschuss:

```json
{
  "patch": {"fixtures": [{"name": "Demo A", "profile": "superfly_5", "address": 1}]},
  "room": {"fixtures": [], "zones": [{"name": "room"}]},
  "suggest_profile": "superfly_5"
}
```

```sh
python3 -B -m JoLight.setup_model setup-demo.json
```

Die Vorschau meldet den nächsten freien Startkanal 6 und die fehlende
Raumposition. Die Python-Klasse `SetupDocument(patch_raw, room_raw)`
erlaubt zusätzlich `upsert_fixture(item, old_name=None, pose=None)` als
transaktionale Bearbeitung **nur im Arbeitsspeicher**. Ein gültiger Patch
ist noch kein Nachweis echter Geräte-, Kanal- oder Sicherheitsfunktionen.
Die Vorschau unterstützt nur die fünf mitgelieferten Profile und
Universe 1; keine importierten Profile, Raumgeometrieprüfung,
Geräte-Kalibrierung, produktive Speicherung oder DMX-Ausgabe.
Die CLI akzeptiert eine explizite vertrauenswürdige lokale JSON-Datei
(maximal 1 MiB); es werden keine Konfigurationen entdeckt oder verändert.
Die Ausgabe kann private Raumnamen, Koordinaten und Gerätezuordnungen
enthalten und sollte lokal bleiben.

Test: `python3 -m unittest discover -s tests -p test_jolight_setup_model.py -v`.

## Testprofil vor einer Geräteprüfung offline auswerten

`test_models.py` und `test_profiles.py` übernehmen die bestehenden
JoLight-Testprofiltypen, den Profilparser und die Auswahl aktivierter
Geräte ohne ausgeschlossene Profile. Das Modul kombiniert sie mit der
vorhandenen Patch-Prüfung aus `setup_model.py`. Es zeigt angeforderte
Geräte, Kamerarollen, Testkategorien und fehlende Raumpositionen, ohne
einen Test zu starten. Leere Auswahlen, Hazer in der angeforderten
Auswahl und Abweichungen von zentraler Ausgabe oder vollständiger
Kameraabdeckung werden ausdrücklich vermerkt.

Fiktives `testprofil.json`:

```json
{
  "schema": "jolight.test-profile/v1",
  "profile_id": "demo",
  "version": 1,
  "fixtures": {"include": "all", "exclude_profiles": ["hz200_2"]},
  "cameras": {"required_roles": ["calcam"], "allow_degraded": false},
  "output": {"backend": "configured", "universe": 1, "require_central_output": true},
  "safety": {"safe_dimmer_percent": 5, "initial_pan_tilt_offset_deg": 0},
  "power": {"backend": "none"},
  "tests": {"movement": false, "autonomous_learning": false}
}
```

```sh
python3 -B -m JoLight.test_profiles testprofil.json setup-demo.json
```

Für `setup-demo.json` kann das Beispiel aus der Patchplanung verwendet
werden. Nur die fünf mitgelieferten Profile und Universe 1 werden
unterstützt. Wie im ursprünglichen V1-Format werden nicht angegebene
Testkategorien als angefordert angezeigt; die Vorschau startet sie
**nicht**. Der Parser akzeptiert nun echte JSON-Booleans und ganze
Zahlen statt stillschweigender Umwandlungen wie `"false"` zu wahr
oder einer Dezimalzahl zu einer Ganzzahl. Unbekannte Felder und doppelte
Einträge werden abgewiesen. Profil- und Setup-Dateien sind explizite,
vertrauenswürdige lokale Eingaben (bis 64 KiB bzw. 1 MiB).
Exitcode 0 bedeutet nur, dass die Vorschau erzeugt wurde; offene
Punkte stehen in `issues` und `missing_selected_poses`.
Die Ausgabe ist eine lokale Planung, keine Testfreigabe, kein
Gerätenachweis und keine Bestätigung der deklarierten Dimmer- oder
Bewegungswerte. Sie enthält keine Steuerbefehle und verändert keine
Dateien, Lampen, Hazer, Kameras oder Netzverbindungen. Hazer bleiben
manuell zu behandeln. Private Gerätenamen nicht veröffentlichen.

Test: `python3 -m unittest discover -s tests -p test_jolight_test_profiles.py -v`.

## Virtuelle Show interaktiv abspielen

Die vorhandene Virtual-Venue-Wiedergabe aus `visual_simulator.py`
ist mit dem öffentlichen Offline-Renderer, den vier künstlichen
Simulator-Szenarien und den bisherigen 2D-/3D-Ansichten verbunden.

```sh
python3 -B -m JoLight.visual_simulator
```

Auf einem Desktop mit Tkinter (unter Linux ggf. Python-Tk-Paket) öffnet
sich die virtuelle Show, zunächst pausiert. Szenario, Start/Pause,
Neustart, Wiedergabegeschwindigkeit (0,5× bis 4×), Zeitleiste und
gewünschtes Raummuster sind wählbar. Die 3D-Kamera lässt sich wie in
der bisherigen Raumansicht drehen, verschieben und zoomen.
Die vollständige chronologische Modellberechnung pro Szenario wird
vorab mit 30 Bildern/s durchgeführt; Springen, Zurückspulen und
Pausieren ändern den Modellverlauf nicht mehr. Die Wiedergabe verwendet
die zuletzt gewählte Zeit, ältere Bewegungsspuren werden aus den
tatsächlichen vorangegangenen Modellbildern rekonstruiert.

Standardmäßig werden frei erfundene Musikmerkmale, die zwei virtuellen
Referenzleuchten und öffentliche Rezepte verwendet. Mit
`--setup-copy aufbau.json` oder über **Virtuelles 3D** im öffentlichen
Desktop wird stattdessen eine abgetrennte, validierte Patch-/Raumkopie
verwendet. Alle dargestellten Leuchten müssen darin eine Raumposition
haben; deaktivierte Geräte sowie manuelle Hazer/Lüfter werden ausgeschlossen.
Szenario- und Musterwechsel behalten diese Kopie bei. Die Zielpositionen
stammen aus dem virtuellen Renderer, Farben und Intensitäten sind semantische
Vorgaben und keine photometrische Messung. Raummuster sind Anforderungen
an die Rezept-/Szenenlogik, keine garantierten realen Zielpositionen.
Kein Audio, keine Live-Konfiguration, keine gelernte private
Rezeptüberlagerung, keine DMX- oder Geräteausgabe.
Die ursprüngliche Virtual-Venue-Funktion (Original-`visual_simulator.py`
SHA256 `30afbe456065b86d167046e1d135da262c8deaff358551e12504245b85bb5b0d`)
wird auf dem öffentlichen Renderer weitergeführt.

Tests: `test_jolight_visual_simulator.py`, `test_visual_setup_copy.py`
und Desktop-GUI `test_jolight_desktop_ui.py` (mit Tk/Xvfb).
Software und Tests EUPL-1.2, Dokumentation CC-BY-SA-4.0.

## Raumplanung bearbeiten, ohne produktive Konfiguration zu ändern

`room_editor_model.py` enthält die vorhandenen Planungsoperationen aus
dem JoLight-Raumeditor: Raumgröße ändern, Zonen anlegen und entfernen,
Objektvorlagen hinzufügen, Objekte kopieren, drehen und auf den Boden
setzen, ausgewählte virtuelle Fixtures zentrieren bzw. gleichmäßig
an der Stirnseite verteilen und bis zu 40 Änderungen rückgängig machen.
Das Modell übernimmt die vorhandenen Geometrietypen aus `spatial.py`
und die Objektbibliothek. Bei der Übernahme bleiben Pan-/Tilt-Verstärkungen
und beim Duplizieren alle optischen Objekteigenschaften erhalten.
Fehlerhafte Bearbeitungen verändern den Entwurf und seine Historie nicht.

Ein vollständiger fiktiver Raum aus dem vorhandenen Beispiel:

```sh
python3 -B -c 'import json; from JoLight.spatial_demo import example_room; from JoLight.room_editor_model import RoomEditorModel; print(json.dumps(RoomEditorModel(example_room()).snapshot(), indent=2))' > room-demo.json
python3 -B -m JoLight.room_editor_model room-demo.json --resize 8 6 3.2 --add-object stage --arrange Mover > room-preview.json
python3 -B -m JoLight.venue3d_report --room room-preview.json --output room-preview.html
```

Dafür neue Dateinamen verwenden. Die CLI schreibt selbst keine Eingabe-
oder Konfigurationsdateien; sie gibt ausschließlich JSON auf stdout aus,
kompatibel mit `RoomModel.load`. Die Optionen werden in der Reihenfolge
Raumgröße, neue Objekte, explizit benannte Fixtures verarbeitet.
Hazer werden nicht automatisch verteilt. Weitere Operationen stehen
über `RoomEditorModel` im Python-Arbeitsspeicher zur Verfügung.
Der strikte Eingabe-Schnappschuss (maximal 1 MiB) enthält nur bekannte
Geometriefelder, eindeutige Namen/IDs und die explizite Hauptzone
`room` über die gesamte Raumfläche; andere Konfigurationsfelder werden
nicht stillschweigend entfernt.
Die Maße und Mittelpunktbegrenzungen sind virtuelle Planungshilfen;
Objektflächen können über die Zimmergrenzen hinausragen. Keine
Kollisions-, Rigging-, Last- oder Sicherheitsabnahme, keine reale
Gerätebewegung. Die vollständige grafische Raumeditor-Oberfläche und
das produktive Speichern sind nicht Bestandteil dieses Moduls.
Eigene Raumdaten und daraus erzeugte Vorschauen privat halten.

Test: `python3 -m unittest discover -s tests -p test_jolight_room_editor_model.py -v`.

## Patch-Editor als lokale Offline-Oberfläche

Der vorhandene Tkinter-Patch-Editor wurde an `SetupDocument` angepasst.
Er nutzt die fünf vorhandenen Geräteprofile und bietet Geräteauswahl,
DMX-Adressvorschlag (Universe 1), Rollen, Heimposition, virtuelle
Raumposition und Bearbeiten, Duplizieren und Entfernen im Arbeitsspeicher.
Doppelte Namen erhalten einen freien Kopienamen; eine Kopie ohne
Raumposition bleibt als solche sichtbar. Fehlerhafte Bearbeitungen
verändern den Entwurf nicht.

```sh
python3 -B -m JoLight.patch_editor
python3 -B -m JoLight.patch_editor setup-demo.json
```

Der erste Aufruf verwendet ausschließlich ein fiktives Gerät; der zweite
liest eine eigene vertrauenswürdige Kopie im Format des Setup-Modells
(maximal 1 MiB, JSON mit `patch` und `room`). Die Oberfläche benötigt
einen grafischen Desktop mit Tkinter. Über „Vorschau exportieren“
entsteht ausschließlich ein neuer JSON-Prüfbericht (kein
wiederimportierbares Konfigurationspaket). Bestehende Dateien werden
nicht überschrieben. Eigene Raumdaten und Vorschauen privat halten.
Keine Live-Konfiguration, keine Profilinstallation, kein DMX-Senden,
keine physische Abnahme. QXF/GDTF/JSON können im Patch-Fenster oder mit den
vorhandenen CLI-Import-Vorschauen untersucht werden. Modell und Export
sind offline getestet; die Desktop-CI prüft die tatsächlichen Tk-Dialoge.

Test: `python3 -m unittest discover -s tests -p test_jolight_patch_editor.py -v`.

## Testmonitor: gespeicherte Vision-Lab-Momentaufnahme

Der vorhandene mobile Testmonitor ist auch als statischer Offline-Bericht
nutzbar. Er verwendet die Felder aus `MobileMonitorState.snapshot()`
(Status, Modus, Gerät, Zyklen, Läufe, akzeptierte Läufe, Diagnosen,
Locator-Fehler, Fortschritt, Restzeit und Hue-Grundlicht).
Eine ausdrücklich bereitgestellte, eigene vertrauenswürdige JSON-Kopie
(64 KiB) reicht; es wird kein laufender Monitor gesucht oder abgefragt.

```sh
python3 -B -m JoLight.mobile_monitor_report snapshot.json > testmonitor.html
```

Der Bericht übernimmt ausschließlich bekannte Anzeigefelder. Fehlende
oder ungültige Werte werden nicht als Null angezeigt. Die Quellzeit
`updated_at` wird als Unix-Zeit mit der aktuellen oder ausdrücklich
gesetzten Referenzzeit (`--as-of`) verglichen; ab 30 Sekunden
(`--max-age`) gilt sie standardmäßig als veraltet.
Das gemeldete Vorhandensein eines Kamerabildes beweist weder dessen
Aktualität noch die Bildqualität. Der Bericht enthält kein Bild, keinen
HTTP-Server, keine Steuerroute, Token-Verwaltung oder Netzwerkabfrage.
Momentaufnahme und Bericht sind privat zu halten: bekannte Statusfelder
können selbst private Informationen enthalten. Keine automatische
Bereinigung oder Freigabe zur Weitergabe. Einen neuen Ausgabedateinamen
verwenden. Der Status allein ist kein Abnahmenachweis.

Test: `python3 -m unittest discover -s tests -p test_jolight_mobile_monitor_report.py -v`.

## Vision-Lab: virtuelle Langzeit-Lernplanung

Die vorhandene Langzeitplanung für einzelne Fixtures, Rig-Runden und
Erkennungsdatensätze steht nun ohne Kamera, DMX-Ausgabe oder laufenden
Dienst bereit. Reihenfolge, Wiederanlaufpausen, Abkühlzeit, Laufzeit,
akzeptierte/diagnostische Ergebnisse und Locator-Fehler werden mit einer
expliziten virtuellen Uhr simuliert. Ein unterbrochener Schritt zählt
nicht als Ergebnis; eine aktive Auswahl wird nicht erneut gestartet.
Bildspeicher- und Qualitätsversuchsoptionen sind nur Metadaten.
Ein Lauf, der vor Ablauf begann, darf in dieser Simulation abgeschlossen
werden. Nach Ablauf startet kein neuer Lauf.

Beispiel `scenario.json` (ausschließlich fiktive Werte):

```json
{
  "settings": {"mode": "rig_long", "fixtures": ["A", "B"], "duration_s": 30,
               "inter_fixture_pause_s": 2, "cycle_pause_s": 5},
  "started_at": 0,
  "events": [
    {"at": 0, "action": "select"},
    {"at": 3, "action": "complete", "accepted": true},
    {"at": 5, "action": "select"},
    {"at": 6, "action": "defer", "delay_s": 3},
    {"at": 9, "action": "select"},
    {"at": 12, "action": "complete", "accepted": false, "locator_found": false},
    {"at": 30, "action": "select"}
  ]
}
```

```sh
python3 -B -m JoLight.vision_autonomy scenario.json > simulation.json
```

Die maximal 256 KiB umfassende Eingabe enthält höchstens 1000
chronologische Ereignisse. Modi: `single_long`, `rig_long`,
`recognition_dataset`; `duration_s: null` simuliert unbegrenzte Dauer,
bis ein explizites `stop`- oder `fail`-Ereignis vorliegt. Die CLI schreibt
nur nach stdout. Die Klasse `LongLearningPlan` unterstützt explizite
V1-Schnappschüsse für eine weitere virtuelle Analyse. Widersprüchliche
Zähler, Zeitwerte und unbekannte Fixtures werden zurückgewiesen.
Eine Momentaufnahme ist kein Nachweis echter Messungen, keine
Gerätefreigabe und kein produktiver Wiederanlauf. Die übrigen
Kamera-, Bildspeicher- und Modellschreibfunktionen sind hier nicht
enthalten. Eigene Pläne und Ergebnisse privat halten.

Test: `python3 -m unittest discover -s tests -p test_jolight_vision_autonomy.py -v`.

## JoCam: stabile Endpunkte und gespeicherte SSCMA-Ereignisse

Die vorhandene KiCam-Zuordnung (Geräte-ID zu HTTP/HTTPS-URL) und der
SSCMA-Ereignisparser sind auch unabhängig von der Kamera-Hardware nutzbar.
Der V1-Endpunktbestand enthält ausschließlich `network_url` je Geräte-ID.
Benutzerinfo, Query/Fragment, uneindeutige URL-Syntax, doppelte
JSON-Schlüssel und unbekannte Felder werden nicht übernommen.
Bestehende Einträge mit Zusatzfeldern werden als Fehler gemeldet, damit
sie bei einer Änderung nicht stillschweigend verloren gehen.
Es erfolgt keine DNS-Auflösung und keine Aussage über Erreichbarkeit,
tatsächliche Geräteidentität oder Netzwerkberechtigungen.

```sh
python3 -B -m JoLight.jocam_endpoints private-endpoints.json
python3 -B -m JoLight.jocam_protocol private-capture.json
```

Der erste Aufruf prüft eine explizite Kopie des Bestands (256 KiB,
maximal 256 Einträge) und gibt nur Anzahlen aus.
Die originale `EndpointRegistry.set_endpoint()`-Funktion steht für
eigene Arbeitskopien in einem vorhandenen vertrauenswürdigen privaten
Ordner zur Verfügung. Sie verwendet eine exklusive temporäre Datei und
atomaren Austausch, verweigert beschädigte Bestände oder Dateilinks und
setzt einen einzelnen Schreiber voraus. Keine automatische Änderung
aktiver Kamerakonfigurationen. URLs und Geräte-IDs selbst privat halten;
keine Geheimnisse in URL-Pfaden oder IDs hinterlegen.

Der zweite Aufruf liest genau ein explizit gespeichertes SSCMA-JSON-
Ereignis (bis 2,9 MB). Typ und Rückgabecode müssen echte ganze Zahlen
sein; doppelte Schlüssel und nicht endliche Zahlen werden abgewiesen.
Eine vorhandene Base64-Aufnahme wird auf Größe, JPEG-Anfang/Ende und
zulässiges Nullpadding (wie im vorhandenen Adapter) geprüft.
Das ist **keine JPEG-Dekodierung** und kein Nachweis einer frischen,
fehlerfreien oder authentischen Aufnahme. Das Ergebnis enthält weder
Bildbytes noch beliebige Geräte-Metadaten. Rückgabecode 0 bedeutet nur,
dass die strukturelle Prüfung und der gemeldete Ereigniscode keinen
Fehler ergaben, nicht dass ein Gerät erfolgreich getestet wurde.
Keine serielle Schnittstelle, Netzwerkverbindung oder Kameraaktion.
Kameradaten nicht veröffentlichen.

Test: `python3 -m unittest discover -s tests -p test_jolight_jocam.py -v`.

### JoCam: gespeicherte SSCMA-Transaktion prüfen

`python3 -B -m JoLight.jocam_transaction private-transaction.json` prüft
eine ausdrücklich bereitgestellte private JSON-Kopie der ursprünglichen
`SSCMATransaction` (z. B. als `dataclasses.asdict(tx)` serialisiert).
Die Prüfung übernimmt die originalen Befehls-/Antwortnamen, unterscheidet
einfache Antworten und SAMPLE-/INVOKE-Ergebnisse und berücksichtigt
Zeitüberschreitungen, Fehlercodes, Mehrdeutigkeiten, monotone Zeitstempel,
Auflösungsangaben und die vorhandene JPEG-Markerprüfung. Das Ergebnis
enthält nur Struktur-, Zeit- und Zählwerte, keine Bilder, Geräte-IDs oder
Diagnosezeilen. Exit 0 bedeutet ausschließlich eine strukturell vollständige
gespeicherte Antwort, nicht nachgewiesene Bilddekodierung, Hardwareidentität
oder aktuelle Kamerafunktion. Keine Kamera, Netzwerkverbindung oder serielle
Schnittstelle wird geöffnet. Eingabedatei privat halten; kein Live-Export
oder produktiver Prozess wird eingerichtet.

### Sony-Liveview: gespeicherten Binärstream prüfen

`python3 -B -m JoLight.sony_liveview private-liveview.bin` prüft eine
explizit bereitgestellte private Kopie des ursprünglichen Sony-Liveview-
Binärstroms (keine JPEG-Einzeldatei). Der aus dem vorhandenen Sony-Adapter
übernommene Paketleser verarbeitet den gemeinsamen 8-Byte- und 128-Byte-
Payload-Header, JPEG- und Frame-Info-Pakete samt Padding. Er lehnt
abgeschnittene Header/Nutzdaten, unbekannte Typen, übergroße Pakete und
widersprüchliche Längen ab. Der wiederverwendbare `read_packet(stream)`
liefert Pakettyp, rohe Sequenz-/Zeitfelder und ggf. JPEG-Markerbytes.
Der CLI-Bericht enthält nur Zählwerte und Sequenzabweichungen (inklusive
16-Bit-Überlaufbehandlung), keine Bilder oder Adressen. Sequenzabweichungen
sind kein Nachweis verlorener Bilder; JPEG-Marker sind kein Dekodiertest.
Maximal 128 MiB / 4096 Pakete; Exit 0 setzt mindestens ein strukturelles
JPEG-Paket voraus. Nur synthetisch geprüft; kein Netzwerkzugriff, kein
Kamerabefehl, keine reale Aufnahme oder Hardwareabnahme.

### ONVIF: gespeicherte Discovery- und Media-Antworten prüfen

`python3 -B -m JoLight.onvif_metadata discovery private-probe.xml`
prüft eine explizit bereitgestellte private Kopie einer SOAP-1.2-Antwort
im bisher verwendeten WS-Discovery-2005/04-Format. Die Modi
`capabilities`, `profiles` und `stream` prüfen entsprechend die
ursprünglich verwendeten ONVIF Device-/Media-v1-Antworten
GetCapabilities, GetProfiles und GetStreamUri. Der wiederverwendbare
Parser liest die vorhandenen Geräte-/Profil-Metadaten und RTSP-Adresse
aus den expliziten Antwortfeldern, ohne sie aufzurufen. Er akzeptiert
keine fremden Namensräume als echte Antworten, DTDs, doppelten
Profil-Token, mehrdeutigen Adressen oder Zugangsdaten in URLs.
Fehlende Media-Adresse bleibt fehlend; keine erfundene Ersatzadresse
oder Auswahl eines anderen Dienstes. XML bis 256 KiB; CLI gibt nur
Anzahl und Prüfgrenzen aus (Exit 0 bei mindestens einem gültigen
Eintrag). Bibliothekswerte können private Geräteinformationen enthalten;
nur lokal verwenden. Keine Zuordnung verschiedener Antworten zu
einer nachgewiesenen Geräteidentität, keine aktive Suche, Netzwerk-
verbindung, Kameraanmeldung, Streamdekodierung oder Hardwareabnahme.

### Umgebungslicht: vorhandene Hue-Bildauswertung und virtuelle Testszenen

`python3 -B -m JoLight.ambient_analysis privat-off.npy privat-on.npy --percent 5`
verwendet die vorhandene numpy-basierte JoLight-Bilddifferenz, um
sichtbare Bildänderungen, betroffene Fläche, Signalstärke, neu
überbelichtete Pixel, Schwerpunkt und eine vorgeschlagene Bildregion
aus zwei explizit bereitgestellten privaten Bildern zu berechnen.
Beide Arrays: gleiche Auflösung, uint8, 3/4 Kanäle, höchstens 2,1
Millionen Pixel; NPY v1/v2 in C-Reihenfolge ohne Pickle.
Die vorhandene Bibliothek `assess_ambient_separability` und der
`AmbientScenarioPlanner` lassen sich mit `HueLight`-/`AmbientInfluence`-
Datensätzen für virtuelle Robustheitsszenen verwenden. Nicht erreichbare,
unbekannte oder nicht räumlich messbare Lampen zählen nicht als
separate Bildgruppen. Prozentwerte sind ausschließlich simulierte
Teststufen, keine Freigabe zur Geräteansteuerung. Keine Kamera,
Hue-Bridge, Lampen, tatsächlichen Bilddateiexporte oder Netzwerkzugriffe.
Beide gespeicherten Bilder müssen unter vergleichbaren Bedingungen
entstanden sein; das wird durch die Software nicht verifiziert.
Bildwirkung ist eine Heuristik, kein Nachweis physischer Beleuchtung,
Kalibrierung, Gerätestandorte oder sicherer Helligkeit.

### Saved Hue v1 inventory and state diagnostics

JoLight's Hue inventory, room/zone resolver and cached brightness summary can
also run offline. Supply your own private JSON containing saved replies from
`GET /lights` and `GET /groups` as `lights` and `groups`, optionally
`room_id` or `room_name`. A missing explicit room never selects another
room, ambiguous names are unresolved, and unknown cached on/brightness values
are not counted as OFF or zero:

```bash
python3 -B -m JoLight.hue_inventory private-hue-inventory.json
```

Only counts and cached brightness ranges are printed. Keep the input private:
it can contain room names, addresses, identifiers and device metadata.
A synthetic example of the input shape is
`{"lights":{"1":{"name":"Demo","type":"Dimmable light","state":{"reachable":true,"on":true,"bri":127}}},"groups":{"1":{"type":"Room","name":"Demo room","lights":["1"]}},"room_id":"1"}`.
Reported capabilities, reachability and cached states are not measurements of
physical output, proof of freshness or proof of a successful restore.
No Bridge discovery, pairing, lamp writes or recovery actions are performed.

### JoCam saved role assignments and paired-camera diagnostics

The stock JoCam one-to-one left/right role registry and serialized evaluation
statistics have an independent, standard-library-only entry point:

```bash
python3 -B -m JoLight.jocam_pairing roles private-roles.json
python3 -B -m JoLight.jocam_pairing evaluation private-jocam-report.json
```

The first reads the existing `jocam-roles-v1` schema. The original assignment
operation remains available in the `RoleRegistry.assign(device_id, role)` API
for an explicitly chosen private copy in a trusted, existing directory with
one writer. A malformed registry is never silently replaced.

The second validates the saved `jocam-stock-evaluation-v2` schema: distinct
device IDs and roles, alternating acquisition order, successful/failed pairs,
non-overlapping recorded request/receive intervals of complete pairs, skew
and cumulative INVOKE/recovery counters. Missing pairs do not yield zero skew.
The cumulative counters may include earlier invocations and must not be
interpreted as per-report counts. No value is returned for a recovery rate
without any reported opportunity. No image, path, device ID or error text is
printed. Keep the saved input and any images private.

This is validation of recorded host-side observations, not proof of actual
capture timing, physical device identity, image validity or hardware
synchronization. No camera access or operation is performed.

### Saved visual calibration summaries and virtual brightness

JoLight's VisionStore v3 median/majority aggregation and empirical visual
gamma formula can be used without the camera stack. Specify a private copy
of `fixture_vision_profiles.json` and an exact profile name; the tool
recalculates the summary from the retained `runs`, not the stored model:

```bash
python3 -B -m JoLight.visual_learning_summary private-profiles.json --profile demo
python3 -B -m JoLight.visual_learning_summary private-profiles.json --profile demo --rgb 255 100 0 --dimmer 0.5
```

Only unique run IDs with an explicit true acceptance flag enter the medians.
Missing measurements stay missing; tied movement directions remain unknown.
Position/direction evidence is not pooled across different recorded cameras,
ROIs or fixture units. Matching recorded metadata alone does not establish
capture comparability. The confidence median and original sample-count
heuristic are separate; neither is a calibrated probability. The virtual RGB
uses the reported median gamma or a clearly identified linear fallback.
This is camera-visible brightness prediction, not electrical dimmer or
physical calibration. Keep the input and derived measurements private. No
camera acquisition, model promotion, DMX output or profile write takes place.

### Saved fixture locator and beam-target histories

The original VisionStore recognition and recent-best beam-target aggregation
can be inspected without camera or fixture access. Use explicit private
copies of the existing v1 JSON files and one exact fixture label:

```bash
python3 -B -m JoLight.locator_history locator private-recognition-models.json --fixture demo --camera-index 0
python3 -B -m JoLight.locator_history beam private-beam-target-learning.json --fixture demo
```

For locator records with a text camera identity, use `--camera-name` instead
of `--camera-index`. Only explicitly accepted, complete full-frame-v2
coordinates for that camera contribute; crop-relative legacy, rejected,
incomplete and duplicate records are separated. Position, confidence and
ROI medians reflect recorded observations, not verified fixture locations.
The beam report describes the highest recorded score among the last 40
unique accepted rows with consistent optical metrics. It is not a
recommended pose, a clearance check or proof of current conditions.

The output contains historical geometry/metrics; keep it private along with
the input. Neither command modifies the rig map, learned profiles, cameras,
lamps or any running service. No output authority is implied.

### Fixture Knowledge: offline learning-gap review

The autonomous-learning planner's original capability ordering and evidence
priority tiers are available independently of its hardware research steps.
Use an explicitly saved private `FixtureKnowledge.to_dict()` record, and
optionally list capabilities you expect the fixture to have:

```bash
python3 -B -m JoLight.knowledge_review private-fixture-record.json --expected emitter_on_off --expected dimmer_intensity --expected pan
```

Stale evidence, conflicts, suspected/low-confidence facts, unknown capabilities
and missing supporting coverage are distinguished. Independently located
facts remain separate target groups, but the report never returns channel
numbers, values or executable probes. Restricted capabilities are separately
listed, never prioritized for testing. A fact's coverage must support the
asserted result, not a different result. If known, provide both
`--current-profile-fingerprint` and `--current-algorithm-fingerprint` to
compare against the saved record. Missing fingerprints are not silently
assumed current.

Covered targets describe the supplied evidence only; this does not verify a
complete fixture inventory, physical observations, current identity or
permission to execute anything. No fixture knowledge or hardware state is
changed.

### VisionLab: frame and sequence analysis

`vision_observations.py` is the existing hardware-independent VisionLab 2
observation engine. It takes caller-owned RGB arrays (uint8, uint16 or
floating-point 0–1) with supplied camera metadata. It binds a background
reference to an immutable pixel digest, camera ID, generation and mode.
Compare one frame for emitter, brightness, color, region, movement, effect,
texture and rotation evidence; compare a sequence for movement and flicker;
aggregate same-kind observations without treating uncertainty as confirmation.

Requires NumPy (see `requirements-audio.txt`); OpenCV is optional and the
NumPy/Python connected-component fallback works without it. Example with
entirely synthetic images, from the repository root:

```python
import numpy as np
from JoLight.vision_observations import CameraMetadata, FrameSample, prepare_reference, compare_frame

meta = CameraMetadata(10.0, 2.0, (1.0, 1.0, 1.0), "rgb")
dark = np.zeros((64, 64, 3), dtype=np.uint8)
lit = dark.copy()
lit[20:36, 20:36] = (255, 255, 255)
reference = prepare_reference(
    FrameSample(dark, "background", "2026-01-02T03:04:05Z", "example", "g1", meta), "r1")
result = compare_frame(
    reference, FrameSample(lit, "frame", "2026-01-02T03:04:06Z", "example", "g1", meta))
print([(item.kind.value, item.status.value) for item in result])
```

These are heuristic image observations, not physically verified fixture
capabilities or calibration. The caller must supply comparable, chronologically
ordered capture data for sequence analysis; speed and flicker are relative to
the supplied frames, not calibrated time or physical motion. Repeated modulation
is evaluated across the image; swaps of visible regions can make crossings
ambiguous, and two unambiguous crossings are needed for an observed result.
Confidence is an
algorithm score, not a probability. IDs, capture times and metadata are supplied
by the caller, not authenticated. Use bounded private inputs and keep reports
containing camera/source IDs or metadata private. No camera, fixture, network,
output control or knowledge promotion is performed. The synthetic regression
suite can be run with
`python3 -B -m unittest discover -s tests -p test_jolight_vision_observations.py`.

### ArtDmx protocol and virtual output

The original JoLight ArtDmx builder is available as a pure byte codec with a
strict decoder. `NullOutput` retains a copy of the latest in-memory DMX frame
for tests and previews; it never creates network traffic. The encoder retains
the original zero padding for fewer than two or odd-length channel counts.
It rejects more than 512 channels and invalid addresses/sequences instead of
silently truncating or wrapping. Art-Net's port-address starts at zero;
this is not the one-based universe label used by the patch editor. Sequence
zero means disabled sequencing. The decoder accepts exactly version 14, one
complete ArtDmx datagram and its declared even payload length; it does not
decode other packet types or pcap containers.

```python
from JoLight.artdmx import build_packet, decode_packet
from JoLight.outputs import NullOutput

virtual = NullOutput()
virtual.send(bytes([10, 20, 30]))
packet = build_packet(virtual.last, universe=0, sequence=1)
assert decode_packet(packet).data == bytes([10, 20, 30, 0])
print(decode_packet(packet).summary())
```

With a privately saved raw UDP payload:
`python3 -B -m JoLight.artdmx private-datagram.bin`.
Only header metadata and channel count are printed, not the channel values.
No sockets, sends, scheduling, scanning, physical output or verification of
fixture safety are included. Keep actual captured packet data private.
Reference: [official Art-Net protocol specification](https://art-net.org.uk/art-net-specification/).

### CalCam recorded-stream framing

`calcam_stream.py` extracts the existing CalCam JPEG/MJPEG framing and
snapshot-versus-stream decision into an offline component. It accepts supplied
binary chunks of up to 64 KiB, retains incomplete candidates across chunks,
and reports candidate and malformed-frame counts. Common baseline, extended
sequential and progressive Huffman DCT JPEG marker layouts are supported.
The original 128-byte minimum and 2 MiB maximum are retained. Unlike raw
SOI/EOI searches, marker segments with declared lengths and escaped entropy
bytes are handled separately, so a thumbnail inside an APP segment is not
returned as another frame. A new SOI at a marker boundary can recover from
a truncated stream. Corrupted segment lengths can prevent reliable recovery.

```python
from JoLight.calcam_stream import image_route, JpegStreamParser

route = image_route({"protocol": "jolight-calcam-v1", "stream_port": 81})
assert (route.port, route.path, route.transport) == (81, "/stream", "mjpeg")
parser = JpegStreamParser()
parser.feed(b"--example-boundary\r\n")
parser.finish()
assert parser.summary()["candidate_frames"] == 0
```

For a private saved raw byte stream (up to 128 MiB):
`python3 -B -m JoLight.calcam_stream recording.bin`.
It prints only counts and flags, never image bytes. This is not a MIME/HTTP
parser, a camera client, a JPEG decoder or a conformance checker. A candidate
does not establish image validity, source identity, frame time, dimensions or
physical measurements; decode it independently before using it. The status
is caller-provided, missing port defaults to the finite snapshot mode, invalid
advertised ports are rejected. No camera access or configuration changes.
Synthetic regression tests include generated baseline/progressive JPEGs, split
chunks, embedded marker bytes, truncation and malformed lengths.
Reference: [JPEG T.81, Annex B](https://www.w3.org/Graphics/JPEG/itu-t81.pdf).

### Static room-object and beam-centerline audit

`venue_audit.py` combines the existing room-object library report and static
beam/alternative-target report. It takes the detached snapshot from
`RoomEditorModel.snapshot()`, uses existing oriented-box intersections and
the existing bounded alternative-target search at the assigned zone center,
and renders a private HTML table with object templates, effective blocking
behavior, virtual alternatives, blocked or unevaluable centerlines.
It never silently substitutes a missing zone or labels a zero-length ray
clear. A custom object remains a custom type; its declared behavior and
blocking flag are distinct from effective blocking.

```bash
python3 -B -m JoLight.venue_audit private-room.json > private-room-audit.html
```

Open the HTML locally. It contains the private room's names and geometry;
do not publish it. This is a static, idealized centerline-to-floor audit,
not beam-volume analysis, physical clearance, fixture positioning, rigging
or safety verification. Objects at the ray origin are excluded by the existing
geometry routine. Alternative points are mathematical candidates only.
No device access, output, live setup changes or file discovery.

### Gespeicherte Fixture-Forschung prüfen

`python3 -B -m JoLight.research_archive private-research-copy`

Die vorhandene VisionStore-Forschungsablage schreibt `manifest.json`,
`samples.jsonl`, optional `checkpoint.json` und `candidate_fixture.json`.
Das neue Modul prüft eine **stabile lokale Kopie** im ursprünglichen V1-Format,
ohne Bilder, Geräte, Pfade aus den Metadaten oder das Kandidatenprofil zu öffnen.
Es vergleicht den Manifestzähler mit den vollständigen JSONL-Datensätzen,
meldet defekte Zeilen und trennt Messschritte von Diagnoseereignissen.
Wiederholte Schrittindizes können zulässige Wiederholungen sein; sie gelten
nicht als zusätzliche eindeutige Schritte. Ein Checkpoint kann absichtlich
hinter den gespeicherten Zeilen liegen. Ein Abschlussvermerk, vorhandene
Kandidatendatei oder passende Zähler beweisen weder vollständige Messung
noch gültige Fortsetzung. Kein Wiederanlauf, keine DMX-Ausgabe, keine
Profilübernahme. Ausgabe enthält nur Zähler und Status.

### Lokaler JoLight-Systemcheck

`python3 -B -m JoLight.doctor`

Der ursprüngliche JoLight-Systemcheck (`doctor.py`) ist für die öffentlichen
Softwarebausteine verfügbar: mitgelieferte Geräteprofile und Presets,
ArtDmx-Paketbau samt Rückdekodierung (530 Bytes), mathematische Raumprojektion
und expliziter virtueller Null-Frame im Speicher. Jeder Teil wird separat
geprüft; Fehler beenden nicht die übrigen Checks. Die Ausgabe ist JSON, bei
einem fehlgeschlagenen Check ist der Exit-Code 1.

Optional `--setup private-setup.json` für eine **Kopie** aus dem
Setup-Modell; geprüft werden die unterstützten Geräteprofile, Adressen,
Überlappungen und aktive Fixtures, fehlende Positionen und Hazer werden gezählt.
Die Ausgabe enthält keine Fixture-Namen oder Dateipfade.
`--strict` verlangt zusätzlich, dass die ursprünglichen Host-Abhängigkeiten
(numpy, soundfile, soundcard, cv2, requests und unter Windows pyaudiowpatch)
auffindbar sind. Auffindbarkeit bedeutet weder erfolgreichen Import noch
funktionierende Hardware. Ohne `--strict` scheitert der reine Offline-Check
nicht an fehlenden optionalen Paketen. Keine Audio-/Kamera-Initialisierung,
Netzwerkverbindung, Konfigurationssuche, Profilübernahme oder reale Lichtausgabe.
Auch ein grüner Check beweist keinen produktiven Start der Lichtsteuerung oder realen Blackout.

### JoCam-Gateway und WLAN-/USB-Rückfall

`JoLight.kicam_transport` enthält den vorhandenen KiCam-HTTP-Adapter für
endliche JoCam-Aufnahmen und die WLAN-/USB-Rückfalllogik. Er benötigt keine
zusätzlichen Python-Pakete. **Nur mit einem eigenen, bereits eingerichteten
Gateway im vertrauenswürdigen LAN verwenden.** Die Bibliothek sendet auf
ausdrücklichen Methodenaufruf GET-Anfragen an die vorhandenen
`/v1/identify`, `/v1/health`, `/v1/capabilities`, `/v1/snapshot` und
`/v1/inference`-Endpunkte. Die letzteren beiden können eine Aufnahme bzw.
Inferenz auslösen. Keine automatische Suche, Konfiguration oder dauerhafte
Aufnahme. Beispiel (fiktive Referenzadresse und ID; an eigenes Gerät anpassen):

```python
from JoLight.kicam_transport import KiCamNetworkTransport

camera = KiCamNetworkTransport("http://192.168.0.100", "demo-camera", "kicam_left")
try:
    private_status = camera.health()
finally:
    camera.close()
```

Der direkte HTTP-Client akzeptiert nur explizite lokale IPv4-Adressen
(inklusive Loopback für Tests), keine Weiterleitungen, Proxies oder Zugangsdaten.
JSON-Antworten sind auf 1 MiB begrenzt; der Socket-Timeout gilt pro blockierendem
Vorgang. Die gemeldete Geräte-ID wird vor und nach der Abfrage verglichen.
Eine fehlende ID im Frame ist ausdrücklich keine bestätigte Frame-Identität;
Plain HTTP ist keine kryptografische Geräteauthentifizierung. JPEG-Markierungen
und Metadaten werden strukturell geprüft, nicht das Bild dekodiert. Die Zeitwerte
sind lokale Anfrage-/Empfangszeiten, keine synchronisierte Kamerazeit. Rückgaben
können private Bild- und Geräteinformationen enthalten: lokal halten.
`FallbackKiCamTransport(network, usb, expected_device_id, role)` kann auf
einen ausdrücklich bereitgestellten, kompatiblen USB-Adapter zurückfallen,
wenn die Netzwerkantwort fehlschlägt. Kein automatischer USB-Anschluss oder
Treiberscan. Tests benutzen ein künstliches HTTP-Gateway auf Loopback und
simulierte Adapter, keine physische Kamera.

### Stock-KiCam direkt über USB-Serial

`JoLight.jocam_serial` stellt den vorhandenen SSCMA-Serienadapter und einen
kompatiblen `StockKiCamTransport` für die oben beschriebene Rückfalllogik
bereit. Für tatsächliche serielle Ein-/Ausgabe:
`python3 -m pip install -r JoLight/requirements-camera-serial.txt`.

Nur bei einer eigenen, eindeutig identifizierten KiCam und mit **explizit**
gewähltem COM-/TTY-Port verwenden. Beispiel mit erfundenem Port und Geräte-ID:

```python
from JoLight.jocam_serial import SSCMASerialTransport, StockKiCamTransport
serial = SSCMASerialTransport("COM99", baudrate=921600)
try:
    camera = StockKiCamTransport(serial, "demo-camera", "kicam_left")
    private_status = camera.health()
finally:
    serial.close()
```

Der Adapter behält die sechs ursprünglichen SSCMA-Kommandos für Identität,
Version, Sensoren, Einzelaufnahme und Inferenz. Aufnahmen/Inferenz werden
nur durch ausdrückliche Methodenaufrufe ausgelöst. Keine anderen Kommandos,
Portsuchen, Firmware- oder Geräteänderungen. Ein Aufrufer besitzt den Port.
Fragmentierte Zeilen werden bis zum Zeilenende gesammelt, Antworten auf
Format, Größe, widersprüchliche Ereignisse und Ergebnisstruktur geprüft.
Nach einer fehlgeschlagenen Transaktion wird diese Transportinstanz nicht
erneut benutzt; kein automatischer Wiederholungsversuch oder Reconnect.
Das Stock-Protokoll hat keine eindeutige Anfrage-ID: begrenztes Leeren des
Eingabepuffers und Nachlesen reduzieren alte Antwortreste, beweisen aber
keine kausale Zuordnung jeder Antwort. Die Zeitgrenze kann durch einen
laufenden seriellen Lese-/Schreibvorgang kurz überschritten werden.
Geräte-ID wird vor und nach der Aufnahme verglichen, nicht kryptografisch
authentifiziert; die gespeicherte Bildzeit ist eine lokale Empfangszeit.
Die Daten und Bilder bleiben privat. Tests laufen mit künstlichen
Serial-Antworten und einem lokalen Pseudoterminal mit pyserial, nicht an
einer physischen KiCam.

### CalCam per HTTP lokal lesen

`JoLight.calcam_http.CalCamReader` nutzt die vorhandenen CalCam-Endpunkte:
`/api/v1/status`, bei Firmware ohne separaten Stream-Port
`/capture.jpg`, sonst `/stream` am gemeldeten Port desselben Hosts.
Im Gegensatz zum kontinuierlichen Original-Viewer liefert `capture()`
genau einen strukturell geprüften JPEG-Kandidaten und schließt anschließend
die Verbindung. Ein valider Kandidat ist noch kein dekodiertes oder
kalibriertes Messbild. Keine Statusänderung, AUTO/FIX, Kameraeinstellung,
Suche, Wiederverbindung, Hintergrundaufnahme oder Speicherung.

Nur im vertrauenswürdigen eigenen LAN mit explizit bekannter CalCam-Adresse
verwenden (fiktive Referenzadresse):

```python
from JoLight.calcam_http import CalCamReader

camera = CalCamReader("192.168.0.100")
private_status = camera.read_status()
# Bewusste Einzelabfrage; Bilddaten bleiben lokal:
private_image = camera.capture()
print(private_image.summary())
```

Der direkte HTTP-Client akzeptiert lokale IPv4-Adressen (Loopback für
Tests), keine Weiterleitung, Proxies oder Zugangsdaten. Eine gemeldete
IP-Adresse im Status ändert das Ziel nicht. Das Statusprotokoll identifiziert
den Gerätetyp, nicht kryptografisch das konkrete Gerät. Eine ausdrücklich
nicht bereite Kamera wird nicht abgefragt. Maximal 64 KiB Status, 2 MiB
Einzelbild bzw. 4 MiB Streamdaten bis zum ersten vollständigen Kandidaten.
Socket-Zeitgrenze pro blockierendem Vorgang; die Lesefrist wird zwischen
Chunks geprüft. Lokale Anfrage-/Empfangszeiten, keine synchronisierte
Kamerazeit. Tests verwenden ein künstliches HTTP-Gateway auf Loopback,
keine physische CalCam.

### ONVIF-Media-Profile direkt im lokalen Netz abfragen

`JoLight.onvif_client.OnvifClient` übernimmt die drei vorhandenen
ONVIF-Abfragen `GetCapabilities`, `GetProfiles` und `GetStreamUri`
(Media v1). Kein Kamera- oder Netzwerk-Scan, keine Konfigurationsbefehle,
kein RTSP-Verbindungsaufbau. Voraussetzung ist ein explizit bekannter
Device-Service im **eigenen vertrauenswürdigen LAN** (fiktive Referenzadresse):

```python
from JoLight.onvif_client import OnvifClient

client = OnvifClient("http://192.168.0.100/onvif/device_service")
private_profiles = client.resolve()
print([p.status for p in private_profiles])
```

Der Media-Service muss ausdrücklich im ONVIF-Status stehen und denselben
Host und Ursprung nutzen. Ein abweichender Port am selben Host und mit
demselben Protokoll kann separat durch `media_url` festgelegt werden;
kein automatisches Folgen fremder Adressen, Weiterleitungen oder
erratener Service-Pfade. RTSP-URIs werden nur als private Metadaten
zurückgegeben, ohne Zugangsdaten einzufügen oder den Stream zu öffnen.
Ein nicht ermittelbarer Stream wird pro Profil als `stream_unavailable`
ausgewiesen. Maximal 32 Profile und 256 KiB pro SOAP-Antwort.

Optional kann der Aufrufer Benutzername und Passwort nur im Speicher
übergeben. Der Client verwendet das aus dem Original übernommene
WS-Security-UsernameToken-Digest-Verfahren; kein HTTP-Digest-Fallback.
HTTPS prüft Zertifikate regulär. Für ältere HTTP-Geräte ist die bewusste
Option `allow_plain_http_credentials=True` nötig; Plain HTTP authentifiziert
den Server nicht und schützt den Austausch nicht durch TLS.
Keine Passwörter in Repository, Beispiel, Rückgabe oder Protokoll schreiben.
Abfragepfade und Digest wurden mit synthetischem lokalem HTTP-Server geprüft;
Hardwarekompatibilität, konkrete Geräteidentität und RTSP-Bild bleiben offen.

### Sony-WLAN-Kamera: API-Liste und einzelnes Liveview-Bild

Der vorhandene Sony Camera Remote API-Transport ist in
`JoLight.sony_camera_client.SonyClient` mit der Sony-Paketdekodierung
verbunden. Für ein Gerät mit geöffneter Smart-Remote-App im eigenen,
vertrauenswürdigen Kameranetz (Beispieladresse, kein Suchlauf):

```python
from JoLight.sony_camera_client import SonyClient

camera = SonyClient("http://192.168.0.100:8080/sony/camera")
print(sorted(camera.available_apis()))  # nur API-Liste abfragen
# Nur bei exklusiver Nutzung der Kamera bewusst ausführen:
# private_packet = camera.capture_exclusive()
```

Optional bindet `source_ip` die Verbindung an die eigene lokale
IPv4-Adresse des WLAN-Adapters, sodass LAN und Kameranetz getrennt
bleiben können. Direkte HTTP-Verbindungen ohne Proxy, DNS, Weiterleitung
oder Zugangsdaten. Die angegebene Stream-URL muss auf demselben lokalen
Host liegen, darf aber einen anderen Port verwenden.

Die Einzelaufnahme startet Liveview nur bei angebotener API und
beendet eine bestätigte Sitzung auch bei ungültigem Bild oder Stream.
Sie wechselt nicht in den Aufnahmemodus. Bei unbestätigtem Start oder
Stopp ist eine Kontrolle an der Kamera erforderlich; kein automatischer
Wiederholungsversuch. Maximal 64 KiB pro API-Antwort und 64 Pakete bzw.
16 MiB Streamdaten. Socket-Zeitgrenze pro blockierendem Vorgang, Prüfung
der Lesefrist zwischen Chunks. Das Ergebnis enthält private JPEG-
Kandidatenbytes, die weder dekodiert noch gespeichert werden. Kein
Nachweis der Geräteidentität oder synchronisierten Kameraaufnahme.
Geprüft mit künstlichem HTTP-Gateway, nicht mit physischer Sony-Kamera.

### RTSP-Netzwerkkameras als aktuelle Bildquelle anbinden

Der vorhandene `NetworkCameraCapture` aus JoLight steht als eigenständiger
OpenCV-kompatibler Bildempfänger in `JoLight.rtsp_capture` zur Verfügung.
Installation der optionalen Kamera-Abhängigkeit:

```sh
python3 -m pip install -r JoLight/requirements-camera-opencv.txt
```

Explizite bekannte RTSP-Adresse der eigenen Kamera im vertrauenswürdigen
LAN, keine Suche (fiktiver Beispielpfad):

```python
from JoLight.rtsp_capture import open_rtsp_camera

camera = open_rtsp_camera("rtsp://192.168.0.100:554/stream")
try:
    ok, frame = camera.read()
    if ok:
        print(frame.shape)  # Bilddaten lokal verarbeiten
finally:
    if not camera.release():
        print("Decoder-Stopp noch nicht bestätigt")
```

Der FFmpeg-Decoder läuft in genau einem Hintergrundthread; UI-Zugriffe
erhalten eine Kopie des zuletzt frisch empfangenen BGR-Bildes. Defekte,
zu alte oder nach dem Schließen eintreffende Bilder gelten nicht mehr als
gültig. Standardmäßig höchstens zwei Wiederverbindungen, ohne Geräte-
oder Prozesskonfiguration zu verändern. OpenCV-Öffnungs- und Lesezeitlimits
werden angefordert; ein blockierter nativer Decoder kann sie ignorieren.
Der begrenzte Schließvorgang meldet dann den noch unbestätigten Stopp,
und startet keinen zweiten Decoder. Für diese Schnittstelle sind nur
explizite lokale IPv4-URLs ohne Zugangsdaten oder Suchparameter zulässig;
die vertrauenswürdige Kamera und der native Decoder bestimmen die
tatsächliche RTSP-Verbindung. Kein Netzwerkscan, keine Kameraanmeldung,
PTZ-Steuerung, Bildspeicherung oder Lichtausgabe. Tests prüfen kontrollierte
Decoderfehler und echte OpenCV-Dekodierung eines künstlich erzeugten
lokalen Videos; keine echte Netzwerkkamera und kein RTSP-Livebetrieb geprüft.

### VisionLab-Forschungsdaten direkt in neue Sitzungsarchive schreiben

`JoLight.research_writer.ResearchArchiveWriter` übernimmt das vorhandene
VisionStore-Sitzungsformat: V1-Manifest, einzelne Beobachtungen als JSONL,
Zwischenstand und ungeprüfter Modellkandidat. Der vorhandene
`JoLight.research_archive`-Leser kann die neuen Verzeichnisse direkt prüfen.

```python
from pathlib import Path
from JoLight.research_writer import ResearchArchiveWriter
from JoLight.research_archive import inspect_archive

# Ausschließlich das selbst gewählte private Verzeichnis verwenden.
root = Path("private-research")
root.mkdir(exist_ok=True)
run = ResearchArchiveWriter(root, fixture="Beispiel", profile="virtuell",
                            channels=3, camera_index="Demo", plan={"steps": 1})
run.append({"phase": "sample", "channel": 1, "step_index": 0,
            "metrics": {"brightness": 0.4}})
run.checkpoint({"next_index": 1, "observation_count": 1})
run.finish({"next_index": 1, "observation_count": 1}, {"fixture": "Beispiel"})
print(inspect_archive(run.directory))
```

Jede Sitzung erhält ein neues Verzeichnis; gleichzeitige Startzeit und
gleicher Fixture-Name führen nicht zu einer Überschreibung. Beobachtungen
werden zuerst geschrieben und per `fsync` gesichert, dann wird das
Manifest atomar ersetzt. Scheitert die Manifestaktualisierung, bleibt
die bereits geschriebene Zeile erhalten; der Writer verweigert weitere
Schreibversuche dieser Sitzung und der vorhandene Leser zeigt die
abweichende Anzahl an. Zwischenstand und Kandidat werden nicht als
physischer Messnachweis oder Ausführungsfreigabe gewertet.

Ein einzelner Writer pro privatem Sitzungsverzeichnis, keine parallelen
externen Änderungen. Er prüft Dateiidentität, Größe, JSON-Format und die
bekannten Manifest-/Checkpoint-Inhalte; kein kryptografischer
Integritätsnachweis sämtlicher zuvor geschriebener JSONL-Zeilen. Die
Synchronisation einzelner Dateien ist kein garantierter Stromausfall-
oder Mehrdatei-Transaktionsnachweis. Keine Bild-/Videodateien, keine
automatische Fortsetzung, keine Kamera- oder Lichtausgabe; übergebene
Metadaten und Messwerte bleiben lokal. Vor dem Teilen privater Archive
stets deren Inhalt prüfen. Tests verwenden ausschließlich künstliche Daten.

### Rig-Zuordnung und Show-Beobachtungen speichern

`JoLight.vision_session_store.VisionSessionStore` übernimmt das bestehende
VisionStore-V1-Format (`rig_camera_map.json` und `sessions/show_*.json`).
Der letzte Rig-Stand bleibt eine atomar ersetzte Datei; zwei
Show-Beobachtungen in derselben Sekunde überschreiben einander nicht.

```python
from pathlib import Path
from JoLight.vision_session_store import VisionSessionStore, read_show_session

root = Path("private-vision")
root.mkdir(exist_ok=True)
store = VisionSessionStore(root)
store.save_rig_map([{"fixture": "Demo", "screen_x": 0.4,
                    "screen_y": 0.6, "confidence": 0.8}], 0, (0, 0, 1, 1))
print(store.load_rig_map())
path = store.save_show_session({"frames": 2, "score": 92}, {"scene": "Demo"})
print(read_show_session(path)["summary"])
```

Fehlende Rig-Dateien ergeben `None`; beschädigte oder falsche Formate
führen zu einem Fehler. Die ROI enthält normierte Eckkoordinaten
(x0, y0, x1, y1); eine nicht gefundene Lampe hat zwei Null-Koordinaten
(JSON null). Fehlende Konfidenz bleibt unbekannt. Die gespeicherten
Show-Scores sind historische heuristische Werte, kein Beweis für
musikalische oder physische Qualität. Der Leser öffnet keine in
Metadaten vermerkten Videopfade. Übergebene Metadaten können private
Dateipfade enthalten und dürfen nicht ungeprüft geteilt werden.

Vertrauenswürdiges lokales Privatverzeichnis, keine konkurrierenden
Änderungen an der Rig-Datei. Show-Dateien werden nach vollständigem
Schreiben und Datei-fsync durch einen exklusiven Hardlink publiziert;
hierfür muss das lokale Dateisystem Hardlinks unterstützen. Kein
Überschreib-Fallback, keine garantierte Stromausfall-Transaktion.
Keine Kamera-, Video-, Licht- oder Netzwerkaktionen; ausschließlich
synthetische Tests.

### Langzeit-Lerndaten als Recognition-Dataset speichern und prüfen

`JoLight.recognition_dataset` übernimmt das bestehende V1-Format
von VisionStore: Manifest mit Langzeitplan und Zählern, JSONL mit
Locator-, Kalibrierungs-, Fehler- und weiteren Messdatensätzen.
Es ergänzt den bereits öffentlichen virtuellen Langzeitplan und
ist von den Fixture-Research-Einzelkanalarchiven getrennt.

```python
from pathlib import Path
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET
from JoLight.recognition_dataset import RecognitionDatasetWriter, inspect_dataset

root = Path("private-recognition")
root.mkdir(exist_ok=True)
plan = LongLearningPlan.create(LongLearningSettings(MODE_DATASET, ("Demo",), 60), 100)
writer = RecognitionDatasetWriter(root, plan.snapshot(100), "Demo-Kamera")
plan.next_fixture(101)
writer.append("locator", "Demo", {"screen_x": 0.4, "screen_y": 0.5})
plan.complete_current(accepted=False, now=102)
writer.checkpoint(plan.snapshot(102))
plan.stop()
writer.finish(plan.snapshot(103), "Beispiel beendet")
print(inspect_dataset(writer.directory))
```

Der gleiche Sitzungsname wird nicht wiederverwendet. Der Writer prüft
Planidentität und Fortschrittszähler, schreibt und synchronisiert jede
JSONL-Zeile vor dem atomaren Manifest-Update. Bei einem Schreibfehler
können bereits geschriebene Zeilen erhalten bleiben; der Writer setzt
die Sitzung nicht selbstständig fort. Der Leser
(`python3 -B -m JoLight.recognition_dataset PRIVATE-SITZUNG`) unterscheidet
fehlende Dateien, ungültige Zeilen, doppelte Sample-IDs und abweichende
Zähler. Plan- und Bildzähler sind deklarierte Angaben, keine überprüften
physischen Messungen. Der Reader verwendet die strenge öffentliche
V1-Planvalidierung; widersprüchliche ältere Pläne werden abgelehnt.

Ein einzelner Writer pro vertrauenswürdigem privatem Verzeichnis,
keine parallelen externen Dateiänderungen. Dateiidentität und Größe
sind kein kryptografischer Inhaltsnachweis. Standardmäßig keine Bilddateien,
keine Videopfade, Hardwarezugriffe, automatische Fortsetzung oder
Änderung der Fixture-Modelle. Messdaten und Metadaten bleiben privat.
Optionale Bildtripel werden im nächsten Abschnitt separat aktiviert.

### Optional private OFF/ON/Differenz-Bilder zu einer Locator-Messung

Die ursprüngliche VisionStore-Funktion `save_detection_images` ist
jetzt in den öffentlichen Recognition-Dataset-Writer eingebunden.
Nur ein explizit mit `save_detection_images=True` konfigurierter
Recognition-Dataset-Plan (`MODE_DATASET`) und ein eigener Speicheraufruf
erlauben Bilder. Es werden ausschließlich drei bereits übergebene,
gleich große BGR-Arrays (uint8) verarbeitet. Keine Kameraaufnahme.

```python
import numpy as np
from pathlib import Path
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_DATASET
from JoLight.recognition_dataset import RecognitionDatasetWriter, inspect_dataset

root = Path("private-recognition-images")
root.mkdir(exist_ok=True)
plan = LongLearningPlan.create(
    LongLearningSettings(MODE_DATASET, ("Demo",), 60, save_detection_images=True), 100)
writer = RecognitionDatasetWriter(root, plan.snapshot(100), 0)
_, sample_id = writer.append("locator", "Demo", {})
# Ausschließlich synthetisches Beispiel, kein Kamerabild.
off = np.zeros((16, 16, 3), dtype=np.uint8)
on = np.full((16, 16, 3), 100, dtype=np.uint8)
writer.save_detection_images(sample_id, (off, on, on - off))
print(inspect_dataset(writer.directory, include_images=True))
```

OpenCV encodiert JPEGs wie im Original mit Qualitätsstufe 82.
Bei fehlendem OpenCV wird das vorhandene Standardbibliothek-PNG-Verfahren
verwendet; ein Fehler im vorhandenen JPEG-Encoder wird nicht stillschweigend
umgangen. Der Writer prüft drei vollständige Bilder, Pixelgrenzen und die
tatsächliche Summe encodierter Bytes vor dem Schreiben. Standardobergrenze:
2.000.000.000 Bytes je Writer-Sitzung, bei Bedarf kleiner einstellbar.
Die Dateinamen `<sample_id>_off/on/diff.jpg` bzw. `.png` bleiben zum
ursprünglichen Format kompatibel. Jeder Locator-Datensatz erhält höchstens
ein vollständiges, nicht überschreibbares Tripel. Dateien werden zunächst
synchronisiert und anschließend ohne Ersetzen per Hardlink publiziert.
Das Dateisystem muss Hardlinks unterstützen. Bei einem Fehler bleiben
bereits publizierte Dateien diagnostizierbar; kein automatischer Wiederanlauf
oder Löschvorgang. Dies gewährleistet keine Mehrdatei-Stromausfalltransaktion.

`python3 -B -m JoLight.recognition_dataset PRIVATE-SITZUNG --image-inventory`
vergleicht optional Namen, Dateitypen und Größen mit Locator-IDs und
Manifestzählern. Unvollständige oder nicht exakt zuordenbare Tripel
(einschließlich eventuell gekürzter historischer Namen) bleiben unbestätigt.
Die Bildinhalte werden dabei nicht geöffnet oder bewertet; kein physischer
Messnachweis. Bilder bleiben im privaten lokalen Archiv, werden niemals
hochgeladen. Tests verwenden synthetische Pixelbilder.

### Interaktiver, virtueller 3D-Raumeditor

Der vorhandene Raumeditor wurde an das öffentliche, losgelöste
`RoomEditorModel` und den 3D-Renderer angebunden. Er benötigt Python mit Tk
und eine grafische Sitzung. Ein künstlicher Raum lässt sich so erstellen und
öffnen:

```sh
python3 -B -c 'import json; from JoLight.spatial_demo import example_room; from JoLight.room_editor_model import RoomEditorModel; print(json.dumps(RoomEditorModel(example_room()).snapshot(), indent=2))' > room-demo.json
python3 -B -m JoLight.room_editor room-demo.json
```

- Lampen oder Raumobjekte anklicken und auf ihrer Höhe ziehen; beim Ziehen
  bleibt der relative Klickpunkt erhalten. Ein Drag ergibt einen Undo-Schritt.
- Leere Fläche ziehen: Kamera drehen; rechts ziehen: verschieben; Rad: Zoom.
- Raummaße, Zonen und Objekte ändern, Lampen verteilen, Objekte kopieren,
  drehen oder auf den Boden setzen. Der Rasterfang ist optional.
- Ein neuer JSON-Snapshot kann exportiert werden. Vorhandene Dateien werden
  nicht überschrieben; nicht exportierte Änderungen bleiben im Arbeitsspeicher.
- Im JoLight-Desktop kann der Entwurf ausdrücklich in die vollständig
  inaktive aktuelle Sitzung übernommen werden; so verwenden die dahinter
  geöffneten Music-Lab-/Virtual-Venue-Fenster die neue Geometrie.
  „Setup-Kopie exportieren“ speichert Patch und Raum gemeinsam in einer
  neuen Datei, ohne die Sitzung zu verändern. Auch der alte Raumexport
  bleibt erhalten. Der Export benutzt die zu diesem Entwurf gehörende
  Patch-Kopie; eine fremde zwischenzeitliche Sitzungsänderung wird nicht
  stillschweigend mit ihr vermischt.
- Patch- und Raumeditor vergleichen vor der Sitzungsübernahme den
  Öffnungsstand (bzw. den letzten selbst übernommenen Stand) mit dem
  aktuellen vollständigen Setup. Ein veralteter Entwurf überschreibt
  keine neueren Änderungen. Bei Konflikt exportieren oder neu öffnen.
  Keine aktive Konfiguration oder Sicherung wird überschrieben.

Die originale Raumübernahme ist aus `jolight/room_editor.py` (bb7b10a2,
SHA256 `4cc16fadbd6b7ffa96f72c6276054151d5fbe1b5993644cd996b9f8ec20677b9`)
über den vorhandenen Sitzungs-Owner wieder angebunden, ohne das private
Speichern/Wiederherstellen produktiver Dateien. Original-AppUI SHA256
`e415e42107e20800f5c049364dc65fdf68750dd39252915e750d0101117c2a29`.
Software/Tests EUPL-1.2, Dokumentation CC-BY-SA-4.0.

Die gespeicherte Datei ist ein virtueller Geometrie-Snapshot (kein produktiver
Patch, keine Freigabe). Es gibt keine Geräteausgabe und keine physische
Aufstellungs- oder Kollisionsfreigabe. Geometrie, Drag, Undo, Export und
Render-Aufrufe sind ohne Display getestet; die vollständige interaktive
Tk-Sitzung benötigt eine separate Desktop-Abnahme.

**3D-Scan im Raumeditor:** Über „3D-Scan“ einen lokalen RoomPlan-JSON-,
OBJ- oder PLY-Scan auswählen. Hochachse und Voxelgröße einstellen, optional
die Raummaße übernehmen, dann die Vorschau prüfen und importieren.
Der Import nutzt die vorhandene Scan-Vereinfachung; die Vorschau enthält
Format, Maße und Zahl der virtuellen Flächen. Der tatsächlich geprüfte
Kandidat wird als ein Undo-Schritt übernommen, ohne die Quelle erneut
einzulesen. Ein inzwischen veränderter Raum muss erneut geprüft werden.
Vorhandene Objekte (auch frühere Scanflächen), Lampen und Zonen werden
nicht gelöscht oder verschoben. Falls die neuen Maße nicht zu vorhandenen
Positionen passen, wird der Import abgelehnt. Namens- und ID-Kollisionen
werden aufgelöst. Der Export enthält nur die Geometrie, keine Quellpfade,
Scan-Rohdaten oder Scan-Dichte-Metadaten. Die vereinfachten Flächen sind
virtuelle Planungshilfen und keine vermessene Kollisionsfreigabe. Die
grafische Sitzung selbst bleibt separat abzunehmen.

**Raum-Assistent und Eigenschaften:** Der ursprüngliche Assistent erzeugt
Hauptzone, Bühne und Tanzfläche aus fünf Raummassen. Vorhandene benutzerdefinierte
Zonen und Geometrie bleiben erhalten, werden bei einer Raumverkleinerung wie
bei „Raummaße“ an den neuen Rahmen angepasst. Optional werden Nicht-Haze-Geräte
an der Stirnseite angeordnet. Alles ist ein Undo-Schritt. „Auswahl bearbeiten“
öffnet die numerischen Eigenschaften eines ausgewählten Gerätes oder Objektes,
„Zone bearbeiten“ die gewählte Zone. Position, Zielzone, Strahlradius, Maße, Name,
Gruppe, Drehung und Lichtverhalten sind entsprechend dem Objekttyp änderbar.
Ungültige Werte werden abgelehnt, ohne Teiländerungen zu speichern.
Die Hauptzone folgt weiter der Raumgröße. Die virtuelle Beam-Prüfung nutzt
die vorhandene statische Raumprüfung für Moving-Posen und zeigt das
Mittellinienergebnis, ohne die Planung oder reale Geräte zu verändern.
Sie ist kein Nachweis physischer Strahlfreiheit oder Sicherheit.

### Kalibrierungsergebnisse aus einer Langlern-Sitzung speichern

Der ursprüngliche `persist_calibration_result`-Pfad ist nun mit dem
öffentlichen V1-Dataset-Writer und dem V3-Kandidatenarchiv verbunden:

```python
from JoLight.vision_autonomy import LongLearningPlan, LongLearningSettings, MODE_RIG
from JoLight.recognition_dataset import RecognitionDatasetWriter
plan = LongLearningPlan.create(LongLearningSettings(MODE_RIG, ("demo-1",), 3600), now=100)
plan.next_fixture(now=101)
# Beide Verzeichnisse müssen vorher lokal und privat angelegt worden sein.
writer = RecognitionDatasetWriter("private-datasets", plan.snapshot(101), 0)
receipt = writer.record_calibration({
    "fixture": "demo-1", "profile": "demo", "camera_index": 0,
    "created_at": 101, "accepted_for_learning": True, "confidence": .8,
    "roi": [0, 0, 1, 1], "brightness_gamma": 1.4
}, candidate_root="private-candidates")
print(receipt)
```

Der Writer liest den Modus und die aktive virtuelle Lampe aus seinem
gespeicherten Plan-Checkpoint. Nach einem Planwechsel zuerst den neuen
Checkpoint speichern; fremde Lampen, Kameras, Zyklen und ungültige
Qualitätsflags werden abgelehnt. Im Modus `recognition_dataset` wird nur
die vollständige JSONL-Kalibrierungsprobe gespeichert, auch bei angegebener
Kandidatenablage. Single-/Rig-Lernen verlangen eine explizite private
Kandidatenablage; nach der Dataset-Quittung wird der geprüfte V3-Kandidat
mit derselben Session- und Sample-ID verknüpft. Akzeptierte und abgelehnte
Qualitätsergebnisse bleiben getrennt auswertbar; das aktive Lichtmodell
wird nie geändert. Die virtuelle Planverwaltung wird nicht automatisch
fortgeschrieben.

`candidate_status` ist `dataset_only`, `recorded` oder
`candidate_unconfirmed`. Beim dritten Status ist die Dataset-Probe bereits
gespeichert, aber die zweite Speicherung nicht bestätigt. Via
`inspect_dataset` und `read_archive` den Zustand und die Sample-ID
prüfen; keinen automatischen Wiederholungsversuch starten. Ein Fehler
beim Dataset-Schreiben verhindert die Kandidatenspeicherung. Keine
Mehrdatei-Transaktion, kein Wiederanlauf, kein Kamerazugriff oder
physischer Messnachweis. Das Beispiel enthält ausschließlich synthetische
Daten.

### Gemeinsamer Vision-Lab-Archivbericht

Die ursprüngliche Vision-Lab-Auswertung für Lampenprofile, Rig-Kamerazuordnung
und gespeicherte Shows ist als portabler, rein lesender Bericht verfügbar.
Sie verbindet die vorhandenen öffentlichen Archivleser:

```bash
python3 -B -m JoLight.vision_report private-vision-copy > private-vision-report.html
python3 -B -m JoLight.vision_report private-vision-copy --dataset private-dataset-copy --research private-research-copy --json
```

Der explizite stabile Archivordner kann die ursprüngliche V3-Datei
`fixture_vision_profiles.json`, das getrennte Kandidatenarchiv
`fixture_vision_candidates.json`, die V1-Rig-Karte sowie den Ordner
`sessions` enthalten. Profilwerte werden aus den gespeicherten Läufen
neu berechnet; alte zusammengefasste Modelle werden nicht als Beweis
übernommen. Die letzten zwölf Show-Dateinamen werden geprüft und die
Zahl nicht geprüfter bzw. fehlerhafter Dateien wird ausgewiesen.
Optional können je ein kopiertes Erkennungsdataset und ein Forschungsarchiv
angegeben werden. Fehlende, ungültige und nicht ausgewählte Quellen sind
unterschieden. Fehlende Koordinaten und Kennzahlen bleiben unbekannt.
Keine Verfolgung der gespeicherten Video-/Dateipfade, keine Hardwarezugriffe,
kein Modellwechsel. Berichte enthalten lokale Profil-/Fixture-Namen und
bleiben privat; die Veröffentlichung umfasst ausschließlich Quellcode und
synthetische Tests. Der Bericht bestätigt keine physische Kalibrierung.

### Systemaudio-Eingang praktisch prüfen

Der vorhandene Windows-Systemaudio-Test ist mit dem öffentlichen
`AudioAnalyzer` nutzbar. Erfasst werden nur Anzahl und maximale Pegelwerte
für den vom Nutzer ausdrücklich gewählten Loopback-Eingang:

```bash
python3 -m JoLight.audio_loopback_check --list
python3 -m JoLight.audio_loopback_check --source "pawp:1" --seconds 6
```

Der zweite Befehl ist nur ein Beispiel: den exakten Token der eigenen
Liste verwenden. Für Windows-WASAPI muss PyAudioWPatch, für den
SoundCard-Systemaudio-Eingang SoundCard installiert sein. Beide Wege
prüfen auch unmittelbar vor dem Öffnen, dass der Eingang als Loopback
gekennzeichnet ist. Kein automatischer Wechsel auf ein Mikrofon.
Während der kurzen Prüfung kann bereits laufender Ton analysiert werden;
das Programm startet keine Wiedergabe und speichert keine Audiodateien.
Es unterscheidet `signal_detected` (0), `low_signal` (5),
`no_frames` (4), `capture_failed` (3) und `cleanup_unconfirmed` (6).
Letzteres bedeutet, dass der Aufnahmeworker noch nicht nachweislich
beendet ist: nicht erneut starten, sondern den lokalen Zustand prüfen.
Ungültige Quellenauswahl liefert 2. Die Pegelschwelle basiert wie im
Original auf relativer Analyse-Energie; sie beweist keine musikalische
Erkennung, langfristige Stabilität oder Hardwareabnahme. Die automatischen
Tests nutzen synthetische Signalblöcke und simulierte Geräte, keine
Aufnahme eines realen Windows-Ausgangs.

### Teacher-Abstimmung im virtuellen Betrieb

Das vorhandene Training aus `train_teacher.py` ist als eigenständiger
Offline-Vergleich nutzbar:

```bash
python3 -m JoLight.teacher_training --output teacher-candidate.json
```

Die ursprünglichen 23 Rasterversuche für Dinner, Rock und Party
vergleichen Aktivität, Akzentdauer und Strobe-Skalierung bei 30 fps
an den vier vorhandenen synthetischen Shows. Der Ausgangswert und alle
Versuche werden protokolliert. Ein Kandidat muss einen höheren mittleren
Teacher-Score erreichen und darf keine zuvor bestandene Prüfung verlieren;
bei Gleichstand bleibt die bisherige Einstellung erhalten. Der kombinierte
Kandidat wird erneut ausgewertet. Das JSON wird ausschließlich neu
angelegt, niemals als aktive Konfiguration übernommen. Alle Werte
betreffen virtuelle Frames; es wird kein Licht-, Audio- oder Nebelgerät
angesprochen. Ein bereits maximaler Score bedeutet nur, dass die
vorhandenen synthetischen Kriterien ausgeschöpft sind, nicht dass die
reale Show perfekt ist.

### Testdienst-Vorprüfung mit vorhandenen Zustandsdaten

Der vorhandene Dienstcheck aus `test_services.py` prüft Testprofil,
Patch, Build, konfigurierte Ausgaberoute und aufgezeichnete Kamera-
und Ausgabezustände gemeinsam. Drei ausdrücklich ausgewählte lokale
JSON-Dateien genügen:

```bash
python3 -m JoLight.test_services profile.json setup.json copied-status.json
```

Der Aufbau von `profile.json` und `setup.json` entspricht der
Testprofil-Vorschau. Die dritte Datei enthält die vorhandenen
Statusfelder, beispielsweise rein fiktiv:

```json
{
  "build": {"version":"example", "commit_sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "dirty":false},
  "output_backend_name":"example-backend",
  "output_enabled":true,
  "camera_status":{"calcam":{"connected":true}}
}
```

Der Build muss eine vollständige angegebene Commit-SHA und einen
ausdrücklich unveränderten Stand melden. Das ist keine unabhängige
Git-Prüfung. Fehlende, getrennte und falsch typisierte Kamerazustände
werden unterschieden; alle erforderlichen Rollen bleiben sichtbar,
auch wenn das Profil einen degradierten Betrieb vorsieht. Ein
konfigurierter Ausgang bedeutet nicht, dass er tatsächlich funktioniert.
Die Auswertung gibt keine privaten Kameradetails aus und nimmt keine
Verbindung auf. Sie liefert 0 bei bestandenen Snapshot-Prüfungen,
1 bei offenen Prüfungen und 2 bei ungültigen Eingaben. Aktualität,
echte Gerätebereitschaft und Ausführungsberechtigung sind damit
ausdrücklich nicht nachgewiesen.

### Abgeschlossene Testläufe nachvollziehen

Die Zustände und Ergebniszusammenfassung des vorhandenen TestOrchestrators
sind für die lokale Auswertung seiner V1-Berichte verfügbar:

```bash
python3 -m JoLight.test_session_audit profile.json copied-session-folder
```

Der angegebene Ordner enthält die ursprünglichen Namen `session.json`,
`fixtures.json`, `groups.json`, `learning.json` und `errors.json`.
Das Programm prüft Profilkennung, Zustandsverlauf, Ende, berichtete
Freigabe, Fixture-Abdeckung und die erkennbare Ergebnisstufe.
Fehlende, doppelte, fremde oder übersprungene Fixture-Ergebnisse sind
kein erfolgreicher vollständiger Test. Ein Fehler bei einer vorgesehenen
Gruppen- oder Lernprüfung kann das Gesamtergebnis ebenfalls verschlechtern.
Ein als simuliert protokollierter Lauf wird nicht als reale Messung gewertet.
Auch ein konsistenter Fehlerbericht ist möglich: Exitcode 0 bedeutet
Konsistenz, nicht zwingend einen bestandenen Test. Exitcode 1 kennzeichnet
offene oder widersprüchliche Ergebnisse, 2 ungültige Eingaben.

Die Kopie und das passende Profil müssen vom Anwender ausgewählt sein.
Nebenberichte enthalten im ursprünglichen Format nicht durchgehend
eine eigene Sitzungsbindung; daher ist ihre Herkunft damit nicht
kryptografisch belegt. Es werden nur die festen Dateien gelesen,
keine referenzierten Bilder oder anderen Pfade. Ausgegeben werden
Zustände, Zähler und Diagnosecodes, keine privaten Gerätekennungen
oder Fehlertexte. Keine Wiederaufnahme, keine Freigabe und kein
Hardwarezugriff.

## Zusammenhängendes Offline-Lernmodul für Fixture Research

Die vorhandene VisionLab-Lernkette für bereits aufgezeichnete bzw. künstliche
Beobachtungen ist als zusammenhängender Python-Baustein verfügbar:

- `research_hints.py` und `learning_metadata.py`: statische Profilsemantik,
  adressunabhängige Fixture-Identität und semantischer Profil-Fingerabdruck.
- `fixture_research_integration.py`: typisierte Schritte, Beobachtungen,
  Herkunft, abgelehnte Versuche, Kandidaten und unbestätigte Knowledge-Evidenz.
- `autonomous_learning_planner.py`: priorisierte, begrenzte Lernplanung auf
  Basis der offenen Wissenslücken; gleiche Schritte für überlappende
  Wissensbereiche werden nur einmal eingeplant.
- `learning_session.py`: zustandsbehaftete Offline-Sitzung, Ergebnisannahme,
  unveränderlicher Plan, Checkpoint (Schema 3), Wiederherstellung sowie
  Basis- und Expertenansicht.

Die statischen Profilannahmen stammen aus der ursprünglichen
Forschungsplanung; sie sind keine bestätigten Geräte- oder Firmwaredaten.
Die ursprünglichen Forschungsmodule, ihr Datenmodell und ihre Tests wurden
zusammen übernommen. Das Sitzungsmodul meldet im Bericht die Version
1.16.0 als **Herkunftsversion des Lerncodes**, nicht als Release-Version
des gesamten öffentlichen JoLight. Laufende Hardware-Forschung,
Art-Net-Ausgabe, Live-Kamera- und Test-Worker sind nicht Teil dieses
Pakets.

### Eine vollständige Lernkette ohne Geräte prüfen

Installiere im Repository-Hauptordner die Offline-Abhängigkeiten für
NumPy / die optionalen Bildanalysewege, falls sie fehlen:

```bash
python3 -m pip install -r JoLight/requirements-audio.txt -r JoLight/requirements-camera-opencv.txt
python3 -m unittest discover -s tests -p test_learning_public_bundle.py -v
```

Der integrierte Test verwendet keine echten Fotos oder Geräte: Er erzeugt
eine Fixture-Identität, prüft den Fingerabdruck, erstellt einen Lernplan,
wertet eine künstliche Helligkeitsbeobachtung aus, nimmt den Kandidaten in
einer Sitzung an und lädt den Checkpoint aus einem temporären Verzeichnis
wieder. Erwartet: alle Tests grün, keine Ausgabe am Gerät und kein
bestätigtes Gerätewissen. Für die separate vollständige Lernmodulprüfung:

```bash
python3 -m unittest discover -s tests -p test_fixture_research_integration.py -v
python3 -m unittest discover -s tests -p test_autonomous_learning_planner.py -v
python3 -m unittest discover -s tests -p 'test_learning_session*.py' -v
```

Beispiel für die reine Auswahl von Forschungsfragen über die öffentliche API:

```python
from JoLight.learning_metadata import learning_fixture_identity, learning_profile_fingerprint
from JoLight.fixture_research_integration import semantic_steps
from JoLight.autonomous_learning_planner import plan_learning, PlannerPolicy

identity = learning_fixture_identity("spotone_11")
print(learning_profile_fingerprint("spotone_11"))
plan = plan_learning(identity, None, semantic_steps(identity), PlannerPolicy(max_steps=4))
print(plan.to_json())
```

Der Plan ist **keine Ausführungsberechtigung** und löst keine DMX-,
Kamera- oder Netzwerkaktion aus. Auch die Sitzungsfreigabe gilt
ausschließlich für die lokale Erfassung von Kandidaten mit exakt
`NullOutput`. Für eigene Beobachtungen müssen die Aufrufer echte
Herkunftsdaten zur Auswertung übergeben und den Checkpoint-Pfad
ausdrücklich in einem vertrauenswürdigen privaten Arbeitsordner wählen.
`save()` ersetzt einen vorhandenen Checkpoint desselben gewählten
Pfads atomar; keine Produktivpfade verwenden. Die Prüfsumme ist eine
Konsistenzprüfung, keine Signatur. Akzeptierte Kandidaten benötigen beim
Laden die ursprünglichen im Prozess geprüften Berichte; gespeichertes
JSON allein stellt keinen erneuten Nachweis dar. Keine automatische
Übernahme in aktives Gerätewissen oder reale Ausgangsfreigabe.

## Drei-Kamera-Beobachtung aus expliziten Quellen

Der ursprüngliche `ThreeCameraObservationProvider` bindet eine CalCam
und zwei KiCams an den bestehenden V1-Beobachtungsvertrag. Die öffentliche
Fassung übernimmt die vorhandenen, bereits geöffneten Quellen ausdrücklich,
anstatt selbst USB, WLAN oder Geräte zu suchen oder zu öffnen. Der Aufrufer
muss eindeutige erwartete Rollen-IDs und geeignete, eigene autorisierte
Kameraadapter bereitstellen; auch eine fehlende Quelle bleibt als Fehler
ihrer Rolle sichtbar. Konstruktion und Status lösen keine Kameraabfrage aus.

```python
from JoLight.three_camera_provider import ThreeCameraObservationProvider

# Bereits separat und ausdrücklich geöffnete eigene Adapter übergeben.
# expected_ids enthält die drei Rollen calcam, kicam_left, kicam_right.
provider = ThreeCameraObservationProvider(
    expected_ids, calcam=calcam_preview,
    kicams={"kicam_left": left_transport, "kicam_right": right_transport},
)
try:
    private_observations = provider.capture(measurement_id="measurement-1",
                                            session_id="session-1")
finally:
    provider.close()
```

Der Aufrufer verwendet pro Sitzung eindeutige Mess-IDs. Die CalCam
muss die an `read_fresh` übergebene Publikationsgrenze überschreiten,
und die zurückgegebene ID muss zum aktuellen Preview-Zähler passen.
Die KiCam-Aufnahmen laufen seriell und abwechselnd links/rechts bzw.
rechts/links; die Ergebnisreihenfolge bleibt fest. Vorhandene
`KiCamNetworkTransport`, `StockKiCamTransport` und
`FallbackKiCamTransport` besitzen bereits ihre Identitäts- und
Rückfallprüfungen, die der Provider nicht wiederholt. Ein `UnifiedFrame`
muss die gebundene Rolle/ID, die aktuelle Anfrage-/Empfangszeit,
gegebenenfalls eine neue Sequenz derselben Route und die tatsächlich
dekodierte JPEG-Geometrie bestätigen. Jede Kamera hat einen eigenen
FrameAnalyzer; bei Sitzung, Route oder Fehler wird die Bewegungsvergangenheit
entsprechend getrennt. Ein Ausfall unterdrückt die anderen Beobachtungen
nicht. Die gebundenen Quellen werden einmal freigegeben, auch bei
einem Fehler in einer Freigabe. `status()["release_calls_ok"]` bleibt dann
false; eine fehlgeschlagene Freigabe ist kein bestätigter Geräteabschluss.
Fehlerkategorien unterscheiden Transport, Identität, Anfragezeit, Sequenz,
JPEG, Geometrie und Analyse, ohne private Ausnahmetexte zu übernehmen.

CalCam-Hashes beziehen sich auf das dekodierte BGR-Bild, KiCam-Hashes
auf JPEG; diese sind **Softwarebelege**, keine Synchronisation bzw.
kryptografisch bestätigte optische Messung. Nur gemessene Kamerametriken
werden an die existierende Fusion übergeben, keine angenommene
Leuchtenreaktion, kein Gerätewissen und keine DMX-Freigabe. Rohbilder
werden nicht gespeichert; Rückgaben mit Identitäten und Inferenzmetadaten
sind privat zu behandeln. Software ohne Kameras testen:

```sh
python3 -m pip install -r JoLight/requirements-camera-opencv.txt
python3 -m unittest discover -s tests -p test_three_camera_provider.py -v
```

Herkunft: Original `jolight/camera_observation.py` aus Stand
`bb7b10a2e935562137fdf4a150cdab294e90ebc0`
(SHA256 `a5381b9da7472beaa111f4864a374605723d6b037688bc1386f6bfbc3dcb3a4f`),
ursprüngliche `tests/test_three_camera_provider.py` (SHA256
`4f6f5b5402c750c3d61850b0fb3be7db7c0de133a8de3ed205d276cd4a58bb66`).
Originale Quellbytes vor Anpassung bestätigt. Die Originalfälle (Serien-
/Netzwerk-Rückfall, Teilfehler, abwechselnde Reihenfolge, Freigabe und
isolierte Historie) werden an die vorhandenen öffentlichen Adapter gebunden
und mit künstlichen IDs, tatsächlichem JPEG-Decoder und synthetischen
Bildern geprüft; der Gateway-Test nutzt auch den vorhandenen echten
HTTP-Adapter an einem künstlichen lokalen Loopback-Server. Es wird keine
private Gerätezuordnung übernommen, kein
Gerät gesteuert und die reale Drei-Kamera-Abnahme bleibt separat offen.
Neue Software und Tests EUPL-1.2, Doku CC-BY-SA-4.0.

## Zusammenhängende Kamera-Beobachtung und Lernablauf

Das ergänzende Originalmodul verbindet die typisierte Kamera-Beobachtung mit
dem bereits veröffentlichten Lernplan und der Research-Auswertung:

- `camera_observation.py` enthält den ursprünglichen V1-Beobachtungsvertrag
  (`CameraObservation`), die Abbildung aus dem vorhandenen
  `kicam_transport.UnifiedFrame` sowie `FusedEvidence` und deterministische
  Fusion. Kameraabhängige Messwerte bleiben getrennt von semantischen
  Fixture-Aussagen. Mehrfache Rollen, Geräte- oder Beobachtungs-IDs werden
  abgewiesen; unklare Bilder sind nicht automatisch Kamerafehler.
  Fehlende semantische Aussagen (null) werden weder als Bestätigung noch
  als Gegenbeleg gezählt. `fixture_response` muss ausdrücklich boolesch
  sein; gleichartige ungültige Werte begründen keinen gültigen Befund.
  Die ursprünglichen Beobachtungen bleiben im Audit erhalten.
- `autonomous_learning.py` enthält den vorhandenen endlichen
  `AutonomousLearningExecutor`: vorbereitete Probe, Referenzzustand,
  injizierte Beobachtung, Fusions- und Research-Ergebnis, Protokollierung,
  Kandidatenprüfung, Abbruch/Blackout und geordnete Weiterarbeit.
  Die statischen Referenzannahmen stehen in `research_hints.py`.
- Die Originaltests verwenden künstliche Beobachtungen und einen
  **reinen Speicher-Testadapter**. Sie prüfen auch Autorisierung,
  mechanische Freigabe, gleichzeitige Aufrufe, Unterbrechung, Referenz,
  abweichende Sitzungen, Persistenzfehler und den begrenzten Wiederholungsfall.

```bash
python3 -m unittest discover -s tests -p test_camera_observation_model.py -v
python3 -m unittest discover -s tests -p test_autonomous_learning_v1.py -v
```

Der Code startet weder einen Kameradienst noch einen Netzwerk- oder
DMX-Ausgang. Die Aufrufer liefern einen vorbereiteten Lernplan,
einen Beobachtungs- und Research-Callback sowie einen ausdrücklich
gewählten privaten Audit-Pfad. Für einen Offline-Lauf ist die vorhandene
`NullOutput`-Klasse vorgesehen. Sie sendet keine Daten an Geräte und ruft
auch den Kandidatenspeicher-Callback nicht auf. Die im Test ersatzweise
verwendeten Speicheradapter demonstrieren nur die Schnittstellenlogik.

Die generische Ausgabeschnittstelle des Originalmoduls verlangt explizite
lokale Freigabe durch den aufrufenden Betreiber; für Pan/Tilt ist zusätzlich
die mechanische Freigabe nötig. Eine Änderung am vorbereiteten Plan,
Budget oder Hilfskanalzustand übernimmt keine alte Autorisierung.
Automatisches Umplanen darf innerhalb genehmigter Punkte umordnen; bei
neuem Umfang muss der Auftraggeber die neue Vorbereitung prüfen.
Die booleschen Freigabewerte sind Schnittstellenparameter, **kein**
eigenständiger Nachweis einer Bedienhandlung. Die konkrete
Art-Net-/Hardware-Integration und Kameraerfassung sind nicht Teil
dieses Pakets und nicht praktisch abgenommen.

Ein Audit enthält berichtete Beobachtungen einschließlich Kamera-ID,
Mess-ID, Sitzung, Ergebnis, geprüfter Kandidatendaten und
Softwareherkunft. Die Herkunftsdaten sind keine authentifizierte
physische Messung; `real_camera_observation` bleibt false.
`simulation_output` kennzeichnet ausschließlich die Nutzung von
`NullOutput`, nicht die physische Echtheit eines anderen Adapters.
Auditdateien können private Metadaten enthalten und gehören nicht in
GitHub. Die separate Sitzungsdatei wird vor dem Spiegel der letzten
Sitzung geschrieben; ein Speicherfehler beendet den Lauf. Beide Dateien
sind jeweils atomare Ersetzungen, jedoch keine gemeinsame
Mehrdateien-Transaktion. Kein automatisch bestätigtes Gerätewissen.

## Zusammenhängende lokale Hue-Umgebungsbeleuchtung

Das ursprüngliche Hue-Ambient-Paket verbindet die schon öffentliche
Kamera-Footprint-Analyse und Szenenplanung mit dem lokalen Hue-v1-Client.
`JoLight.hue_ambient` stellt die öffentlichen Datenmodelle, Analyse,
Lampen-/Rauminventar und `HueBridgeClient` / `HueConfigStore` gemeinsam
bereit. Die bisherige Offline-Analyse bleibt unverändert.

Der Client ist standardmäßig **nur lesend**. Ein Aufrufer wählt die
vorhandene Bridge und kennt seinen privaten App-Schlüssel. Die HTTP-v1-
Schnittstelle verwendet eine ausdrücklich angegebene lokale IPv4-Adresse
(RFC 1918 oder Loopback) und keine Weiterleitungen, DNS-Namen, Proxys oder
Cloud. Ein Hue-v1-App-Schlüssel liegt auf dem vertrauenswürdigen LAN im
Klartext im API-Pfad; die Schnittstelle ist kein verschlüsselter oder
kryptografisch authentifizierter Gerätekanal. Keine Portfreigabe nach außen.

Verfügbare Bausteine:

- Lesende Bridge-Identität, Lampen, Räume/Zonen und vollständiger Zustand
  einer expliziten Lampenauswahl; optionale begrenzte SSDP-Discovery
  muss selbst aufgerufen werden. Discovery verfolgt keine angebotenen URLs.
- Lokale Kopplung nur auf ausdrücklichen Aufruf mit Bedienerbestätigung;
  Bridge-Link-Taste und tatsächliche Geräteverbindung bleiben eine lokale
  Voraussetzung. Fehler enthalten keine App-Schlüssel.
- Private Konfiguration und jeweils eine explizite Pending-/Last-Restore-
  Datei im gewählten existierenden privaten Verzeichnis. App-Schlüssel und
  Zustand bleiben lokal, beim Schreiben wird eine private temporäre
  Datei vor atomarem Ersetzen verwendet. Alte ungebundene
  V1-Restore-Dateien dürfen nicht automatisch wiederhergestellt werden;
  der neue V2-Zustand ist an Bridge-ID und ausgewählte Lampen gebunden.
  Für jede Konfiguration ein eigenes Verzeichnis verwenden.
- Explizite Steuerfreigabe für eine gegebene Bridge-ID und ausgewählte
  Lampen, begrenzte Testhelligkeit 0–15 %, optional Farbtemperatur/Farbe,
  vorgeschlagene Umgebungsszenen und Abschalten der ausgewählten Lampen.
  Der Rückfall auf reine Helligkeit erfolgt nur bei expliziter
  Ablehnung eines nicht unterstützten Farbparameters der betreffenden
  Lampe; unklare Netzwerkfehler lösen keinen automatischen Test-Wiederholungsversuch aus.
- Ursprüngliche gestufte Wiederherstellung (Aufwecken, Farbe, Helligkeit,
  Ein-Zustand; vorher ausgeschaltete Lampen bleiben aus), begrenzte
  Wiederholungen und verzögerte Status-Rücklesung. Vorab werden alle
  Zustände und Lampen geprüft; eine nicht bestätigte Lampe bleibt im
  Fehlerbericht. Eine komplette Szenenänderung ist keine atomare
  Mehrlampen-Transaktion. Statusprüfung prüft den Bridge-Zustand, nicht
  die tatsächliche physische Helligkeit.

Die Konfiguration aktiviert keinerlei Dienste. Eine lokale Anwendung
muss vor einem Test die explizit ausgewählten Zustände erfassen und
die Wiederherstellung vorbereiten. Die API enthält keinen automatisch
ausgeführten Zeitplan, keine Steuerung fremder Lampen, keinen
pauschalen Vollhelligkeitsabschluss und keine Integration in eine
laufende VisionLab-Sitzung. `full_brightness_hue_target()` erzeugt nur
einen separaten Ziel-Datensatz; er wird von keinem Ablauf implizit angewandt.

### Ohne echte Bridge testen

```bash
python3 -m unittest discover -s tests -p test_hue_bridge.py -v
```

Die Tests verwenden ausschließlich erfundene Lampen/Zustände, einen
Testadapter, ein temporäres privates Dateiverzeichnis und einmal
einen lokalen HTTP-Loopback-Server. Es werden keine echten Hue-Geräte
gekoppelt oder geschaltet. Der Code für Lesen, explizite Kopplung,
Zustandsprüfung, begrenzte Steuerung und Restore ist zusammen verfügbar;
eine reale Geräteabnahme bleibt getrennt.

Die beschriebenen Funktionen sind keine Voraussetzung für die
bisherige Offline-Auswertung oder für den bereits vorhandenen
Shelly-/JoHome-Betrieb.

## Zusammenhängender mobiler Testmonitor

Neben dem bisherigen statischen Snapshot-Bericht ist nun der ursprüngliche
lokale Live-Monitor als eigenständiger Python-Baustein verfügbar:
`JoLight.mobile_monitor.MobileMonitorState` und `MobileMonitorServer`.
Er übernimmt ausschließlich ausdrücklich bereitgestellte Statuswerte.
Es gibt keinen Kamera-Öffnungs-, Geräte-, Steuerungs- oder Stop-Befehl über HTTP.

Der Monitor verwendet standardmäßig Loopback (127.0.0.1). Eine bestimmte
private LAN-IPv4-Adresse darf nur ausdrücklich als Bind-Adresse mit
`allow_lan=True` angegeben werden; Wildcard-Bindung, DNS-Raten und
Internetfreigaben sind nicht vorgesehen. Die bestehende ursprüngliche
URL-Token-Methode ist übernommen; der Schlüssel wird zufällig generiert
oder aus einer ausdrücklich gewählten privaten Datei geladen. Der Token
ist wie ein Passwort zu behandeln. HTTP im eigenen LAN ist **nicht**
verschlüsselt; eine darüberhinausgehende Freigabe erfordert eine separat
abgenommene geschützte Verbindung. Keine Tokens, Bilder oder privaten
Statusmeldungen in GitHub einstellen.

```python
from JoLight.mobile_monitor import MobileMonitorState, MobileMonitorServer

state = MobileMonitorState()
state.update(status="Künstlicher Test", running=True, completed_runs=0)
monitor = MobileMonitorServer(state, port=8765)
print(monitor.start())  # nur im eigenen lokalen Terminal anzeigen
try:
    input("Enter zum Beenden: ")
finally:
    monitor.stop()
```

Der Browserstatus und der JSON-Endpunkt unterscheiden fehlende Werte
von Nullwerten und prüfen die Aktualität des Snapshot-Zeitstempels.
Der Server bietet nur exakt autorisierte GET-Routen unter dem Tokenpfad.
Unbekannte Routen, falscher Host, falscher Token und Schreibmethoden werden
abgewiesen. Die Bildroute ist standardmäßig nicht verfügbar. Sie benötigt
sowohl `MobileMonitorState(allow_frames=True)` als auch
`MobileMonitorServer(..., share_frames=True)`; nur vom Aufrufer explizit
gelieferte begrenzte JPEG-Kandidaten werden temporär vorgehalten.
Abgelaufene oder ungültige Frames werden nicht als aktuelles Bild angeboten.
Die Bildrahmenprüfung ist keine bildinhaltliche oder physische
Kamera-Verifikation.

Für einen Neustart-stabilen Token kann eine vorhandene private
Dateiablage ausdrücklich gewählt werden:

```python
from pathlib import Path
from JoLight.mobile_monitor import load_or_create_monitor_token
token = load_or_create_monitor_token(Path("private-directory") / "mobile.json")
```

Beschädigte oder nicht private Token-Dateien werden nicht stillschweigend
überschrieben. Der ausgewählte Port wird nicht automatisch gewechselt.

### Test ohne Geräte

```bash
python3 -m unittest discover -s tests -p test_mobile_monitor_live.py -v
```

Die Tests starten nur einen kurzlebigen Loopback-Server mit erfundenem
Status und einem künstlichen Bildkandidaten. Sie prüfen echte HTTP-
Antworten, Token-/Host-Grenzen, fehlende Werte, Bildfreigabe und
Abschalten. Wer den Browser-Test auf Windows oder Linux ausprobieren
möchte, kann das obige künstliche Beispiel verwenden: Der Laufzähler
soll 0 anzeigen; nicht gemeldete Zähler bleiben als solche erkennbar;
das Kamerabild bleibt verborgen. Entsprechendes Feedback mit OS,
Python-Version und Commit ist unter dem bestehenden [Offline-Feedback](https://github.com/jokusen/Jo-System/issues/6)
willkommen. Bitte niemals den privaten Monitorlink oder echte
Geräteinformationen posten.

Die konkrete Integration in das produktive VisionLab sowie die lokale
Handy-Erreichbarkeit sind davon getrennt und nicht praktisch abgenommen.

## Zusammenhängende Softwareübergabe prüfen

Das [Delivery-Bundle- und Capsule-Paket](delivery/README.md) stellt die
ursprüngliche V1-Validierung, verlustfreie lokale Kapselkodierung und
den exakten lesenden Git-Index-Vergleich bereit. Es ist kein neuer
Orchestrator und verändert keine Entwicklungs- oder Betriebsdienste.

## Zusammenhängende lokale Labor-Vorprüfung

Die [Labor-Vorprüfung](LAB_PREFLIGHT.md) enthält die ursprünglichen
Beobachtungsbausteine für Shelly-Aus-Zustand, CalCam/KiCam-Bildqualität
und Linux-USB-DMX-/QLC+-Prozessinventar. Sie nutzt vorhandene öffentliche
Adapter statt neuer Geräteimplementierungen und erteilt keine
Hardwarefreigabe.

## Historische CalCam-Firmware (Arduino)

Die [beiden ursprünglichen Arduino-Sketches v0.2.2](firmware/legacy-arduino/README.md)
sind mit Board-Konfigurationen als eigenständige historische Laborreferenz
verfügbar. Sie ersetzen nicht die laufende ESP-IDF-Entwicklung.
Die alten Bild- und Steuerungsendpunkte besitzen keine Authentifizierung;
keine produktive Installation oder Freigabe für gemeinsam genutzte Netze.

## Reproduzierbare synthetische Testmusik

Der [ursprüngliche synthetische JoLight-Musikkorpus](../training_music/README.md) kann mit einem eigenen lokalen Zielordner vollständig generiert und direkt im Music Lab analysiert werden. Drei eigene Trainingsreferenzen (Dinner, Rock, Party), keine privaten Audiodateien oder Hardwareausgabe.

## Softwareabnahme ohne Geräte

Der [ursprüngliche Selbsttest](SOFTWARE_ACCEPTANCE.md) bündelt vorhandene Regressionen und erstellt quellgebundene private Ergebnisberichte.
