# JoEnergy – historische Raumklima-Empfehlung im reinen Schattenmodus

Veröffentlicht die tatsächliche, bereits vorhandene
`joenergy_climate_shadow.py`-Simulation und deren ursprüngliche Tests.
Dies ist **nur ein rein mathematischer Vergleich** mit übergebenen,
hypothetischen Eingängen. Kein Sensorabruf, keine Wärmepumpen-
oder Modbusverbindung, keine Gerätefreigabe, kein Heizungsstellwert.
Thermondo/HEMS bleibt die einzige aktive Regelung; dies ist weder eine
Produktivintegration noch ein Nachweis einer Energieeinsparung.

```sh
python3 -m JoEnergy.climate_shadow
```

Der Aufruf demonstriert ausschließlich erfundene Raumwerte; keine
persönlichen Messdaten werden geladen, keine Dateien erstellt und
keine Einstellungen geändert. Die Python-Funktion
`shadow_recommendation(rooms, now=..., previous_curve_shift_k=...,
last_adjustment_at=..., outdoor_c=..., lg_outdoor_c=...)` akzeptiert
explizit übergebene Beobachtungen. Zeitangaben müssen Zeitzonen tragen.
Die ursprünglichen simulierten Regeln bleiben erkennbar: zwei
unabhängige aktuelle Räume, Vergleichen der jeweiligen Zielabweichungen
statt absoluter Zimmertemperaturen, Median-Ausreißerprüfung,
optionaler vollständiger Außentemperaturvergleich, Deadband 0,3 K,
höchstens 0,5 K hypothetische Änderung pro Modellstunde und
±2 K hypothetischer Offset. Das sind historische Modellannahmen,
**keine freigegebenen Einstellungen für eine reale Anlage**.

Mehrfach gezählte Sensoren/Räume, inkonsistente Außenwerte, ungültige
Zahlen oder Zeitangaben führen nicht zu einer hypothetischen Änderung.
Wenn beide Außentemperaturen fehlen, ist ein rein innenraumbezogener
Vergleich möglich; `outdoor_comparison_available=false` kennzeichnet
die fehlende Vergleichsgrundlage. Ein nicht validierbarer ursprünglicher
Offset bleibt `null`, niemals ein erfundener Nullwert.

Alle Ergebnisse tragen SHADOW_ONLY, hypothetical_only=true,
control_enabled=false und hardware_access=false. Raumwerte, Namen und
Sensor-IDs des eigenen Bestands gehören nur in private lokale Daten.
Die spätere EOS-/HEMS-Integration und reale Thermik/Komfortabnahme sind
separate Aufgaben. Keine automatische oder manuelle Übernahme der
Beispielzahl als reale Heizungseinstellung empfohlen.

Originale SHA-256-geprüft:
- `joenergy_climate_shadow.py`:
  `2ea0b55afe396ce467fe756c79ff7e9916efd6a6e745ac3dfb52f28a56c3a3a7`
- `test_joenergy_climate_shadow.py`:
  `8cb92cb8bb84bc16626ad18ceb6af2592c5a3db7c544d597af93a3f852d79f1a`

Eigene Software/Tests EUPL-1.2; diese Dokumentation CC BY-SA 4.0.
