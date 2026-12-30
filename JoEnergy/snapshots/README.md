<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoEnergy-Display und JoStage-Monitor

Zwei ursprüngliche Bedienoberflächen aus JoEnergy stehen als **historische
lokale Dateiansichten** bereit. Öffne `display/index.html` bzw.
`monitor/index.html` direkt im Browser; wähle dann eine JSON-Kopie aus und
klicke auf Öffnen. Keine Installation oder Server erforderlich. Die Beispiele
in `examples/` enthalten ausschließlich erfundene Werte.

- Display: Netzbezug/Einspeisung, PV-AC, Ladeleistung, Tageswerte,
  Zeitreihe, elektrische Wärmepumpenleistung und Quellenzustände wie in
  der ursprünglichen Tabletansicht. Die Eigenverbrauchsrechnung bleibt
  mangels unabhängiger Topologieprüfung aus. Ein Tarif und eine
  PV-Bezugsleistung für den Ring sind optional; ohne Tarif kein
  Kostenschätzwert, ohne Bezugsleistung kein relativer Ring.
- Monitor: CPU/RAM, Temperaturen, GPU-Leistung, SMART, Speicherdaten,
  Dienstzustände und Warnungsprotokoll. Die Warnungsfrist von 24 Stunden
  und Zeitfilter beziehen sich auf den Kopierstand statt auf die heutige
  Uhrzeit. Unbekannte Zustandsbereiche werden nicht als gesund bezeichnet.
  Die historische Diagrammachse ist 0–100; Werte außerhalb davon sind
  nicht dargestellt, die Zahlenfelder zeigen gelieferte Werte weiterhin.

## Kopie aufbauen

Vorhandene vertrauenswürdige, abgeschlossene JoEnergy-Berichte als JSON
lokal zusammenstellen; kein Abrufskript oder Zugangsschlüssel erforderlich.
Das Beispiel `energy-copy.json` zeigt den Umschlag
`joenergy.display-copy/v1` mit `as_of` (ISO-Zeit mit Zeitzone) und den
vier ursprünglichen Berichtsobjekten `status`, `solar`, `history`,
`heating`. Optional `pv_rated_w` und in `status`
`tariff_eur_per_kwh` angeben. Die Verläufe müssen streng chronologisch
sein. Die Display-Zeitbeschriftung verwendet Europe/Berlin; der
Kopierstand wird zusätzlich als ISO-UTC angegeben.

Das Monitor-Beispiel `monitor-copy.json` nutzt
`jostage.monitor-copy/v1`, ebenfalls mit `as_of`, und das ursprüngliche
Berichtsobjekt `health` (Unix-Sekunden in Messzeilen;
`available` muss ausdrücklich wahr sein). Ein unbekannter Wert bleibt
unbekannt; leere/nicht vorhandene Zustandsbereiche erlauben keine
Gesundheitsaussage. Die Zeitbeschriftung verwendet die lokale Zeitzone
des Browsers. Beide Seiten zeigen den Kopierstand ausdrücklich, niemals
einen Live-Status. Herkunft, Messdatenqualität und Zeitbezug müssen bei
der Erstellung der Kopie geprüft werden; die Anzeige vertraut den
übergebenen Angaben und bestätigt sie nicht unabhängig.

Maximal 2 MiB je Eingabedatei, maximal 5.000 Zeilen je Verlauf oder
Listenbereich. Bei nicht lesbarer/inkonsistenter neuer Kopie wird die alte
Anzeige verborgen. Die Dateien werden nur im Speicher des Browsers
gelesen; keine Verbindung, Speicherung, Schreib- oder Geräteaktion.
Es gibt absichtlich keinen produktiven Authentifizierungsweg,
Service Worker, Hintergrundabruf oder private Gerätekonfiguration.

Nicht mit den echten Live-Dashboards verwechseln. Reale Berichte können
private Anlagen-, Fahrzeug- und Hostdaten enthalten; nicht öffentlich
hochladen. Lizenz: JS, HTML und CSS EUPL-1.2; Anleitung und Beispiele CC-BY-SA-4.0.
[Originalquellen](ORIGINAL_SOURCES.json). Beispiele sind synthetisch.
