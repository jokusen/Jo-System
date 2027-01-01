<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoHome · JoData-Übersicht aus privaten Berichten

Die ursprüngliche JoHome-Statusansicht (Warteschlange, SSD-Reserve,
Dublettencharge, Foto-/Musikprüfung, Cloud-Nachweise, Katalog, Sicherungspuffer
und vorbereiteter V7-Stand) steht als eigenständige lokale, rein lesende
Auswertung bereit. Sie verwendet vorhandene JoData-Berichte, keine zweite
Auftragswarteschlange und keine neue Datenbank. Die Anzeige ist nicht der
JoData-Owner und erteilt keine Lösch-, Formatierungs- oder Aktivierungsfreigabe.

Unter Linux/POSIX wird ausschließlich ein explizit ausgewähltes privates
Berichtsverzeichnis gelesen. Die festen Originaldateinamen sind
`dauerbetrieb.json`, `zentrale_live.json`, `jodata-planning.local.json` und,
falls eine Medienprüfung erst geplant ist, `media-review-input.local.json`.
Die Größen sind begrenzt; Symlinks, Hardlinks, ungeschützte oder während des
Lesens veränderte Dateien, doppelte JSON-Schlüssel und ungültige Zeitangaben
werden abgewiesen. Es werden nur zugelassene aggregierte Zahlen, Zustände und
Berichtszeitpunkte ausgegeben, keine Auftragsnamen, Dateipfade oder Medienlisten.
Originalberichte und HTML-Ergebnisse bleiben privat.

## Lokaler Aufruf

```sh
python -m JoHome.jodata_status --reports /PRIVATE/REPORT_DIRECTORY
python -m JoHome.jodata_status --reports /PRIVATE/REPORT_DIRECTORY --html
```

JSON bzw. eine mobilefreundliche statische HTML-Ansicht wird auf stdout
ausgegeben. Der Aufrufer kann die Ausgabe in eine eigene private Datei
umleiten. Kein Server, Login, Netzwerk, automatischer Datenabruf, Timer oder
Installation wird gestartet. Die Software läuft auch mit synthetischen
Berichtskopien und zeigt bei fehlenden Daten unbekannt statt Null an.

Die gebuchte Tagesarbeit stammt direkt aus `daily_work` des vorhandenen
JoData-Owner-Berichts: neue Inventur-Einträge (`inventoried`), bestätigte
SHA-256-Dateien (`confirmed`), klassifizierte Inhalte (`classified`) und
Transport-/Exportbereinigung (`reclaimed_bytes`). Der letzte Zähler ist kein
Nachweis der gesamten Speicherfreigabe. Der lokale Kalendertag des Owners
wird zusammen mit dem Berichtszeitpunkt angezeigt. Unbekannte oder nicht
gemeldete Zähler bleiben unbekannt; es werden keine kumulierten Auftragswerte
als Tagesleistung addiert.
Ressourcenblockaden werden nach bekannten exakten Owner-Codes aufgeteilt:
Zwischenspeicherlimit, I/O-Druck, unbekannter I/O-Zustand und sonstiger bzw.
ungeklärter Ressourcenbedarf. Widersprüchliche Gründe werden nicht doppelt
gezählt; keine privaten Freitextdiagnosen werden übernommen. `DONE` bedeutet
eine abgeschlossene Etappe, ein wiederkehrender Auftrag kann erneut fällig sein.

Ein veralteter Warteschlangenbericht macht einen darin enthaltenen SSD-Wert
nicht aktuell. Einzelne datierte Planungsberichte werden ausdrücklich als
historisch angezeigt; V7-Vorbereitung ist keine Aktivierung. Prüfungen und
Teilnachweise sind keine Löschbelege oder vollständigen Sicherungsnachweise.
Das echte private JoHome-Websystem und dessen Authentifizierung bleiben
unverändert, Live-Integration bedarf einer separaten Prüfung.

Offline-Tests: `python -m unittest discover -s tests -p test_johome_jodata_status.py`.
