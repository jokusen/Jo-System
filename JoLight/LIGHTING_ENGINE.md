# JoLight: Licht-Engine und Ausgabeeigentum

Die ursprüngliche `LightingEngine`, `OutputOwner`-Priorisierung und
`EngineResearchProbeOutput` sind als zusammenhängende Bausteine für
die vorhandenen Szenen, Rezepte, Fixture-Profile, Raumplanung und den
Lern-Executor verfügbar. Es wird keine neue Steuer- oder Geräte-Engine
eingeführt.

Die Engine beginnt dunkel/inaktiv, trennt die Auswahl einer Show vom
Scharfschalten der Ausgabe, glättet Bewegung, erstellt 512-Kanal-Frames
und hält Vorschau und den zuletzt vom **injizierten Sender bestätigten**
Frame auseinander. Die vorhandene öffentliche Rezeptbibliothek
`examples/recipe_reference` wird standardmäßig genutzt; mit
`recipe_root` lässt sich ein ausdrücklich ausgewähltes Preset-/Rezept-
Verzeichnis verwenden. Es werden keine impliziten gelernten Overlays
aus der Umgebung geladen.

## Offline ausprobieren

Vom Repository-Hauptverzeichnis aus:

```python
from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch
from JoLight.models import ShowIntent
from JoLight.outputs import NullOutput

adapter = NullOutput()
engine = LightingEngine([FixturePatch("Beispiel", "spotone_11", 1)], adapter)
frame = engine.render_frame(
    ShowIntent(scene="Party", section="drop", intensity=0.4), now=1.0
)
assert len(frame) == 512
print(list(frame[:11]), engine.last_fixture_intents["Beispiel"].recipe)
assert not engine.has_transmitted_frame
```

Der Aufruf erzeugt nur einen Frame im Speicher, schaltet keinen
Ausgang scharf und startet keinen Thread oder Netzwerksender. Alle
Ausgabe- und Konkurrenztests verwenden ausschließlich Speicheradapter.
Ein erfolgreicher Aufruf eines Adapters bedeutet **keine** bestätigte
physische DMX-Ausgabe oder Rückmeldung eines Scheinwerfers.

## Sicherheitsgrenzen

- Die bestehende BLACKOUT-Sperre hat Vorrang. Ein zuvor ausgewählter
  Frame darf nicht nach Abbruch, Übernahme oder erneuter Scharfschaltung
  unbemerkt zurückkehren. Eine neue Ausgabeeigentümerschaft widerruft auch
  laufende Fade-/Home-Übergänge. Eine besitzerlose Kalibrierung muss
  denselben Prioritätswechsel zum autonomen Test durchlaufen. Patchwechsel
  dunkeln den letzten Frame mit dem alten Patch ab, widerrufen Testframes
  und schalten die Ausgabe ab. Ein fehlgeschlagener Dunkel-Frame lässt
  den alten Patch und seine Referenz unverändert. Neu scharfschalten
  und Freigabe erteilen sind separate Schritte.
- Ein Test wartet nur auf seine exakte, weiterhin aktuelle Generation.
  Die Bestätigung einer anderen Generation reicht nicht.
- Automatische Musik-/Szenenplanung erzeugt keinen Nebel oder Lüfterlauf,
  selbst bei aktivierter früherer Haze-Einstellung; generische Profile
  nutzen für diese Kanäle den deklarierten sicheren Wert. Die automatische
  Forschungs-Ausgabeschnittstelle lehnt Haze-/Fan-Profile ab. Eine
  separate manuelle Hazer-Bedienung wird hier nicht eingerichtet.
- Rohe Forschungsframes sind keine Showframes; Laborfreigaben und
  mechanische Freigaben müssen ausdrücklich boolesch sein. Die bereits
  vorhandene Autorisierungslogik des Lern-Executors bleibt unverändert.
  Die Forschungs-Ausgabeschnittstelle darf nicht als unabhängige
  physische Freigabe genutzt werden. Ohne Positionsreferenz oder explizite
  mechanische Freigabe werden keine Kalibrierframes für einen Patch mit
  beweglichen Scheinwerfern erzeugt.
- Der Master greift nach Rollen und Rezepten. Eine zeitintegrierte Phase
  vermeidet Positionssprünge bei Tempoänderungen; kombinierte Dimmer
  blenden vom tatsächlichen Wert ab, nicht vom Maximum. Blackout setzt
  generische Steuer-/unbekannte Kanäle auf sichere Werte, auch als Basis
  einer Kalibrierung ohne bewegliche Geräte; nur Position
  und Bewegungsgeschwindigkeit werden beibehalten. Die Home-Rückfahrt
  interpoliert eindeutig zugeordnete 16-Bit-Achspaare als gemeinsamen
  Wert und hält nicht eindeutig zuordenbare Achsen unverändert; der
  Research-Adapter erkennt generische Bewegungsachsen anhand
  der Kanalzuordnung und verwendet deren längere Beruhigungszeit.

Keine Art-Net-Netzwerkimplementierung, GUI, Gerätekonfiguration,
private Patchdatei oder Halterungs-/Bewegungsfreigabe wird eingerichtet.
Die physische Schutz- und Installationsabnahme bleibt separat.

```bash
python3 -m unittest discover -s tests -p test_blackout_regression.py -v
python3 -m unittest discover -s tests -p test_output_ownership.py -v
python3 -m unittest discover -s tests -p test_research_output.py -v
python3 -m unittest discover -s tests -p test_safety_audit.py -v
```
