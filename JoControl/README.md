# JoControl: Testläufe vergleichen

`trends.summarize` vergleicht Ergebnisse nur bei passender Testsuite und vergleichbarer Anzahl Tests. Laufzeitänderungen sind Hinweise, keine Beweise für eine Regression. Das Modul arbeitet mit übergebenen Ergebnissen; es startet keine Jobs und öffnet keine Verbindung.

Das Beispiel im [Offline-Test](../tests/test_offline_modules.py) nutzt erfundene Läufe. Der JoTasks-Ausschnitt für strukturierte Metriken steht [hier](../JoTasks/README.md).

## Passive Ressourcenbeobachtung

Der vorhandene Auswertungskern prüft ausdrücklich übergebene Messwerte, ohne den Host anzufragen, Aufgaben zu starten oder Freigaben zu erteilen.

```sh
python3 -B -m JoControl.host_observation eigene-ressourcen-kopie.json
```

Erfundene Eingabe:

```json
{"ram":8192,"free":40000,"memory":0.1,"io":9,"swap":0,"archive":"archive_work_pending"}
```

RAM und freier Speicher in MiB, Memory-/I/O-PSI als Prozentwert `full avg10`, Swapbelegung in Prozent. Fehlende Messwerte als null. `archive` ist der bereits beobachtete Zustand der Archivaufgaben: `unknown`, `archive_running`, `archive_jobs_done` oder `archive_work_pending`. Dieser gibt keine Auskunft über andere Rettungsprozesse. Zeitbasis, Aktualität und Herkunft der Messwerte muss der Aufrufer selbst sicherstellen.

Die übernommenen Beobachtungsschwellen (32 GiB frei, 4 GiB verfügbarer RAM, Memory-PSI >1 %, I/O-PSI >5 %) sind Hinweise aus der bestehenden Diagnose; keine neuen Betriebslimits oder Anbieter-Kontingente. Das Beispiel ergibt `IO_PRESSURE` und `defer`. Die Gründe lassen sich an den [JoTasks-Planungskern](../JoTasks/README.md#ressourcenkoordination-mit-jodata) weiterreichen. Fehlende/ungültige Messwerte ergeben keine positive Bestätigung; ungültiges Eingabeformat liefert Code 2. Code 0 bedeutet nur gültiges Eingabeformat. Auch `no_observed_threshold_breach` erteilt keine Freigabe und garantiert keine Stabilität. Nur vertrauenswürdige lokale JSON-Kopien bis 64 KiB; keine Live-Erfassung, keine Änderung bestehender Schwellen oder Dienste.

Python-Code: [MIT](../LICENSES/MIT.txt).
