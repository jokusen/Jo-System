# JoLamp Control V0.5 – E7 (gerouteter Elektronikentwurf)

**Entwicklungsstand, nicht zur Fertigung, Bestückung, Verdrahtung oder zum
Einschalten freigegeben. Keine Gerber-Freigabe.**

E7 vom 25.11.2026 ist der spätere, geroutete Stand des
[fehlerhaften historischen E0-Entwurfs](../v0.5-e0-archive/README.md).
Die sieben bearbeitbaren nativen Originaldateien (inklusive Projektregeln und
eigener lokaler Bibliothek) sind byteidentisch erhalten. Es ist nicht
die bereits praktisch verwendete JoLamp-Prototypsteuerung. Die tatsächliche
Schaltplanrevision bleibt E2; E7 bezeichnet den späteren Routingstand.

## In KiCad untersuchen

Die Projektdatei `hardware/JoLamp_Control_V0_5.kicad_pro` in KiCad
9.0.8 oder einer kompatiblen neueren Version öffnen, am besten in einer
Arbeitskopie. Standard-Symbol- und Footprint-Bibliotheken installieren und
die globalen Standardbibliothekstabellen einrichten. Die eigenen
Bibliotheken sind relativ zum Projekt verknüpft.

Auf einer Arbeitskopie im Verzeichnis `hardware` lassen sich die
elektrischen und geometrischen Regelprüfungen mit
`kicad-cli sch erc --exit-code-violations JoLamp_Control_V0_5.kicad_sch` und
`kicad-cli pcb drc --exit-code-violations JoLamp_Control_V0_5.kicad_pcb`
erneut ausführen. Die Ergebnisdateien sind keine Fertigungsunterlagen.

Im Paketverzeichnis führt `python3 audit_e7.py` einen frischen XML-Netzlistenexport
in einer temporären Kopie aus und vergleicht die Zuordnung aller Bauteile,
Footprints, Werte, belegten und als nicht verbunden markierten Pins mit
dem Layout. Es wird keine Layoutdatei gespeichert oder verändert.
`NETLIST_REFERENCE.json` enthält die aus dem frischen Export abgeleitete
reine Bauteil-/Pin-Zuordnung für die Offline-Regression (keine Hostpfade).
Der Audit ist die portable Weiterentwicklung des ursprünglichen
`audit_e7.py`; dessen Quellhash steht im Manifest.

## Erneute technische Prüfung

KiCad 10.0.8 mit installierten Standardbibliotheken:
ERC 0 Fehler/0 Warnungen, DRC 0 Verstöße/0 nicht verbundene Pads/0
Footprint-Fehler, jeweils mit den originalen Projektregeln. Der Export
und die Platine stimmen für 13 elektrische Bauteile, alle 37 zugeordneten
Pins und 16 ausdrücklich nicht verbundenen Pins überein. Das Layout
enthält vier mechanische Befestigungslöcher und 282 Routingsegmente.
Die frühere E0-Netzlistenabweichung ist nicht mehr vorhanden. Das sagt
nichts über die physische Eignung oder elektrische Schutzwirkung aus.

Die ursprünglichen ERC/DRC-Regeln enthalten deaktivierte Prüfungen
(z. B. Footprint-Filter, fehlende Courtyards). Das Ergebnis ist deshalb
kein Nachweis sämtlicher Anforderungen. Ohne installierte
Standardbibliothekstabellen treten zusätzliche Bibliothekswarnungen auf.

## Vor Hardwareverwendung weiterhin offen

- Reale Anschlussbelegung, Orientierung und Antennenbereich des
  ESP32-C3-Moduls verifizieren; der Footprint ist ausdrücklich vorläufig.
- Stromversorgung, Akku-/Ladeschutz, Rückspeisung und Temperatur
  unabhängig prüfen. Die externe Ladeelektronik ist nicht Bestandteil
  des Platinenentwurfs.
- PTC-Werte und Lastschalter sind nicht freigegeben; Steckleisten sind
  Platzhalter, nicht als validierte Lastschalter anzusehen.
- Leiterbahn-/Kupferbelastbarkeit, Mechanik im Glasdeckel, Schutz und
  physischer Prüfplan bleiben offen. Keine Hardware wurde bei dieser
  Veröffentlichung getestet oder verändert.

## Lizenz und Herkunft

Eigene E7-Konstruktionsquellen: Copyright (c) 2026 jokusen,
[CERN-OHL-S-2.0](../../../LICENSES/CERN-OHL-S-2.0.txt).
Der Audit und die neu erstellten Tests: [EUPL-1.2](../../../LICENSES/EUPL-1.2.txt);
eigenständige Dokumentation: [CC-BY-SA-4.0](../../../LICENSES/CC-BY-SA-4.0.txt).
Bereits gewährte Rechte früherer Fassungen bleiben bestehen. Die
eingebetteten KiCad-Standardbibliotheksbestandteile werden im Rahmen
der [KiCad-Bibliothekslizenz mit Design-Ausnahme](https://www.kicad.org/libraries/license/)
genutzt; keine separate Standardbibliothek, STEP-Herstellermodelle oder
Herstellerunterlagen werden mitgeliefert.
