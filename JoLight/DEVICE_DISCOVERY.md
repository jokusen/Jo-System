# JoLight – lokale Geräteerkennung und Art-Net-Anbindung

Der ursprüngliche JoLight-Code für die Netzwerkgeräteerkennung
und den Art-Net-Sender ist jetzt mit den bereits öffentlichen,
getrennten Kamera- und Paket-Implementierungen verbunden.

- **Sony:** SSDP-Kandidatensuche auf lokalen, ausgewählten
  IPv4-Adaptern und Auswertung der Gerätebeschreibung. Die
  Beschreibung und der API-Endpunkt müssen zum lokalen
  Antwortsender gehören. Die bisherigen festen Fallback-Ziele
  sind entfernt. Ein bekannter Sony-API-Endpunkt lässt sich
  ausdrücklich mit dem vorhandenen `SonyClient` prüfen.
- **CalCam:** herstellereigenes Discovery-Datagramm pro lokalem
  Adapter; der Geräte-IP-Eintrag muss mit dem Sender übereinstimmen.
  Kamera-HTTP und MJPEG bleiben in den bestehenden
  `calcam_http`-/`calcam_stream`-Modulen.
- **ONVIF:** WS-Discovery pro Adapter mit der bereits vorhandenen
  begrenzten XML-Auswertung. Antworten müssen zur Anfrage und
  Adresse des Senders passen. Der Probe-Header verwendet den
  WS-Discovery-Adressierungsnamespace aus der [ONVIF Core Specification](https://www.onvif.org/specs/core/ONVIF-Core-Specification.pdf#page=21).
  ONVIF-Metadaten und RTSP-Aufnahme
  bleiben in den vorhandenen `onvif_client`-, `onvif_metadata`-
  und `rtsp_capture`-Modulen.
- **Art-Net:** ursprünglicher UDP-Sender auf Grundlage des
  vorhandenen ArtDMX-Paketcodecs; begrenzte Datagramme,
  fortlaufende Sequenz und expliziter Zielendpunkt. Der Sender
  akzeptiert numerische private IPv4-Adressen oder Loopback,
  Broadcasting nur nach ausdrücklicher Aktivierung.
- **DMX-USB:** passive FTDI-USB-Deskriptorprüfung mit exakt
  angegebener Seriennummer. Kein Öffnen der seriellen Schnittstelle.

Discovery-Kandidaten sind keine authentifizierten Gerätebelege.
Die Auswahl eines Kandidaten ist noch keine Freigabe zur
Kameraaufnahme oder Lichtausgabe. Die Erkennung erfolgt nur
bei einem expliziten Funktionsaufruf. Die Bibliotheken starten
keine automatische Discovery, öffnen keinen Videostream und
verändern keinen Produktionsdienst. Das bestehende automatische
Labor-Testsystem akzeptiert weiterhin ausschließlich `NullOutput`.

Die folgenden Tests nutzen ausschließlich künstliche Datensätze
und Mock-Sockets:

```bash
python3 -B -m unittest discover -s tests -p test_current_device_io.py -v
```

Beispiele für ausdrücklich aufgerufene lokale Suchen sind
`sony_camera.discover_sony_camera_details(interface_ip=...)`,
`calcam.discover_calcams(interface_ips=[...])` und
`network_camera.discover_onvif_devices(interface_ips=[...])`.
Die IPv4-Adressen der eigenen Adapter sind anzugeben; ohne
verfügbare lokale Adapter erfolgt kein Wildcard-Netzwerkversuch.
Die Suche prüft lediglich Kandidaten. ONVIF-Geräte, die keine
korrelierbare Antwort liefern, können über ihren bekannten
Endpunkt mit dem bestehenden Client geprüft werden.

`ArtNetSender` implementiert den vorhandenen OutputBackend-Vertrag,
sendet aber erst bei einem ausdrücklichen `send()`-Aufruf.
Vor realer Verwendung sind die konkrete Fixture-Patch-Konfiguration,
Ausgabeeigentum, mechanische Umgebung und ein nachgewiesener
Blackout-Pfad separat zu prüfen. Ein erfolgreicher UDP-Sendeaufruf
beweist keine Reaktion eines physischen Scheinwerfers.
Der DMX-USB-Nachweis bestätigt lediglich einen eindeutigen
passenden USB-Deskriptor, nicht die tatsächliche DMX-Brücke.
