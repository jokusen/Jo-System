# JoEnergy: Messdatenqualität

`energy_quality.evaluate` prüft bereits vorliegende Messwerte auf fehlende, alte oder nicht plausible Angaben. Der öffentliche Ausschnitt erfasst keine Daten, verbindet keine Geräte und trifft keine Steuerentscheidungen.

Der [Offline-Test](../tests/test_offline_modules.py) verwendet ausschließlich erfundene Werte.

## Eigenes PV-Protokoll auswerten

Mit Python 3.10 oder neuer im Hauptordner starten. Am besten eine abgeschlossene oder lokal kopierte JSONL-Datei verwenden:

```sh
python3 -B -m JoEnergy.pv_log "/pfad/zum/pv-protokoll.jsonl"
```

Unter Windows mit installiertem Python-Launcher geht auch `py -3 -B -m JoEnergy.pv_log "D:\Messungen\pv-protokoll.jsonl"`.

Pro Zeile erwartet das Programm ein JSON-Objekt mit `observed_at_utc` (ISO-Zeitstempel mit Zeitzone) und `ac_power_w` (Watt oder `null`). Andere Felder werden ignoriert. Dieses Beispiel ist erfunden:

```jsonl
{"observed_at_utc":"2026-01-01T10:00:00Z","ac_power_w":null}
{"observed_at_utc":"2026-01-01T10:15:00Z","ac_power_w":0}
{"observed_at_utc":"2026-01-01T10:30:00Z","ac_power_w":42.5}
```

Die Ausgabe trennt gültige Werte, echte 0 W und ausdrücklich fehlende Werte. Sie zeigt die höchste gemessene Leistung und den letzten gültigen Wert mit Zeitstempel. Nicht aufgezeichnete Zeitpunkte werden nicht ergänzt; das Programm berechnet keine kWh. Fehlerhafte Zeilen und doppelte oder rückwärts laufende Zeitstempel brechen mit Rückgabecode 2 ohne Teilausgabe ab.

Die Datei bleibt unverändert. Es gibt keinen Netzwerk- oder Gerätezugriff. Reale Protokolle nicht in öffentliche Issues hochladen. Python-Code: [MIT](../LICENSES/MIT.txt).
