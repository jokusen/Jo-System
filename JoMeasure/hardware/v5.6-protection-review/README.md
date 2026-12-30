<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoMeasure V5.6 – historische Schutzprüfung (06.12.2026)

**NO_GO – keine Layout-, Bau-, Bestell-, Fertigungs-, Anschluss- oder
Betriebsfreigabe.** Historischer V5.6-Folgekandidat der aktiven
[V5.5-Schaltplanentwürfe](../v5.5-active-schematic-review/README.md),
nicht die später gewählte einfache passive MeasuringBox. Die
Entwurfsunterlagen sind bearbeitbar, aber ausdrücklich nicht als
funktionierendes oder elektrisch sicheres Gerät qualifiziert.

| Original-Kandidat | Positionen | Verbundene Pins | NC-Pins | Offene ERC |
| --- | ---: | ---: | ---: | ---: |
| PCB02_V56 | 137 | 337 | 18 | 3 |
| PCB03_V56 | 59 | 144 | 2 | 3 |

Die 28 ausgewählten Originaldateien (Quell- und native Schaltpläne,
eigene Symbole, technische HOLD-/DNP-Stücklisten und Prüfdaten,
historische Prüfscripte) sind per SHA-256 im
[SOURCE_MANIFEST.json](SOURCE_MANIFEST.json) festgehalten. Die
originalen XML-Netzlisten enthielten Hostpfade; veröffentlicht wird
ausschließlich die normalisierte Komponenten-/Pin-Netz-Zuordnung
in `physical_netlists.json` mit den ursprünglichen XML-Hashes.

Die zwei Schaltplanänderungen betreffen 14 Referenzen gegenüber
V5.5, darunter zwei zusätzliche Bauteile im PCB03-Entwurf.
PCB01 bleibt unverändert. Die Stücklisten enthalten 236 Positionen,
davon 224 aktiv und 12 DNP. Keine Preis- oder Einkaufsfreigabe.
Private Kostenmatrizen, Bestandsdaten, Druck-/Gerberdaten,
lokale Sicherungsarchive und Herstellerdatenblätter werden nicht
veröffentlicht. Historische Generatoren und Prüfskripte sind als
inaktive `.py.txt`-Originale enthalten. Die früheren
Generator-Abhängigkeiten werden aus V5.5 wiederverwendet.

## Reproduzierbar prüfen

Im Repository-Hauptverzeichnis:

```sh
python3 JoMeasure/hardware/v5.6-protection-review/verify_archive.py
# Zusätzlich mit installiertem KiCad CLI:
 /usr/bin/python3 JoMeasure/hardware/v5.6-protection-review/verify_archive.py --native
```

Der erste Befehl überprüft Originaldateien und die gepinnte
V5.5-Basis, sämtliche 501 Pin-Zuordnungen einschließlich 20 NCs,
Komponentenwerte, technische Stücklisten, unsuppressed ERC und
die tatsächlichen 14 geänderten Referenzen. Der exakt gepinnte
historische analytische Checker wird in einer temporären Kopie
für V5.5 (vier erwartete fehlgeschlagene Checks) und V5.6
(sechs bestandene Checks unter Modellannahmen) wiederholt.
64 statische UV-Ecken werden unabhängig aus der Originalgleichung
berechnet und gegen das ursprüngliche CSV geprüft. Die gegenteilige
START-/ON-Topologie bleibt nachweisbar: der ursprüngliche
Wiederanlauf-Gegenfall ist **weiter offen**.

Der native Modus verwendet die bereits gepinnten V5.5-Quellen und
Generatorabhängigkeiten in einem neuen temporären Arbeitsverzeichnis.
Der Originalgenerator wird reproduziert, keine private Sicherung
simuliert oder überschrieben. Nachgewiesen mit KiCad CLI 10.0.8:
18 generierte Dateien bytegleich, beide nativen Schaltpläne bei
ausschließlich normalisierten zufälligen UUIDs gleich, vollständige
frische XML-Netzlisten gleich, je drei unveränderte
`power_pin_not_driven`-Meldungen. Die temporären Arbeitsdaten
werden automatisch entfernt; keine Produktivaktion.

`verify_artifacts.py.txt` bleibt als historisches Original erhalten,
wird aber nicht unverändert ausgeführt: seine früheren privaten
Rückfallarchive und Kostenkontexte werden nicht hier bereitgestellt.
Der veröffentlichte Verifier reproduziert die relevanten technischen
Prüfungen mit der dokumentierten öffentlichen Basis.

## Offene Schutzgrenzen

Die Originalprüfung hat Fehler im unabhängigen P48-Überspannungs- und
Fehlerlatch-Konzept festgestellt. Die Einzelfehlerabschaltung,
definierte und nachgewiesene Bus-Trennung, Entladekontaktfolge und
Wiederanlaufsperre sind nicht abgeschlossen; bei gehaltenem
START kann die Selbsthaltung nach Spannungs-/Freigaberückkehr
erneut anziehen. Kontaktlasten, Versorgung, Temperatur,
Dynamik, Transienten, reale Schutzkoordination und mechanische
Auslegung sind unbewiesen. Die statischen Rechnungen gelten
ausschließlich unter ihren expliziten Annahmen; die ERC-Meldungen
sind nicht unterdrückt. Kein SPICE-Neunachweis für diesen Kandidaten,
keine physische Messung, keine Bauteilfreigabe und keine
Aussage zur realen elektrischen Sicherheit.

**Der Verifier kann nur einen reproduzierbaren Entwurfsstand
bestätigen und gibt stets `NO_GO` aus.** Nicht aufbauen oder
an ESI, Mikrofone, Lautsprecher oder eine Versorgung anschließen.

## Lizenzen

Eigene Hardware-Entwurfsquellen und zugeordnete Hardware-Prüfbelege:
[CERN-OHL-S-2.0](../../../LICENSES/CERN-OHL-S-2.0.txt).
Eigene Generatoren, Verifier und Softwaretests:
[EUPL-1.2](../../../LICENSES/EUPL-1.2.txt).
Eigenständige Anleitung: [CC BY-SA 4.0](../../../LICENSES/CC-BY-SA-4.0.txt).
Copyright (c) 2026 jokusen. Frühere Lizenzrechte bleiben unverändert.
Keine fremden Datenblätter oder Herstellerbibliotheken umgelizenziert.
