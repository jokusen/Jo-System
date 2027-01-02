<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoHome · geschützte lokale Smartphone-Oberfläche

Die ursprüngliche Oberfläche und der lesende Python-Webserver vom 22.12.2026
stehen hier als **portabler lokaler Quellstand**. Die Arbeitsbereiche
Haus/Energie, Heizungsbeobachtung, JoData und Shelly-Geräte, die Temperaturdiagramme,
Passwortanmeldung und installierbare App-Hülle sind enthalten.
Es handelt sich nicht um das Installationsabbild eines vorhandenen Hauses.

## Start auf einem eigenen POSIX-Rechner

Python 3.10+; keine zusätzlichen Python-Pakete. Im Repository-Hauptverzeichnis:

```sh
python3 -m JoHome.web.server --config "$HOME/.config/johome-local/password.json" --setup
python3 -m JoHome.web.server --config "$HOME/.config/johome-local/password.json" --listen
```

Danach lokal im Browser `http://localhost:8780` öffnen. Das Passwort wird
mit scrypt gehasht, die Konfiguration ausschließlich lokal mit Modus 0600
angelegt. Bestehende Dateien werden nicht überschrieben. Die App bindet
ausschließlich an IPv4-Loopback; sie ist **nicht** für LAN-, Internet-,
Reverse-Proxy- oder Fernzugriff freigegeben. Keine Portweiterleitung.
Für lokales HTTPS können ein geprüftes eigenes Zertifikat und privater
Schlüssel ausdrücklich über `--tls-cert` und `--tls-key` angegeben werden.
Kein automatisches Erstellen, Importieren oder Vertrauen von Zertifikaten.

### Vorhandene Datenquellen ausdrücklich anbinden

- `--joenergy-token /privater/pfad/token`: berechtigt ausschließlich
  lesende Anfragen an das bereits vorhandene lokale JoEnergy-API
  (`http://127.0.0.1:8766`). Kein Proxy, keine Redirects, kein Schreiben.
  Ohne Token findet kein JoEnergy-Netzwerkabruf statt. Mit
  `--heating-unit NUMMER` wird die für die eigene passive Heizungsquelle
  nachgewiesene Modbus-Geräteadresse angegeben. Keine Busverbindung.
- `--reports /privater/pfad/berichte`: vorhandene JoData-Berichte, gelesen
  über den bereits öffentlichen [JoData-Berichtsadapter](../JODATA_STATUS.md).
  Die Berechnung verwendet die ursprünglichen Berichte; keine zweite Queue.
- `--shelly-relay-config /privater/pfad/relay.json`: vorhandene lokale
  Shelly-BLE-Gateways ausdrücklich auswählen. Siehe Raumklima-Konfiguration
  unten. Keine Cloud-Verbindung, keine Registrierung, kein Pairing.
- `--shelly-device-config /privater/pfad/shelly-devices.json`: optionaler
  lokaler Gerätebestand (Schema unten). Der neue Arbeitsbereich ruft nur auf
  Auswahl/Aktualisieren die ausdrücklich gebundenen Geräte ab; kein Scan,
  keine Geräteschreibzugriffe und keine Cloud-Abfrage.
- `--history-copy /privater/pfad/health-kopie.sqlite3 --heating-key NUMMER`:
  vorhandene konsistente eigenständige Health-SQLite-Sicherung, ausschließlich
  lesend; keine aktive Datenbank und keine Journal-Dateien. Der Schlüssel muss
  zur eigenen dokumentierten Struktur passen.

Ohne konfigurierte oder valide Quelle zeigt JoHome keine erfundenen
Messwerte. Alte Werte werden bei einem fehlgeschlagenen Abruf nicht als
aktuell angezeigt. Echte Nullmessungen bleiben von fehlenden Werten
unterscheidbar. Unverifizierte Kalibrierung, falsche Wahrheitswerte und
veraltete Messwerte werden nicht als gültige Leistung ausgegeben.
Die Übersicht prüft zusätzlich die Statuszeit der lokalen Quelle, den
Beobachtungszeitpunkt und das gemeldete Alter gegeneinander. Echtzeitwerte
sind höchstens 60 Sekunden alt; die separat gekennzeichnete 15-Minuten-PV-
Stichprobe ist bis höchstens 930 Sekunden zulässig. Explizit fehlerhafte
Hash- oder Quellbindungsbelege führen zu keiner Leistungsanzeige. Ein
fehlender oder widersprüchlicher Zeitpunkt wird nicht als aktuell gewertet.
Der historische lokale Shelly-Raumklimaweg ist optional über den bestehenden
öffentlichen BLE-Relay-Leser verfügbar. Die installationsspezifischen Rettungs-
und Heizkurvenadapter bleiben nicht eingebunden; diese Ansichten melden
Datenquelle nicht verfügbar. Die vorhandenen eigenständigen
öffentlichen JoHome-Auswertungen bleiben unverändert.
Die Zeitnavigation der Temperaturdiagramme behält die tatsächlichen
Nachkommastellen der gespeicherten Beobachtungszeit. Ein Null-Lückenmarker
blendet keine gültige Beobachtung zum exakt gleichen Zeitpunkt aus; über
getrennte Lücken hinweg werden keine Werte erfunden. Unpassende oder
fehlerhafte Archivantworten werden verworfen statt angezeigt.

Keine privaten Berichte, Messdaten, Zertifikate, Zugangsdaten oder
Betriebskonfigurationen in dieses Repository kopieren. Die App-Hülle speichert
nur statische Ressourcen im Browser-Cache, keine API-Antworten. Die UI
enthält keine JoTasks-/Entwicklungsfreigaben, Gerätebefehle oder Löschfunktionen.

## Raumklima-Konfiguration (lokal)

Die Konfigurationsdatei muss dem eigenen Benutzer gehören und Modus 0600
haben. Die Adressen und Kennungen gehören ausschließlich in diese Datei
außerhalb des Repositorys. Struktur (Platzhalter, nicht direkt verwendbar):

    {
      "version": 1,
      "gateways": ["<lokale IPv4 eines bereits eingerichteten BLE-Relays>"],
      "sensors": [
        {"label": "Raum A", "mac": "<MAC des zugeordneten Sensors>", "outdoor": false}
      ]
    }

Der vorhandene JoHome.shelly_relay ruft ausschließlich
GET /rpc/BLE.CloudRelay.ListInfos auf (maximal fünf explizit konfigurierte
Gateways). Keine neue Geräteerkennung, kein Schreibzugriff, kein Cloud-Fallback.
Die zugeordneten Slots nutzen den bestehenden Decoder einschließlich
optionaler Paket-ID, Konflikt- und Frischeprüfung. Teilabdeckung wird getrennt
von vollständigem Ausfall angezeigt. Die ursprüngliche 30-Sekunden-
Zwischenspeicherung vermeidet parallele Wiederholungsabfragen; am Ende des
Caches oder bei geänderter Konfiguration wird ein neuer Abruf benötigt.
Das Alter jedes Empfangs wird auch bei einem Cache-Treffer erneut bewertet.
Es werden weder MACs, IPs noch unzugeordnete Sensorwerte in der Web-API
ausgegeben. Angezeigte Werte beweisen weder Sensoridentität, Kalibrierung
noch physische Abtastzeit. Die Einrichtung eines konkreten Geräts und die
praktische Abdeckung aller Räume bleiben separat zu prüfen.

## Nachweis

```sh
python3 -m unittest discover -s tests -p test_johome_web_app.py -v
python3 -m unittest discover -s tests -p test_johome_web_climate.py -v
node tests/test_johome_web_ui.js
node tests/test_johome_web_charts.js
```

Die Tests verwenden synthetische Quellen, echte Loopback-HTTP/HTTPS-Verbindungen
und einen isolierten DOM-Prüfstand. Die vollständige Smartphone-/Browser-
und vorhandene Hausinstallation-Abnahme bleibt separat erforderlich.

Software/App-Hülle, Manifest und Tests: EUPL-1.2; eigene Icons und diese
Anleitung: CC-BY-SA-4.0 (Jo-System / jokusen). Die vorhandenen unveränderten
JoHome-Datenadapter behalten ihre bisherigen Lizenzen.

Für eine bereits geschriebene lokale Raumhistorie ist zusätzlich
`--room-history-source local` möglich. Ohne dieses ausdrückliche Argument
bleibt die bisherige Cloud-Historie auswählbar. Beide nutzen dieselbe
bestehende geschützte Archivschnittstelle und zeigen die tatsächliche
Zeitbasis an. Der lokale Modus verwendet keine Cloud-Ersatzwerte; eine
physische Sensorzeit wird nicht behauptet. Kein automatischer Quellwechsel.

Im Temperaturverlauf lässt sich „Raumdaten“ zwischen Standard, lokalen
BLE-Gateway-Empfängen und Shelly-Cloud-Abfragen umschalten. Die Anmeldung
und bestehende Archivkopie bleiben unverändert. Eine ausdrückliche Auswahl
nutzt keine Ersatzquelle; ein nicht passender Antwortdatensatz leert die
Ansicht. Zeitbasis und Messlücken sind beschriftet. Der Umschalter steuert
weder die Datenerfassung noch die Geräte oder Cloud-Verbindung.

## Shelly-Geräteverwaltung (lokale Aufnahme, lesende Geräteabfragen)

Die optionale private Datei wird wie andere JoHome-Konfigurationen nur mit
Eigentümerzugriff (0600) akzeptiert. `device_id`, IP und Beschriftungen sind
lokale Betriebsdaten und gehören nicht in den öffentlichen Quellstand. Ein
Gerät, das zugleich Messquelle und BLE-Gateway ist, wird einmal gebunden.
Beispielschema (alle Gerätewerte sind fiktiv):

```json
{"version":1,"devices":[{"label":"Beispielgerät","address":"192.168.10.20","device_id":"example-device","role":"general"}]}
```

Rollen: `general`, `house_main`, `ev_charging`, `jolab_power`, `ble_gateway`, `unassigned`.
Nur `general` kann als normaler Schaltkandidat dienen; keine Rolle
ist eine Schaltfreigabe. Bis zu 16 explizite, deduplizierte lokale IPv4-Ziele.
Kein URL-/RPC-Proxy, DNS oder Weiterleitungen. Geräteinventar verwendet
fest begrenzte GET-Methoden `Shelly.GetDeviceInfo`, `Shelly.ListMethods` und `Shelly.GetStatus`; die
Geräte-ID wird vor/nach der Beobachtung verglichen. Der Socket-Timeout gilt
je blockierender Operation; eine gleichzeitig laufende Inventur wird nicht
wiederholt. Kein regelmäßiger Geräteverwaltungs-Poll. Gen2+ ist der erste
Adapter; Gen1, unkonfigurierte oder authentifizierungspflichtige Geräte
werden nicht als erreichbar vorgetäuscht. Die Antwort enthält ausgewählte
Fähigkeiten, Komponenten, Schaltzustände, Firmware und vorhandene stabile
Update-Meldung (kein Update-Check auf dem Gerät), aber keine Geräte-/IP-ID,
Rohkonfiguration, WLAN-Daten, Update-URL oder Zugangsdaten. Die Zuordnung
über lokales HTTP ist keine kryptografische Authentifizierung.

**Einstellungen anzeigen** fragt nur das ausgewählte Gerät ab. Der geschützte
Endpunkt `/api/shelly-device-settings` nimmt ausschließlich den aktuellen
Registry-Slot und das dazugehörige unveränderte Label an, keine Adresse oder
RPC-Methode. Geräte-ID und Firmware werden vor/nach der Abfrage verglichen.
Zusätzlich zu `Shelly.GetStatus` werden nur die gemeldeten, fest erlaubten
`Cloud.GetConfig`, `Switch.GetConfig` (beobachtete Komponenten, maximal acht)
und `Schedule.List` genutzt. Angezeigt werden Cloud aktiviert versus verbunden,
WLAN-Zustand/Signal und Ethernet-Adressvorhandensein (keine IP/SSID),
Wiederanlauf- und Automatik-Zustände der Schalter sowie gemeldete Zeitpläne.
Zeitpläne enthalten ID, Aktivierung, darstellbaren Zeit-Ausdruck, Anzahl und
feste Kategorien der Aufrufe (z. B. stabiles Firmware-Update); keine freien
Methodennamen, Parameter, eigenen Firmware-URLs, Passwörter oder rohen
Konfigurationsdaten. Unbekannte Ausdrucksformen bleiben unbekannt. Die Zeit
ist Gerätezeit; aus der Anzeige folgt weder ein ausgeführtes Update noch eine
Freigabe. Teilweise nicht lesbare Einstellungen werden separat markiert,
fehlende Werte nicht als aus/leer umgedeutet. Kein Hintergrundabruf oder
automatisches Schreiben.

**Firmware-Wartung** ergänzt dieselbe ausgewählte lokale Abfrage, ohne
zusätzliche Geräte-RPCs. Die gemeldete stabile Version stammt aus dem
Geräte-Cache (laut Hersteller üblicherweise alle 24 Stunden erneuert),
nicht aus einer aktuellen Serverabfrage. Keine Meldung ist kein Beweis,
dass die Firmware aktuell ist. Angezeigt werden Neustartbedarf, Laufzeit,
Konfigurations-/Zeitplanrevision, aktive Firmware-Zeitpläne und Hinweise
auf mehrstufige Updates. Fehlende, nicht unterstützte oder ungültige Werte
bleiben unbekannt. Die native Sicherungsinformation ist lediglich der
gemeldete Metadatenstand; kein Archiv wird gelesen oder erzeugt, keine
Wiederherstellung oder Firmware-Rückkehr wird behauptet. Geschützte Rollen,
unbekannte Zeitpläne und aktive Firmware-Zeitpläne werden als Hinderungsgründe
angezeigt. Aus der passiven Anzeige allein folgt keine Freigabe für ein manuelles Update.

Mit **Vorher-Stand merken** und **Erneut prüfen** kann der Bediener eine
vorhandene, anderweitig ausgelöste Wartung vor und nach der Rückkehr des Geräts
vergleichen. Der Stand ist nur im geöffneten Browser bis zur Abmeldung
vorhanden; eine pro JoHome-Prozess zufällige, undurchsichtige Bindung verhindert
den Vergleich mit einer geänderten Gerätezuordnung oder nach einem App-Neustart.
Bei einer späteren Abfrage werden Version, beobachtete Erreichbarkeit,
Revisionszähler und zurückgesetzte Laufzeit verglichen. Die Zielversion
beobachtet zu haben ist kein Nachweis eines vollständigen OTA-Abschlusses,
unveränderter Konfiguration, von Messwertkontinuität oder Firmware-Rollback.
Keine automatisch ausgelöste Abfrage, kein Update/Backup/Neustart/Schalten.
Die Grenzen gelten auch für bereits auf dem Gerät aktive Update-Zeitpläne.
Siehe [Shelly-Systemstatus](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Sys/#status).

**Jetzt Hersteller-Version prüfen** ist eine ausdrückliche Einzelaktion im
ausgewählten Geräteblatt. Sie fragt `Shelly.CheckForUpdate` einmal über die
gebundene lokale Adresse ab; das Gerät kann dazu seinen Herstellerdienst
kontaktieren. Es wird nichts installiert. Die Antwort enthält nur die
aktuelle und stabile gemeldete Version, keine URL, Build-ID, Alternativ-
oder Beta-Version. Geschützte Rollen dürfen prüfen, aber nicht aktualisieren.

Der erste aktive OTA-Adapter ist absichtlich eng: ausschließlich Gen3
Plug M (S3PL-30110EU), Rolle `general`, unauthentifizierter lokaler HTTP-
Modus, bestätigte ausgeschaltete einzelne Schaltkomponente, Wiederanlauf
aus, keine Auto-Timer, keine aktiven Zeitpläne, kein erforderlicher
Neustart, keine gemeldete mehrstufige Aktualisierung. Ohne diese
Voraussetzungen gibt es keinen Bestätigungstoken. Keine automatische
Rollenzuordnung. Auch diese technische Vorprüfung ersetzt nicht das
physische Abtrennen der Last durch den Bediener.

Erst die explizite Bestätigung nach frischer Herstellerprüfung (Token
gültig für zwei Minuten, einmalig und an Anmeldung, unveränderte
Registry, Gerätekennung und vorher gemeldete Version gebunden) löst
nach erneuter Prüfung genau einen festen POST `Shelly.Update` mit
`stage: stable` aus. Kein freier URL-/RPC-Proxy, kein Beta, keine
automatische Wiederholung, keine anderen Gerätebefehle. Die angebotene
Version kann sich trotz frischer Prüfung auf Herstellerseite ändern;
die Methode pinnt keine Version. HTTP-Identitätsprüfung ist nicht
kryptografische Authentifizierung. Bedienvoraussetzung: Last physisch
getrennt, mögliche Unterbrechung und fehlende nachgewiesene
Wiederherstellung akzeptiert. Die Geräteantwort bestätigt höchstens
die Anforderung, nie den OTA-Abschluss. Bei Timeout oder ungültiger
Antwort ist der Ausgang unklar. Vor dem Senden wird ein privater, eigentümerkontrollierter
Versuchsbeleg (0600, atomarer Austausch) neben der Registry gespeichert.
Auch nach App-Neustart blockiert ein nicht belegter Zielversionsstand
einen weiteren Versuch. Bei einer tatsächlich beobachteten Zielversion
kann eine neue, unterschiedliche stabile Version wieder geplant werden.
Beschädigte oder unklare Belege werden nicht umgangen; sie enthalten
keine Zugangsdaten, aber private Gerätekennungen und gehören nicht in GitHub.
Externe Editoren müssen während der Aktion pausieren. Die bestehende lesende Vorher-/Nachher-Prüfung dient zur
Rückkehrbeobachtung. Kein Einschalten, kein erzwungener Neustart.
Die beiden authentifizierten Same-Origin-JSON-POST-Routen nehmen
ausschließlich Slot/Label sowie bei der Bestätigung den einmaligen Token
und die physische Abtrennungserklärung an. Nicht unterstützte Modelle
und geschützte Energie-/BLE-Rollen behalten den lesenden Weg.
Hersteller: [CheckForUpdate und Update](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Shelly/#shellycheckforupdate).

**LED-Anzeige einrichten** ist die erste konkrete lokale Konfigurationsaktion
für Plug M Gen3 (S3PL-30110EU). Ausdrücklich auswählbar sind Kontrollleuchten-
Modus (Leistung, Schaltzustand, aus) und Nachtmodus mit Aktivierung,
Helligkeit 0–100 % und eindeutigem Zeitfenster in Gerätezeit (bei deaktiviertem Nachtmodus auch kein Zeitfenster). Die ältere tatsächlich beobachtete Gen3-Firmware meldet die beiden Methoden kleingeschrieben als `plugs_ui.GetConfig/SetConfig`, ganzzahlige Helligkeit als Float und bei deaktiviertem Nachtmodus ein leeres Fenster; beide dokumentierten/erprobten Schreibweisen werden strikt ausgewählt. Sie wirkt
ausschließlich auf `PLUGS_UI.leds`, nicht auf den Relaisausgang, dessen
Tasterkonfiguration, Leistungsmessung, BLE, Netzwerk, Cloud oder Zeitpläne.
Auch bei einem geschützten Plug ist nur diese abgegrenzte optische
Einstellung verfügbar. Keine automatisch ausgelöste Änderung.

Eine authentifizierte konkrete Leseauswahl bindet Slot, Label, Gerätekennung,
Firmware, gesamte gelesene PLUGS_UI-Konfiguration und Registry an die
aktuelle Anmeldung (einmalig, zwei Minuten). Übernommen wird erst nach
expliziter Auswahl der LED-Werte und erneut bestätigter Identität und
Konfiguration. Der feste `PLUGS_UI.SetConfig`-Aufruf enthält ausschließlich
`config.leds.mode` und `config.leds.night_mode`; kein freier RPC oder
allgemeines Konfigurationsobjekt. Der vorhandene Herstellervertrag ändert
nur die übergebenen Felder. Nach einer bestätigten Antwort werden die
gesamte PLUGS_UI-Konfiguration und Identität erneut verglichen (einschließlich
unveränderter Taster-/Farbparameter, die nicht an den Browser ausgegeben
werden). Abweichung oder Transportfehler sind nicht bestätigt; bei
gemeldetem Neustartbedarf erfolgt kein Neustart. Keine Wiederholung,
kein automatischer Rollback. Die zwei Same-Origin-JSON-POST-Routen
`/api/shelly-led-read` und `/api/shelly-led-set` haben feste Felder.
Andere Modelle oder nicht bestätigte Zugriffsmöglichkeiten bleiben
unverändert. Siehe [Plug M Gen3](https://shelly-api-docs.shelly.cloud/gen2/Devices/Gen3/ShellyPlugMG3/#plugs_ui)
und [Komponentenkonfiguration](https://shelly-api-docs.shelly.cloud/gen2/General/ComponentConcept/#configuration).

**Geräte finden** nutzt auf Wunsch eine begrenzte lokale DNS-SD/mDNS-Suche
mit vorhandenem `/usr/bin/avahi-browse` (`_shelly._tcp` und Shelly-spezifische
`_http._tcp`, zwei begrenzte Abrufe ohne Shell). Gibt es das Werkzeug oder
mDNS nicht, wird das ausdrücklich angezeigt. Anzeigen „angekündigt“ und
„nicht angekündigt“ sind keine Aussage zur Erreichbarkeit; ein bereits
gebundenes Gerät wird nicht wegen fehlender Ankündigung entfernt. Nur
neue Ankündigungen mit Port 80 und IPv4 im bereits konfigurierten privaten
/24 werden als Kandidaten lesend geprüft (maximal zwölf); kein Subnetzscan,
kein Probe-Aufruf an andere Hosts. Die direkte Prüfung eines bekannten
IPv4-Wertes im selben konfigurierten privaten /24 ist ebenfalls möglich,
auch wenn das Gerät kein mDNS aussendet. Endpunkte `/api/shelly-discovery`
(ohne Query) und `/api/shelly-device-probe?address=...` sind authentifiziert,
GET-only und akzeptieren keine URL, keinen Port, keine RPC-Methode oder
fremdes Subnetz. Die Prüfung verwendet nur `/shelly` und, bei Gen2+,
`Shelly.GetDeviceInfo`; widersprüchliche Identität und geänderte Adresse
eines bekannten Geräts werden getrennt angezeigt. Gen1 wird als Kandidat
gekennzeichnet, aber nicht als vollständig unterstützt. Keine automatische
Registrierung oder Änderung der Registry während der Suche, keine Cloud-/Netz-/Geräteaktion.
IP-Adresse ist nur in der geschützten lokalen Ansicht sichtbar; keine rohe
mDNS-Identität, Gerätekennung oder fremden Dienstnamen im Ergebnis.

**Aufnahme vorbereiten** steht nur für einen neuen Gen2+-Kandidaten zur
Verfügung, auch nach direkter Adressprüfung. Ein erneuter Identitätsabruf
liefert eine an die aktuelle Anmeldung, Adresse, berichtete Identität und
exakten Registry-Inhalt gebundene Auswahl (zwei Minuten gültig). Erst
„Geschützt in JoHome aufnehmen“ mit einem eindeutigen Namen bestätigt die
Aufnahme. Die beiden authentifizierten Same-Origin-JSON-POST-Routen
`/api/shelly-enrollment-preview` und `/api/shelly-enroll` akzeptieren keine
freien Methoden, Rollen oder Gerätekennungen. Vor dem Speichern wird
die Identität erneut an den gleichen festen Lese-Endpunkten geprüft;
bestehende oder geänderte Identitäten, widersprüchliche Adressen, veraltete
Auswahl und geänderte Registry werden abgelehnt. Neue Einträge werden
ausschließlich als geschützte Rolle `unassigned` angelegt, ohne
Schaltfreigabe. Die private Datei wird im vorhandenen eigentümerkontrollierten
Verzeichnis mit Modus 0600 per atomarem Austausch aktualisiert. Gleichzeitige
JoHome-Zugriffe werden serialisiert; beobachtete externe Änderungen werden
abgelehnt, aber externe Editoren müssen während der Aufnahme pausieren.
Kein Ändern der Gerätekonfiguration oder der Mess-/BLE-Zuordnung, kein
Automatismus für Cloud, Firmware oder Schaltlasten. Nicht erreichbare und
authentifizierungspflichtige Geräte müssen gesondert behandelt werden.

Abseits der ausdrücklich beschriebenen, eng begrenzten Firmware-, LED- und Schalt-Einzelaktionen bleiben **Gerätezugriffe** lesend. Die bereits bestehenden
Meter- und BLU-Beobachtungswege laufen getrennt unverändert; die Maske
verwendet für BLU den expliziten geschützten Endpunkt `/api/shelly-sensors`
mit derselben lokalen Klimaquelle ohne Cloud-Fallback. Spätere
Ausbaustufen: Geräte-Einrichtung und lokale Zugangsdaten,
modellabhängige explizite Konfiguration und Schaltung, Zeitpläne,
weitere modellabhängige Hersteller-Firmwarepflege mit Rückkehrprüfung,
Cloud-Ablösung erst nach qualifiziertem lokalem Nachweis. Die vorhandene
Heizungs- und Modbus-Steuerungsgrenze bleibt unverändert. BLU-Funktionen
und ältere Geräte brauchen gesonderte modellabhängige Adapter.

Offizielle Schnittstellen: [Shelly Gen2+ Management](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/Shelly/),
[Gen1 HTTP API](https://shelly-api-docs.shelly.cloud/gen1/),
[BLE-Komponente](https://shelly-api-docs.shelly.cloud/gen2/ComponentsAndServices/BLE/).


### Normale Steckdose lokal schalten

Für bereits ausdrücklich in der privaten Registry als `general` eingestufte
Shelly Plug M Gen3 (S3PL-30110EU) öffnet „Steckdose bedienen“ eine frische
lokale Prüfung. Nur ein Ausgang 0, bekannte Gerätekennung, keine aktiven
Zeitpläne, fremden Ausgänge, Skripte, Fehler, Auto-Timer oder Neustartbedarf.
Die ausdrückliche Bestätigung gilt einmalig und nur zwei Minuten für die
Auswahl und den beobachteten Zustand, die Gerätekonfiguration und Sitzung.
Nur `Switch.Set` mit gewünschtem booleschen Zustand; kein Toggle, keine
Timer-Parameter. Der Ausgang wird zurückgelesen. Ein unbekanntes Ergebnis
wird nie wiederholt, und die physische Last oder ein Fremdeingriff kann
nicht aus der LAN-Antwort ausgeschlossen werden. Keine automatische
Rollenänderung; geschützte oder unzugeordnete Geräte bleiben unangetastet.


### Neue normale Steckdose klassifizieren

Nach geschützter Aufnahme als `unassigned` kann ein unterstützter Plug M Gen3
ausdrücklich als gewöhnlicher Verbraucher eingestuft werden. Nur diese eine
Rollenänderung zu `general` ist zulässig; alle anderen bestehenden Rollen
bleiben unveränderbar. Identität, Komponenten, Methoden, private Registry und
konfigurierte BLE-Gateway-Zuordnung sowie die vorhandene mit
`--shelly-power-sources-config` eingebundene JoPower-Quellkonfiguration
werden vor der atomaren Änderung erneut
geprüft. Lokale Meter-Hostnamen entsprechend der exakten Geräte-ID
(`.local`/`.fritz.box`) werden anhand der konfigurierten Identität
gebunden, nicht durch DNS-Auflösung; andere Namen sperren die Zuordnung. Der Betreiber bestätigt, dass das Gerät keinem kritischen, Mess-,
Gateway- oder extern abhängigen Zweck dient; JoHome kann externe Nutzungen
nicht vollständig erkennen. Die Rollenänderung führt keinen Gerätebefehl
aus. Schaltung oder Firmware-Aktion bleibt eine eigene, frische Prüfung.


Vor jeder normalen Schaltfreigabe und jedem Firmware-Auftrag für eine
`general`-Steckdose wird die aktuelle konfigurierte BLE-/JoPower-Zuordnung
erneut geprüft, auch wenn die Rolle zuvor erfolgreich eingestuft wurde.
Neu zugeordnete oder nicht beurteilbare Abhängigkeiten blockieren den
Geräteschreibzugriff; bei bekannter Abhängigkeit bleibt die explizite
lesende Herstellerprüfung möglich. Keine automatische Rollenänderung.


### Lokaler freundlicher Shelly-Gerätename

Für die tatsächlich beobachteten Modelle SPEM-003CEBEU/63 (Gen2)
und S3PL-30110EU (Gen3) liest JoHome nur den Namen aus Sys.GetConfig.
Eine explizite einmalige Auswahl schreibt ausschließlich
`Sys.SetConfig` mit `config.device.name` (freundlicher Gerätename,
maximal 64 UTF-8-Bytes). Hostname, Registry-Label, BLE-/Zählerzuordnung,
Netzwerk, Schaltzustand und Zeitpläne bleiben unberührt. Die mDNS-Anzeige
kann sich ändern. Die vollständige Systemkonfiguration wird lokal
verglichen, nur der Name ausgegeben; eine geänderte Konfiguration,
Identität oder Neustartbedarf blockiert die Vorprüfung. Ein gemeldeter
Neustartbedarf nach der Namensänderung wird angezeigt; kein Neustart
oder Wiederholungsversuch. Keine automatische Geräteänderung.
