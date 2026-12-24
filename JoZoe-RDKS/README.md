# JoZoe-RDKS

JoRDKS untersucht die lokale Erfassung und Auswertung von Reifendruck-Telegrammen. Der erste veröffentlichte Softwarebaustein ist die Offline-Auswertung des experimentellen RX11-Fahrtaufzeichnungsformats. Sie ergänzt die bereits öffentlichen [JoDiag-Archivwerkzeuge](https://github.com/jokusen/JoDiag), die mit dekodierten JSON-Daten arbeiten.

## RX11-Binärarchiv prüfen und exportieren

Python 3.10+ ohne Zusatzpakete. Aus dem Hauptverzeichnis:

```sh
python3 JoZoe-RDKS/decode_flightlog.py "ordner-mit-archivkopien"
python3 JoZoe-RDKS/decode_flightlog.py "ordner-mit-archivkopien" --output "neuer-export.jsonl"
```

Der vorhandene Decoder liest bis zu vier kopierte Segmente `jrx11_0.bin` bis `jrx11_3.bin` (je höchstens 64 KiB) und prüft Segmentkopf, Datensatzgrenzen, Formatversion und Nutzdaten-CRC32. Er ordnet Datensätze nach Segmentgeneration, bewahrt die Rohpayload als Hexadezimaldaten und interpretiert JSON-Nutzdaten sowie PR01-Puls-/Pausenlängen. Einträge mit unbekanntem Typ oder nicht als JSON lesbare Nutzdaten können als Rohdaten erhalten bleiben. Abgeschnittene oder beschädigte Datensätze werden abgelehnt. Die Prüfsummen sind keine Authentifizierung; insbesondere ist nicht jedes Headerfeld durch die Nutzdaten-CRC geschützt.

Der Export legt ausschließlich eine **neue** Datei an; vorhandene Dateien werden nicht überschrieben. Eingabe und Export bleiben lokal. Bei einem Fehler kann ein angefangener Export unvollständig sein; nur nach erfolgreichem Lauf verwenden. Ein leeres Archiv enthält null Datensätze und ist kein Empfangsnachweis.

Der Binärdecoder verbindet sich nicht mit dem Fahrzeug oder WLAN und führt kein Firmware-Update durch. Der RX11-Entwicklungsstand ist keine freigegebene Geräteinstallation; bestehende Empfänger können ein anderes Format verwenden. Die Offline-Auswertung belegt weder die Gültigkeit des Funktelegramms noch die Zuordnung zu einem Rad oder Hersteller. Sie ersetzt kein Fahrzeug-Sicherheitssystem.

Ein synthetischer Test ohne Fahrzeug, Netzwerk oder persönliche Daten:

```sh
python3 -m unittest discover -s tests -p test_jozoe_flightlog.py -v
```

Darin werden künstliche Segmente erzeugt, beschädigte Daten abgewiesen, Rohpulse verlustfrei verglichen und der Schutz vor Überschreiben der Originale geprüft. Ein künstlicher RX11-JSONL-Export wurde zusätzlich mit dem öffentlich verfügbaren JoDiag-Archivmodul eingelesen: ein Datensatz, keine Radzuordnung. Echte Reifendruckprotokolle, Sensor-IDs und Fahrzeugdaten bleiben privat. Die Python-Dateien stehen unter [MIT](../LICENSES/MIT.txt).
