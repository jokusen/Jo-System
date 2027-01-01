# JoLight Desktop – Hauptoberfläche

Die ursprüngliche JoLight-Hauptoberfläche verwendet die veröffentlichten
Audio-, Lichtgehirn-, Engine-, Fixture-, Raumeditor- und Berichtsmodule. Sie
startet ohne Audioaufnahme, Netzwerk-Socket, DMX-Ausgabe, Show, Spotify-Abfrage
oder automatische Berichtübertragung.

## Start in der virtuellen Vorschau

Python 3.10+ mit Tkinter und den Abhängigkeiten aus `requirements-audio.txt`.
Optional kann eine lokale, ausdrücklich ausgewählte Audioquelle mit der
plattformabhängigen Audioaufnahme genutzt werden. Für die virtuelle Vorschau
ist keine Audiohardware notwendig. Die Demo erzeugt ausschließlich künstliche
**Merkmale**, keine Musik oder Audiodatei.

Aus dem Repository-Hauptordner:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r JoLight/requirements-audio.txt
mkdir -p -m 700 "$HOME/.jolight-local"
python -m JoLight.app_ui --private-root "$HOME/.jolight-local"
```

Unter Windows die entsprechende venv-Aktivierung und einen eigenen privaten
Arbeitsordner verwenden. Tkinter muss in der Python-Installation verfügbar
sein. Der Zustandsordner darf nicht in Git gelangen.

Die Oberfläche enthält die vorhandenen Betriebsarten, Audioanzeige,
Master/Blackout, echtes Patch-/Raummodell und semantisches lokales Feedback.
Die virtuelle 3D-Ansicht verwendet die dokumentierten **synthetischen**
Szenarien mit einer abgetrennten Kopie des aktuellen virtuellen Aufbaus,
nicht die tatsächliche Anlage. Das Patch- und das Raumfenster bearbeiten
jeweils einen getrennten Entwurf. „In diese Sitzung übernehmen“ ist nur
bei vollständig beendeter Show und Ausgabe möglich. Wurde die Sitzung
seit dem Öffnen anderswo geändert, wird der ältere Entwurf nicht
übernommen: exportieren oder das Fenster aus dem aktuellen Stand neu öffnen.
„Setup-Kopie exportieren“ erzeugt neue JSON-Dateien mit Patch und Raum
ohne Überschreiben des Originals; diese sind für den nächsten Start über
`--setup` verwendbar. Explizite Geräte-Instanzkennungen bleiben beim
Wechsel zwischen Desktop und virtueller Aufbaukopie erhalten; eindeutige
Kennungen sind für jede Fixture erforderlich (auch für deaktivierte).
Duplizieren übernimmt keine explizite Kennung der ursprünglichen Fixture.
Der reine Prüfbericht veröffentlicht keine Instanzkennungen.
Der Raumeditor bietet weiterhin den reinen Raumexport.
Im Patch-Fenster lassen sich lokale QXF/GDTF/JSON-Dateien pro Modus als
ungeprüfte Vorschau prüfen und deaktiviert exportieren. Keine Registrierung
in der aktiven Bibliothek und keine Gerätefreigabe.

Music Lab analysiert explizit gewählte lokale Audio-Dateien oder Korpora
mit dem beim Öffnen abgetrennten virtuellen Aufbau und kann bestehende
Auswertungs-JSONs lesen. Es spielt nichts ab und erzeugt keine Geräteausgabe.
Taste/Recipe Lab nutzen die veröffentlichten Berichts- bzw.
Vergleichsfunktionen. Keine aktive Rezeptpromotion durch diese Labore.

## Optionale Art-Net-Ausgabe

Eine vorhandene, korrekt geprüfte, getrennt gespeicherte Setup-JSON mit den
Schlüsseln `patch` (Fixture-Liste) und `room` (Raum, Zonen, Fixture-Positionen,
Objekte) ist Pflicht. Ein logisches Fixture-Universum 1 wird auf den expliziten
0-basierten Art-Net-Port des gewählten Ziels abgebildet. Der virtuelle
Beispielaufbau darf nicht als physische Konfiguration verwendet werden.

```sh
python -m JoLight.app_ui --private-root "$HOME/.jolight-local" \
  --setup /path/to/private-setup.json --artnet-target 127.0.0.1 --universe 0
```

Loopback ist nur für eine tatsächlich eingerichtete lokale Art-Net-Brücke
geeignet. Vor Ort muss der Bediener die Zielroute, die reale Patchbelegung,
alle Bewegungsbereiche und einen unabhängigen Blackout/Not-Aus prüfen sowie
sicherstellen, dass keine zweite Steuerung an die gleichen Geräte sendet.
Diese Software bestätigt keine physische Gerätewirkung.

1. Via „Neu laden“ eine echte Audioquelle auswählen und „Audio Start“.
2. Die Route im Fenster ausdrücklich vorbereiten (noch kein Show-Start).
3. Erst danach bewusst den Modus wählen. Audioabhängige Modi brauchen
   aktuelle echte Merkmale; Arbeitslicht ist die statische Ausnahme.
4. Ein Quellenwechsel oder Audioausfall deaktiviert die Ausgabe. Die Engine
   überwacht die Aktualität der Audio-Merkmale auch unabhängig vom Tk-Timer.
   BLACKOUT beendet Show/Tests; Freigabe startet nichts automatisch erneut.
5. Die Ausgabe vor Änderungen am Setup und beim Beenden deaktivieren. Bei
   einer Art-Net-Fehlermeldung ist die physische Abdunklung nicht bestätigt.

Synthetische Merkmale und eine physische Route schließen sich in diesem
Fenster aus. Hazer bleiben unter getrennter manueller Bedienung. Die
persönliche Spotify-Spielersteuerung ist absichtlich **nicht** mit
Lichtplanung oder synchronisierten Visuals verbunden. Die ursprüngliche VisionLab-Oberfläche ist über „Vision Lab“ erreichbar.
Die [VisionLab-Anleitung](VISION_LAB_UI.md) beschreibt die getrennte Kamera-,
Mess- und Laborausgabe mit ausdrücklich lokalem Test-Owner.

## Prüfung

```sh
python -m unittest discover -s tests -p test_jolight_desktop_session.py -v
xvfb-run -a python -m unittest discover -s tests -p test_jolight_desktop_ui.py -v
```

Die Tests greifen nicht auf reale Audio- oder Lichtgeräte zu. Die
Desktop-Tests verwenden echte Tk-Fenster, tatsächliches Lichtgehirn und
Engine mit virtueller Ausgabe. Der optionale Art-Net-Pfad wird an der
Transportgrenze mit einem Aufzeichnungsbackend getestet. Eine praktische
Abnahme am realen Rig ist davon getrennt.

## Windows-Quellstart mit den ursprünglichen Batch-Einstiegen

Für Windows (Python 3.11 oder neuer mit Tk) gibt es die ursprünglichen
Installations-, Start-, Diagnose- und Test-Einstiege nun für den aktuellen
öffentlichen Quellbaum. Die Installation erzeugt eine **neue**, ausdrücklich
angegebene virtuelle Python-Umgebung außerhalb des Git-Checkouts. Sie
installiert die vorhandenen Audio-/Kameraabhängigkeiten und die ursprünglichen
Windows-Zusatzpakete in diese Umgebung, nicht in die globale Python-Installation.
Vorhandene Umgebungen werden nicht verändert oder automatisch aktualisiert.
Die Installation benötigt den Paketdownload; die Diagnose und der Start
benötigen keine externen Datenquellen. Verwende vertrauenswürdige lokale
Ordner ohne Symlinks/Junctions und eine explizit gewählte Basis-Python-EXE.

Beispiel in `cmd.exe` im Repository-Hauptordner (Pfade anpassen):

```bat
mkdir "%LOCALAPPDATA%\JoLight-Public"
mkdir "%LOCALAPPDATA%\JoLight-Public\state"
where python
JoLight\scripts\windows\install_windows.bat "%LOCALAPPDATA%\JoLight-Public\venv" "C:\Path\To\Python\python.exe"
JoLight\scripts\windows\run_doctor_windows.bat "%LOCALAPPDATA%\JoLight-Public\venv"
JoLight\scripts\windows\start_windows.bat "%LOCALAPPDATA%\JoLight-Public\venv" "%LOCALAPPDATA%\JoLight-Public\state"
```

Wähle die von `where python` passende tatsächliche Basisinstallation, nicht
lediglich einen Store-Alias. Der Start öffnet die vorhandene App ausschließlich
in der virtuellen Vorschau (NullOutput), ohne Gerätefreigabe, ohne
Audioaufnahme, ohne Art-Net-Route und ohne produktive Konfiguration. Die
private Arbeitsablage muss bereits existieren und darf nicht in der
virtuellen Umgebung oder im Quellbaum liegen. Die bewusst getrennten
Geräte- und Ausgabewege bleiben wie oben beschrieben manuell.

```bat
JoLight\scripts\windows\run_tests_windows.bat "%LOCALAPPDATA%\JoLight-Public\venv"
```

Der Test-Einstieg verwendet die vorhandenen Music-Lab-Aufbau-, DesktopSession-, Tk- und
VisionLab-Suites, keine zweite Testumgebung. Die Windows-CI prüft den
frischen Batch-Installationsweg, die lokale Diagnose und die tatsächlichen
Desktop-Tests. Der POSIX-Selbsttest bleibt separat. Eine erfolgreiche
Softwareprüfung ist keine reale Geräte-/Audioabnahme. Die frühere PyInstaller-
EXE-Variante ist hier nicht enthalten, da die öffentlichen Desktop-Untertools
weiterhin reguläre Python-Modulaufrufe benutzen; diese Quellinstallation
behauptet keine funktionsfähige eingefrorene EXE.
