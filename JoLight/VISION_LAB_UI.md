# Vision Lab – ursprüngliche Kamera- und Lernoberfläche

Start über die [Desktop-Hauptoberfläche](DESKTOP.md), Button **Vision Lab**.
Ein einziges Fenster pro Desktop-Instanz. Private Arbeitsdateien liegen im
Unterordner `vision` des ausdrücklich gewählten privaten Arbeitsordners.
Das Fenster startet keine Kamera, Aufnahme, Netzwerkverbindung,
Hue-Steuerung, mobile Freigabe oder DMX-Testausgabe selbsttätig.

Für Kamera-Vorschau und Bildanalyse werden zusätzlich die Abhängigkeiten aus
`requirements-camera-opencv.txt` benötigt. Die öffentlichen Kameraadapter
unterstützen ausdrücklich gewählte USB/UVC-, CalCam-, Sony- und
ONVIF/RTSP-Quellen. Die Geräteidentität und die lokale Reichweite sind vor Ort
zu prüfen. Beim Kamerawechsel muss die alte Quelle bestätigt gestoppt sein.
Bei einem nicht bestätigten Stop bleibt der bisherige Owner erhalten; Stop
erneut wählen, nicht eine zweite Verbindung starten. Die lokalen Kamera-
Endpunkt-/Stream-Schlüssel sind von den Anzeigetexten getrennt und enthalten
keine Klartext-Netzadressen oder Zugangsdaten. Sie beweisen keine physische
Geräteidentität. Eine pausierte Rohforschung benötigt dieselbe noch offene
Kameraverbindung; ein Neuöffnen derselben Adresse genügt nicht.

## Bedienung

- Kameraquelle bewusst wählen, bei Bedarf suchen und ausdrücklich starten.
  Für CalCam kann der Messmodus nach lokaler Auswahl fixiert werden. Normale
  Show-Beobachtung ist passiv und sendet kein Test-DMX.
- Für kurze Fixture-Tests, Autolernen, Langzeit-Einzel-/Rig-Lernen und den
  Erkennungsdatensammler die DMX-Ausgabe im Hauptfenster bewusst vorbereiten
  (Show vollständig AUS). Aktuelles Kamerabild, feste Kamera-/Patchbindung,
  ausgewählte Fixtures und konkrete lokale Testfreigabe sind erforderlich.
  Jeweils nur ein aktiver Lampentest; der Autopilot wechselt seine internen
  Phasen nacheinander. Keine Übernahme eines laufenden Tests durch andere
  Startbuttons.
  Erst frische, eindeutige Frames nach dem zur eigenen Ausgabe gehörenden
  Übertragungsbeleg werden gemessen. Die Engine beendet die Testausgabe auch
  bei blockierter Oberfläche, sobald frische Frames ausbleiben. Nach
  BLACKOUT, Kameraunterbrechung oder Lease-Ablauf kein automatisches
  Wiederanfahren. Für USB ist die tatsächliche Capture-Abfrage maßgeblich;
  ein Network-Frame-ID-Beleg ist keine unabhängige optische Zeitmessung.
  Eine Reaktionszeit bleibt unbekannt, wenn vor der Weißprobe kein
  neuer Dunkelzustand und danach keine beobachtete Dunkel-zu-Hell-Flanke
  nachweisbar sind. Der Zeitwert beginnt an der ersten bestätigten
  Software-Senderübergabe und endet beim Kamera-Frame-Empfang; er ist
  keine separat gemessene Geräte-/Lichtlatenz.
- Langzeit-Messungen und Rohforschung speichern nur private Messdaten und
  Kandidaten. Der Datensammler aktiviert kein Lichtmodell. Optional sind
  ausdrücklich ausgewählte private OFF/ON/Differenzbilder im
  Erkennungsdatensatz möglich. Keine Rohvideos, keine automatische
  Veröffentlichung oder Berichtübertragung.
- Der Fixture-Forscher verwendet das vorhandene Rohkanalplan-/Archivmodell.
  **Nur eine tatsächlich isolierte Lampe, eindeutig gepatcht, in einer
  kontrollierten Laborumgebung.** Seine Rohwerte können Strobe, Auto, Sound,
  Reset und unbekannte Gerätefunktionen auslösen. Ausschließlich
  die unterstützten Lichtprofile, keine Hazer oder Lüfter. Pausen entziehen
  die Ausgabe sofort; Fortsetzung nur mit demselben noch im Prozess gehaltenen
  Writer, identischer Kamera/Patchbindung, bestätigtem Checkpoint und neuer
  optischer Validierung/Freigabe. Alte Archive sind lesbar, nicht ausführbare
  Sitzungen. Ein Teilabschluss ist nicht vollständig. Fenster schließen
  lässt unvollständige Archive als unterbrochen sichtbar.
- Hue ist standardmäßig aus. Ausdrücklich lokale Bridge koppeln,
  konkrete Lampengruppe wählen; die ursprünglichen Zustände werden vor der
  ersten Änderung gesichert und beim Ende oder Fehler wiederhergestellt.
  Unbestätigte Wiederherstellungen bleiben lokal vorgemerkt. Ältere Hue-Bridges, die Änderungen an ausgeschalteten Lampen
  mit Fehler 201 ablehnen, erhalten einen separaten AUS-Befehl. JoLight
  schaltet eine ursprünglich ausgeschaltete Lampe nicht zur Wiederherstellung
  verborgener Farb-/Helligkeitswerte ein; abweichende Werte bleiben als
  unbestätigter früherer Zustand vorgemerkt. Keine
  automatische Wiederherstellung beim bloßen Inventarabruf. Ein
  Zeitüberschreitungs-/Verbindungsfehler kann den Lernlauf sicher beenden;
  keine erzwungene Wiederaufnahme. Der optionale Monitor bindet nur an
  Loopback und teilt Status, keine Kamerabilder. Keine automatische LAN-Freigabe.

## Prüfung und Grenzen

Die öffentliche CI prüft die tatsächlichen Tk-Fenster unter einem virtuellen
Display sowie die öffentlichen Kamera-, Engine-, Sitzungs- und Archivgrenzen
mit synthetischen Eingaben. Die Live-Hardware, optische Aussagekraft,
Lampenreaktionen, tatsächliche Netzwerk-/Gerätefreigabe und sichere
Aufstellung müssen getrennt vor Ort geprüft werden. Software-Blackout ist
kein Ersatz für einen unabhängigen lokalen Not-Aus und die physische
Kontrolle des Bewegungsbereichs.
