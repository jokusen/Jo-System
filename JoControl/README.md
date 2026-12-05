# JoControl: Testläufe vergleichen

`trends.summarize` vergleicht Ergebnisse nur bei passender Testsuite und vergleichbarer Anzahl Tests. Laufzeitänderungen sind Hinweise, keine Beweise für eine Regression. Das Modul arbeitet mit übergebenen Ergebnissen; es startet keine Jobs und öffnet keine Verbindung.

Das Beispiel im [Offline-Test](../tests/test_offline_modules.py) nutzt erfundene Läufe. Der JoTasks-Ausschnitt für strukturierte Metriken steht [hier](../JoTasks/README.md).
