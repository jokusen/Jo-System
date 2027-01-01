# JoEnergy: Messdatenqualität

`energy_quality.evaluate` prüft bereits vorliegende Messwerte auf fehlende, alte oder nicht plausible Angaben. Der öffentliche Ausschnitt erfasst keine Daten, verbindet keine Geräte und trifft keine Steuerentscheidungen.

Der [Offline-Test](../tests/test_offline_modules.py) verwendet ausschließlich erfundene Werte.

## Eigenes PV-Protokoll auswerten

Mit Python 3.10 oder neuer im Hauptordner starten. Am besten eine abgeschlossene oder lokal kopierte JSONL-Datei verwenden:

```sh
python3 -B -m JoEnergy.pv_log "/pfad/zum/pv-protokoll.jsonl"
```

Unter Windows mit installiertem Python-Launcher geht auch `py -3 -B -m JoEnergy.pv_log "D:\Messungen\pv-protokoll.jsonl"`.

Pro Zeile erwartet das Programm ein JSON-Objekt mit `observed_at_utc` (ISO-Zeitstempel mit Zeitzone) und `ac_power_w` (Watt oder `null`). Historische Zweifeld-Exporte bleiben lesbar. Bei neueren PV-Journalen
mit `read_only` gelten die vorhandenen exakten Journalregeln (900 s,
maximal 1200 W, Online-Status passend zum Wert); bei anderen deklarierten
PV-AC-Exporten gelten die bekannten Quell-, Messart- und Abtastregeln.
Widersprüchliche Online-Werte, doppelte JSON-Schlüssel, unbekannte Schemas
und gemischte deklarierte Quellen werden abgewiesen. Nicht deklarierte
Quellen sind kein Identitätsnachweis. Dieses Beispiel ist erfunden:

```jsonl
{"observed_at_utc":"2026-01-01T10:00:00Z","ac_power_w":null}
{"observed_at_utc":"2026-01-01T10:15:00Z","ac_power_w":0}
{"observed_at_utc":"2026-01-01T10:30:00Z","ac_power_w":42.5}
```

Die Ausgabe trennt gültige Werte, echte 0 W und ausdrücklich fehlende Werte. Sie zeigt die höchste gemessene Leistung und den letzten gültigen Wert mit Zeitstempel. Nicht aufgezeichnete Zeitpunkte werden nicht ergänzt; das Programm berechnet keine kWh. Fehlerhafte Zeilen und doppelte oder rückwärts laufende Zeitstempel brechen mit Rückgabecode 2 ohne Teilausgabe ab.

Die Datei bleibt unverändert. Es gibt keinen Netzwerk- oder Gerätezugriff. Reale Protokolle nicht in öffentliche Issues hochladen. Python-Code: [MIT](../LICENSES/MIT.txt).

## Datenfrische und Störungsverlauf prüfen

Aus dem bestehenden JoHealth-/JoHome-Statusleser übernommen. Unter Linux mit Python 3.10+ auf **vertrauenswürdigen, abgeschlossenen lokalen Kopien** ausführen:

```sh
python3 -B -m JoEnergy.health_status eigene-statuskopie.json --heating-unit 7 --meter-unit 8 --database eigene-health-kopie.sqlite3
```

Die Nummern 7 und 8 sind erfundene Beispiele; die tatsächlichen Schlüssel des eigenen Monitors müssen angegeben werden. Die Datenbank ist optional und muss eine konsistente, eigenständige SQLite-Sicherung ohne WAL-, SHM- oder Journal-Dateien sein. Keine aktive Datenbank mit immutable-Modus öffnen. Der Leser erwartet das bestehende Statusformat: Unix-Zeitstempel `ts`, darunter `joenergy` mit numerischen Geräteschlüsseln und den Feldern `fresh`, `alarm_active`, `phase`. Ein Beispiel (Zeitstempel muss für einen aktuellen Test höchstens 180 Sekunden alt sein):

```json
{"ts": 1767225600, "joenergy": {"7": {"fresh": true, "alarm_active": false, "phase": "healthy"}, "8": {"fresh": false, "alarm_active": true, "phase": "alarm"}}}
```

Alte oder fehlende Monitorzustände werden als unbekannt ausgegeben, nicht als gesund. Bei neueren Health-Writer-Kopien müssen die zusätzlich vorhandenen Werte `reason`, `age_seconds` und `observed_at` mit der gemeldeten Frische vereinbar sein (35 s zum Monitor-Prüfzeitpunkt, nicht zum späteren Abruf). Das bisherige dreifeldrige Format bleibt lesbar; aktive Alarme bleiben sichtbar. Aktive Alarme, noch laufende Prüfungen und gemeldete gesunde Zustände bleiben getrennt. Falls vorhanden, werden höchstens acht passende Verlust-/Wiederherstellungsereignisse aus der Tabelle `alerts` gelesen; private Detailtexte werden nicht ausgegeben. Ein nicht verfügbarer Verlauf wird gesondert kenntlich gemacht. Rückgabecode 0 bedeutet einen frischen, lesbaren Monitorzustand, **nicht**, dass alle Geräte gesund sind; Code 2 bedeutet nicht verfügbar oder ungültige Aufrufparameter. Die Ausgabe basiert auf den Angaben des Monitors, nicht auf einer unabhängigen Live-Geräteprüfung. Kein Netzwerk, keine Steuerbefehle und keine Änderung der Kopien. Tatsächliche Statusdaten und Ergebnisse bleiben privat.

## Netzbezug, Einspeisung und 5-Minuten-Lastprofil auswerten

Die vorhandenen reinen JoEnergy-Auswertungskerne für saldierte Netzleistung
stehen jetzt als lokale Offline-Auswertung zur Verfügung. Benötigt werden
bereits phasenweise korrekt vorverarbeitete **Netz-Gesamtleistungswerte in Watt**:
positiv = Bezug, negativ = Einspeisung, null = fehlend. Keine elektrische
Kalibrierung, Vorzeichenkorrektur oder Geräteabfrage durch den Leser. Die
PV-Erzeugungsprotokolle oben sind dafür nicht direkt geeignet.

```sh
python3 -B -m JoEnergy.grid_summary eigene-netzleistung.json
```

Erfundenes Beispiel für einen 60-Sekunden-Abschnitt mit Wechsel zwischen
Bezug und Einspeisung:

```json
{
  "start": "2020-01-01T00:00:00Z",
  "end": "2020-01-01T00:01:00Z",
  "samples": [
    {"ts": "2020-01-01T00:00:00Z", "power_w": 3600},
    {"ts": "2020-01-01T00:01:00Z", "power_w": -3600}
  ],
  "cutovers": []
}
```

Die Ausgabe enthält 0,015 kWh geschätzten Netzbezug und 0,015 kWh
geschätzte Einspeisung. Der saldierte Wert ist 0 kWh, aber die beiden
Richtungen bleiben getrennt. Die Berechnung verwendet lineare
Interpolation ausschließlich zwischen gültigen benachbarten Messwerten
im ausgewählten Zeitraum. Bei einem Vorzeichenwechsel wird am
Nulldurchgang geteilt. Ungültige oder fehlende Werte, zu große Abstände
und die expliziten Zeitpunkte von Kalibrierungswechseln (`cutovers`)
unterbrechen die Integration. Kein Überbrücken von Lücken oder
Extrapolieren über die vorhandenen Messwerte hinaus. Ohne gültiges
Intervall bleiben die kWh-Felder null. `complete` bedeutet mindestens
95 % rechnerisch abgedeckte Zeit, nicht vollständig beobachtete Daten.

Die zweite Ausgabe enthält die vorhandene 5-Minuten-Auswertung:
Minimum, Maximum, Median und auffällige Bezugsspitzen (erst ab sechs
gültigen Zeitabschnitten). Nur vollständige, an UTC ausgerichtete
Zeitabschnitte im gewählten Fenster zählen; mindestens 240 von
300 Sekunden müssen aus gültigen Intervallen bestehen und es darf keine
in diesen Abschnitt fallende explizite Lücke oder einen angegebenen
Kalibrierungswechsel geben, auch wenn keine zwei Messpunkte diesen
Wechsel einschließen. Werte unter null
bleiben Einspeisung, nicht Grundlast. Der Abdeckungswert zählt die
beobachteten Sekunden in nicht durch Störungen markierten
5-Minuten-Abschnitten; auch ein noch nicht hinreichend abgedeckter
Abschnitt kann zu diesem Zeitwert beitragen. Gerätelaufzeiten können
daraus nicht abgeleitet werden.

Zeitangaben mit expliziter Zeitzone, streng chronologisch nach UTC
(auch über Sommer-/Winterzeit hinweg). Doppelte und rückwärts laufende
Zeitstempel führen zur Ablehnung statt zu überlappender Integration.
Optional `max_gap_seconds` (1 bis 300 Sekunden, Standard 60);
größere gewählte Abstände sind keine bestätigte Messdichte.
Maximal 31 Tage pro Auswertung, 500.000 Messpunkte, 4.096
Kalibrierungswechsel, 32 MiB JSON-Eingabe. Nichtnumerische,
nichtendliche oder betragsmäßig über 1 GW liegende Leistungswerte sind
ungültige Messwerte. Literal NaN/Infinity sowie doppelte JSON-Schlüssel
sind kein zulässiges Eingabeformat. Exit 0 bedeutet gültiger Bericht,
nicht vollständige Messdaten; Exit 2 bedeutet ungültige Eingabe.
Nur geschätzte kWh, **keine abrechnungsgeeigneten Zählerstände oder
Verbrauchs-/Einsparnachweise**. Keine Steuerung, kein Netzwerkzugriff;
Eingabe bleibt unverändert. Ausgabe auf Standardausgabe privat halten,
niemals in die Eingabedatei umleiten, keine echten Messdaten veröffentlichen.

## Vollständige passive Heizungsregister-Auswertung aus einem Mitschnitt

Der ursprüngliche JoEnergy-Heizungsparser aus `heating.py` ist wieder mit
der bereits öffentlichen receive-only MBAP-Rahmenlesung und der bestehenden
LG-/Eastron-Registerdekodierung verbunden. Dafür eine **stabile Kopie** der
Tagesdateien `rx_YYYY-MM-DD.jsonl` aus dem vorhandenen passiven Mitschnitt
verwenden, keine aktuell beschriebene Betriebsdatei. Bewusst einen
historischen Referenzzeitpunkt und die Geräteadressen der eigenen Anlage
angeben (hier rein erfundene Werte):

```sh
python3 -B -m JoEnergy.heating_capture --source private-mitschnittkopie \
  --as-of 2020-01-01T10:00:20Z --heating-unit 7 --meter-unit 8 \
  --output neuer-privater-heizungsbericht.json
```

Der vollständige lokale JSON-Bericht enthält die aus den beobachteten
MBAP-Leseanfragen tatsächlich zugeordneten Registerwörter bzw. Bits,
die vorhandene Decoder-/Altersprüfung, Zähler-/Leistungskandidaten und
die ausdrücklich nur näherungsweise COP-Auswertung. Er kann mit dem
bereits dokumentierten Registerleser weiterverwendet werden. Es werden
nur eindeutig zuordenbare Antworten innerhalb des ursprünglichen
2-Sekunden-Zeitfensters desselben beobachteten Streams übernommen,
jede Antwort erhält eine eigene Sample-Kennung. Anfragen mit
überlappender Transaktionskennung oder doppeldeutiger Frameform,
Antwortlängenfehler, Exceptions, Zeitüberschreitungen und unvollständige
Anfragen am Referenzzeitpunkt werden sichtbar. Nach Lücken/Streamwechseln
und beobachteten Schreibrahmen werden betroffene bisherige Werte als
nicht mehr bestätigt markiert, bis sie erneut gelesen beobachtet wurden.
Es wird **kein** Schreibrahmen ausgeführt. Eine neue Antwort kann keine
Messwerte aus einem anderen Stream oder nach dem gewählten Referenzzeitpunkt
als aktuelle Register ausgeben; die Empfangszeit allein ist kein
physischer Messzeitnachweis.

`capture_status` trennt leere Mitschnitte, fehlende zuordenbare Antworten
und vorläufig zuordenbare Lesepaare. `capture_quality` enthält die
konkreten Zähler, `queries` die beobachteten Leseanforderungen und
`capture_state` je Register die Korrelation bzw. den Fehlergrund
vor der Alters-/Plausibilitätsprüfung. Ein früherer Rohwert kann für
Diagnostik enthalten sein, bleibt bei fehlender Frische unverifiziert.
Die Auswertung kann wegen der ungekennzeichneten Flussrichtung
konservativ manche Antworten verwerfen. Ein errechneter COP ist kein
Nachweis von Betriebsart, Kalibrierung, Zählerzuordnung oder Einsparung.

Die bereits veröffentlichte MBAP-Rahmenlesung behält ihre Standardregeln
für die Timing-Auswertung. Der Heizungsleser nutzt zusätzlich die
striktere Fragmentfrist und explizite Unterbrechungsmarkierungen. Der
historische Stichtag gilt bereits für einzelne empfangene Byte-Blöcke: ein
zu diesem Zeitpunkt unvollständiger Rahmen bleibt unvollständig, auch
wenn spätere Bytes in der Kopie enthalten sind. Spätere Zeilen können
keinen älteren Registerwert erneuern.
Der Originalstand ist `heating.py`, SHA256
`c9c5474099c9502b9675b17c8d182f577c5d915d6c9f55a390c7b3d67931e724`.
Die ursprüngliche feste lokale Geräte-/Pfadkonfiguration wurde nicht
übernommen. Kein Socket, kein weiterer Modbus-Master, keine Steuerung,
keine Verbindung zur produktiven Anlage und keine privaten Messdaten
im Repository. Die Tests erzeugen vollständige synthetische MBAP-Mitschnitte,
darunter den reproduzierbaren COP-Näherungsfall 2,32.
Der neue JSON-Ausgabepfad wird exklusiv erstellt. Software und Tests
EUPL-1.2, Dokumentation CC-BY-SA-4.0.

## Heizungsregister und COP-Näherung aus einer Kopie auswerten

Die vorhandene LG-/Eastron-Registerdekodierung und die wasserbasierte
COP-Näherung aus der passiven JoEnergy-Auswertung sind lokal nutzbar:

```sh
python3 -B -m JoEnergy.heating_snapshot eigene-registerkopie.json --heating-unit 7 --meter-unit 8
```

Die Gerätenummern sind hier frei erfunden. Unterstützt wird die
JoEnergy-Registerübersicht für LG HM093MR und Eastron SDM72D-M.
Der Leser erwartet **eine abgeschlossene, vertrauenswürdige Kopie** eines
bereits korrelierten Registerberichts mit `as_of` und `registers`. Benötigte
Felder je Eintrag: `unit`, `fc`, `address0` (0-basiert),
`raw` (Registerwort bzw. Bit), `sample_id` (Antwortkennung),
`observed_at` (Zeit mit Zeitzone) und `quality`. Beispiel für ein
erfundenes einzelnes Vorlaufregister:

```json
{"as_of":"2020-01-01T10:00:20Z","registers":[{"unit":7,"fc":4,"address0":3,"raw":350,"sample_id":1,"observed_at":"2020-01-01T10:00:15Z","quality":"current"}]}
```

Das Vorlaufregister ergibt 35 °C, die COP-Felder bleiben null. Die
Original-Registertabelle kennzeichnet unbestätigte Erweiterungen;
bekannte auszuschließende LG-Eingangsregister werden nicht ausgewertet.
32-Bit-Werte erfordern dieselbe Antwortkennung **und** denselben
Beobachtungszeitpunkt. Für die Eastron-Leistung wird der vorhandene
IEEE754-Decoder verwendet. Nur gemeldete aktuelle Werte innerhalb der
vorgesehenen Altersgrenzen sind für die Näherung verwendbar. Für Vorlauf,
Rücklauf, Heizkreis-Sollwert und Außentemperatur gelten dieselben
feldspezifischen Plausibilitätsgrenzen wie bei JoHealth und den
Temperaturverläufen. Unplausible Rohwerte bleiben diagnostisch sichtbar,
werden aber nicht als frisch oder in der COP-Näherung verwendet.
Die Grenzen sind Anzeige-Plausibilitätsgrenzen, keine Herstellerfreigabe.

Ein COP wird nur geschätzt, wenn die vorliegenden Register einen
laufenden Verdichter im Heizbetrieb ohne Abtauung/WW-Bereitung melden,
Durchfluss, Vor-/Rücklauf (für die Wasser-Näherung jeweils strikt
zwischen 0 und 100 °C) und elektrische Leistung plausibel sind und
alle verwendeten Zeitstempel höchstens zehn Sekunden auseinanderliegen.
Bei 10 l/min, 5 K Spreizung und 1500 W elektrischer Leistung ergibt das
rechnerisch etwa 3,48 kW Wärmeleistung und COP 2,32. Wasser ohne
Glykolkorrektur ist angenommen. Die Bedeutung der Statusbits, die
tatsächliche Messwertidentität sowie die Zuordnung des Stromzählers zur
Wärmepumpe müssen unabhängig geprüft werden. Der Bericht bestätigt
keine reale Betriebsart, Messgenauigkeit, Einsparung oder tatsächliche
Arbeitszahl; `confirmed` und `provenance_verified` sind weiterhin falsch.
Auch ein veralteter Wert kann als solcher in der Registerliste erscheinen.

Maximal 4 MiB JSON und 8192 Register. Ungültige, doppelte oder vom
Berichtszeitpunkt aus zukünftige Register werden abgelehnt. Exit 0 heißt
lesbarer Bericht, nicht nachgewiesene Gerätefunktion. Keine Roh-Mitschnitt-
Korrelation, keine Netzverbindung, keine Geräteabfrage, keine Steuerung.
Die Eingabedatei wird nicht verändert. Reale Daten und Ergebnisse privat
halten, Ausgabe nicht in die Eingabedatei umleiten.

## PV-AC-Tagesbericht aus vorhandenen Messdateien

Die bisherige JoEnergy-Tagesauswertung für separat gemessene
Wechselrichter-AC-Leistung ist als Offline-Leser verfügbar. Im Gegensatz
zur Netzleistungsanalyse oben wird hier ausschließlich eine vom Anwender
zugeordnete Wechselrichter-Erzeugung ausgewertet, kein Netzsaldo.

```sh
python3 -B -m JoEnergy.pv_ac eigene-pv-kopie.jsonl --as-of 2020-01-01T10:00:00Z --timezone Europe/Berlin
```

Der Bezugszeitpunkt muss eine Zeitzone enthalten. Für die lokale
Tagesgrenze ist eine IANA-Zeitzone mit verfügbarer Zeitzonendatenbank
erforderlich. Unter Windows ohne Datenbank muss diese separat vorhanden
sein. Beispielzeile (erfundene Daten):

```jsonl
{"schema":"joenergy.pv-ac/v1","observed_at_utc":"2020-01-01T10:00:00Z","online":true,"ac_power_w":42.5,"source_id":"example"}
```

Eine oder mehrere (höchstens acht) abgeschlossene Dateikopien
in chronologischer Reihenfolge aus **derselben unabhängig zugeordneten
Messquelle** angeben. Falls eine Quellkennung `source_id` vorhanden
ist, muss sie in allen Zeilen identisch sein; fehlt sie, kann das Programm
die Quellenidentität nicht bestätigen. Keine stillschweigende
Zusammenfassung verschiedener Wechselrichter. Fehlerhafte JSON-Zeilen,
ein anderes Schema oder doppelte/rückläufige Zeitstempel ergeben
keinen gültigen Bericht. Gültige Zeilen nach dem Bezugszeitpunkt werden
separat gezählt und nicht für den Bericht verwendet.
Maximal 16 MiB, 100.000 Zeilen und 128 KiB pro Zeile.

Die letzte aufgezeichnete Messung enthält Zeit, Alter, gemeldeten
Online-Zustand und Leistung (echte 0 bleibt erhalten, ungültig/offline
ergibt null). `fresh` ist nur bei einer gültigen, maximal 60 Sekunden
alten Beobachtung relativ zum Bezugszeitpunkt wahr. Eine frühere
gültige Messung ersetzt keine jüngere ausgefallene Abfrage. Das ist
keine Live-Abfrage oder Bestätigung der Gerätefunktion.

Für die geschätzte Tageserzeugung werden gültige benachbarte Werte
innerhalb des bisherigen lokalen Tages linear interpoliert.
Standardabstand höchstens 60 Sekunden; bei vorhandenen
15-Minuten-Abfragen kann man **ausdrücklich** beispielsweise
`--max-gap-seconds 1200` wählen. Das erweitert nur die PV-Auswertung
(bis 20 Minuten), nicht die Netzleistungsanalyse. Eine übersprungene
15-Minuten-Abfrage führt bei diesem Beispiel weiterhin zu einer Lücke.
Offline-/ungültige Messwerte unterbrechen die Integration. Kein
Auffüllen vor der ersten oder nach der letzten Messung, auch nicht
nachts, kein Hochrechnen auf volle Tage. Ohne gültiges Intervall bleibt
die Erzeugung null (unbekannt); ein beobachtetes Null-Leistungsintervall
liefert 0 kWh. Kleine positive Schätzungen werden nicht pauschal auf
0 gerundet. Die Abdeckung bezieht sich auf den tatsächlich verstrichenen
lokalen Tag, einschließlich Zeitumstellung; `complete` bedeutet nur
mindestens 95 % rechnerisch abgedeckte Zeit. Auch für eine hohe
Abdeckung sind die kWh Schätzungen und keine Zähler-/Abrechnungswerte.

Exit 0 bedeutet einen lesbaren Bericht, nicht vollständige PV-Daten.
Exit 2 bedeutet ungültige oder nicht verfügbare Eingabe. Eingabe und
laufende PV-Erfassung bleiben unverändert, keine Verbindung zum
Wechselrichter, keine Uhr- oder Steuerbefehle. Reale Messdaten und
Ergebnisse privat halten, Ausgabe nie in die Eingabedatei umleiten.

### Datenstillstand und Wiederkehr zuverlässig unterscheiden

`JoEnergy.freshness` macht die vorhandene Entprellung des JoEnergy-Health-
Monitors als reine Funktion für bereits beobachtete Messdaten nutzbar.
Jede Messquelle erhält ihren eigenen Zustand; eine andere Messquelle,
ein Decoder-Ausfall oder fehlende Beobachtung beweisen keinen Gerätefehler.
Das vorhandene Zeitmodell bleibt erhalten: FAST-Messung höchstens 35 s alt,
60 s Entprellzeit, höchstens 120 s Abstand zwischen Prüfungen.
Neu: Eine längere unbeobachtete Pause startet sowohl die mögliche
Verlust- als auch die Wiederkehrphase neu. Ein bereits bestätigter Alarm
bleibt erhalten; eine Wiederkehr erfordert neuere gültige Beobachtungen.
Bei rückwärts laufender Prüfuhr beginnt die Zeitprüfung neu. Ungültige,
widersprüchliche oder ausgefallene Decoder-Evidenz ergibt `unknown`
statt eines bestätigten Datenstillstands oder Entwarnung.

```sh
python3 -B -m JoEnergy.freshness eigene-beobachtung.json
```

Synthetisches Beispiel für eine erste Beobachtung:

```json
{"source_id":"example-meter","now":1000,"observation":{"fresh":false,"observed_at":900,"reason":"stale"}}
```

Die Ausgabe enthält unter `state` den zur Messquelle gehörenden Zustand,
der als `previous` in die nächste Abfrage übernommen werden kann.
Bei bestätigtem Datenstillstand bzw. Wiederkehr erscheint einmalig
`event: "data_lost"` bzw. `event: "data_restored"`.
`observation` verwendet dieselben Felder `fresh`, `observed_at`
(Unix-Sekunden oder null), `reason` wie der bisherige Health-Reader.
`missing` muss ausdrücklich als fehlende Beobachtung einer verfügbaren
Messquelle gemeldet werden; `null` für die ganze Beobachtung ist unbekannt.
Die Meldungen beziehen sich auf die bereitgestellten Messdaten,
nicht auf den physisch verifizierten Gerätebetrieb. Diese reine Funktion
prüft weder einen Decoder noch die physische Herkunft; Zeitbasis,
Quellidentität und vertrauenswürdige Zustandsspeicherung sind Sache des
Aufrufers. Keine Modbus-Abfrage, Steuerung, Installation, Änderung der
Datenbank oder Versendung von Benachrichtigungen. Keine privaten
Quellkonfigurationen erforderlich.

### Passiver Statuszeitverlauf für die Wärmepumpe

Die bisherige Auswertung des vorhandenen RX-Journals ist als
eigenständiger Offline-Bericht verfügbar. Für die bekannte LG-Statusbit-
Zuordnung werden Wasserpumpe, Verdichter, Abtauung und Warmwasser
als beobachtete Zustandswechsel und zeitlich abgedeckte Abschnitte
dargestellt. Es werden ausschließlich bereitgestellte Kopien gelesen.

```sh
python3 -B -m JoEnergy.heating_timeline eigene-rx-kopie --window 24h --as-of 1577880000 --heating-unit 7
```

Unix-Zeit und Gerätenummer im Beispiel sind fiktiv. Die tatsächliche
Gerätenummer und der Zeitraum werden vom Aufrufer angegeben.
Das Kopieverzeichnis enthält die vorhandenen Tagesdateien
`rx_YYYY-MM-DD.jsonl` (UTC); nur benötigte Tage werden geprüft.
Unterstützte Fenster: 6h, 24h, 7d. Ein Datensatz entspricht dem bisherigen
Journalformat mit `timestamp` inklusive Zeitzone, `direction`,
`hex` und optional `length` in Bytes. Nur RX-Antworten der angegebenen
Einheit mit passender Rahmenform (FC02, drei Datenbytes) werden ausgewertet.

Wichtig: Die Antwort allein enthält keine Startadresse der Anfrage.
Die Interpretation setzt voraus, dass die zugehörige Anfrage tatsächlich
ab Adresse 0 insgesamt 17 Statusbits gelesen hat.
`request_address_verified: false` und
`physical_runtime_verified: false` bleiben deshalb ausdrücklich gesetzt.
Es handelt sich nicht um elektrische Messwerte oder nachgewiesene
Laufzeiten, sondern um Schätzungen unter dieser Zuordnungsannahme.
Zustandswechsel können nur zwischen zwei Beobachtungen lokalisiert
werden (`previous_at` und `at`), nicht auf eine exakte physische Schaltzeit.

Bei Lücken über 16 Sekunden werden weder Zeit noch Zustandswechsel
angenommen. Fehlende Zeitabdeckung ergibt für die Laufzeitschätzung
`null`, niemals eine vermeintlich gemessene Null. Widersprüchliche
Zeitstempel, ungültige passende Rahmen und beschädigte JSON-Zeilen
beenden die Auswertung statt sie unbemerkt zu überspringen.
Identische Statusbeobachtungen mit demselben Zeitstempel zählen nur einmal.
Maximal 45 MB pro Tagesdatei, 128 KiB pro Zeile, 250000 passende
Rahmen, 6000 Zeitsegmente und die letzten 300 Ereignisse.
Exit 0 bedeutet einen auswertbaren Bericht, Exit 2 einen Eingabefehler.
Keine Modbus-Anfrage, Geräteänderung, neue Erfassung oder Übertragung
von Messdaten. Eigene Mitschnitte und Berichte bleiben privat.

## Strukturierte HiFlow-Messungen normalisieren

`hiflow_normalizer.ac_record_from_real_data(data, observed_at)` ist die übernommene reine Auswertungsfunktion aus der früheren HiFlow-Stufe (keine BLE-Abhängigkeit, kein Scan, keine Verbindung, kein Schreiben). Sie nimmt ein bereits dekodiertes Objekt mit genau einem AC-Sample an, rechnet Leistung in Zehntelwatt um und erzeugt das vorhandene PV-AC-Schema. Unplausible oder fehlende Werte ergeben `online: false`, `ac_power_w: null`. Explizite Null mit plausibler Netzspannung/-frequenz bleibt Null. Falls ein Protobuf-Objekt eine implizite Null ohne nachweisbare Feldpräsenz liefert, bleibt die Leistung dagegen unbekannt. Die Funktion beweist weder Authentifizierung noch physische Herkunft; kein Ersatz für den produktiven PV-Datenleser. DC-Portwerte sind separat und werden niemals zur AC-Erzeugung addiert. Tests verwenden synthetische strukturierte Daten; die frühere HiFlow-BLE-Abhängigkeit ist hier nicht installiert.

## EOS: historischer synthetischer Wärmepumpen-Wintertest

Der [Original-Wintertest](eos_wintertest/README.md) für Akkudoktor-EOS v0.4.0rc4 wurde erneut gegen den exakten Upstream-Commit ausgeführt. Er demonstriert, dass ein formal akzeptierter Plan bei einer künstlichen Wärmeunterbrechung trotzdem die modellierte Komfortgrenze unterschreiten kann. Keine realen Messdaten, keine Anlagensteuerung, kein Nachweis der Eignung für wasserbasierte Heizkörper.

## Bestehende passive Modbus-TCP-Erfassung

Die [ursprüngliche receive-only Erfassung und Offline-Zeit-/Transportauswertung](MODBUS_PASSIVE.md)
ist als eigenständig nutzbarer bereinigter Quellstand verfügbar.
Kein automatischer Start, kein zweiter Modbus-Master, keine rohe
Mitschnittdatei im Repository. Loopback-Regressionen überprüfen
die tatsächliche TCP-Empfangslogik, nicht den Anlagenbetrieb.

## Rein mathematisches Raumklima-Schattenmodell

Das [ursprüngliche Schattenmodell](CLIMATE_SHADOW.md) vergleicht
übergebene synthetische Raumtemperatur- und Zielwerte mit der früheren
hypothetischen Offsetlogik. Kein Steuerpfad, kein Sensorabruf und
keine reale Anpassung der Heizung.

## Fahrzeugkosten und Kilometerstand

Der [ursprüngliche lokale Fahrzeugkostenrechner](VEHICLE_COSTS.md) wertet vorhandene Ladezählerkopien, Volltank-Einträge und den monatlichen Kilometerstand aus. Keine Geräteverbindung oder Dateiänderung.

## Lokale Energie- und Systemansichten

[JoEnergy Display und JoStage Monitor](snapshots/README.md) zeigen die ursprünglichen Oberflächen mit ausdrücklich ausgewählten historischen JSON-Kopien. Kein Live- oder Cloud-Zugriff.

## Netzleistung aus vorhandenen Rohprotokollen nach Kalendertag auswerten

Der [Netzleistungs-Kalenderbericht](GRID_CALENDAR.md) übernimmt die
ursprüngliche zeitabhängige L2-Korrektur und Tages-, Wochen- und
Monatsauswertung einschließlich optionalem CSV aus lokalen
Hauszähler-Messkopien. Die vorherige `grid_summary`-Schnittstelle für
bereits phasenkorrigierte Rohleistungswerte bleibt unverändert.

## Aktuelle lokale Zählerbeobachtung sicher anzeigen

`JoEnergy.live_meter.read_meter_view` ist der gemeinsame lesende Adapter für
Haus-, Fahrzeuglade- und Labormessung aus den vorhandenen JoPower-Tagesjournalen.
Der Aufrufer übergibt die expliziten lokalen Quellenbeschreibungen (inklusive
Geräte- und Kanalbindung) und höchstens drei absteigende UTC-Tagespfade, keine
Geräteadressen. Die letzte vollständige Zeile wird mit Dateityp,
Versions-/Hashprüfung, Quell- und Datumsbindung gelesen. Ein vorhandener,
aber ungültiger oder noch nicht vollständig geschriebener Datensatz fällt
nicht auf einen älteren scheinbar gültigen Wert zurück. Fehlende heutige
Dateien dürfen vorhandene ältere, nicht aktuelle Beobachtungen liefern.

Nur rohe, online gemeldete und höchstens 60 Sekunden alte Werte ohne
Zukunftszeit werden als aktuelle Leistung ausgegeben. EM-Energiezähler erfordern
zusätzlich einen gültigen eigenen Erfassungszeitpunkt zwischen Statusabfrage
und Auswertungszeitpunkt; ohne diesen bleiben die Zählerwerte leer. Für den Hauszähler
ist die bereits geprüfte, ausdrücklich übergebene Kalibrierungsfunktion
notwendig; echte Null und fehlender Wert bleiben getrennt. Das Ergebnis enthält
keine Gerätekennungen, keine Bestätigung der physischen Sensorzeit oder der
kryptografischen Geräteidentität. Keine neue Messung, Cloud-Abfrage,
Geräteschaltung oder Dateiveränderung. Installation in der vorhandenen
Dashboard-Quelle und private Quellzuordnung bleiben getrennt.
