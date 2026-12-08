# Jo-System

Jo-System verbindet Projekte für selbstgebaute Beleuchtung, Veranstaltungstechnik, Energie und lokale Automatisierung. Hier liegen die öffentlichen Teile der Projekte: CAD-Passproben, Offline-Code und Projektübersichten.

| Modul | Aufgabe | Öffentlich verfügbar |
| --- | --- | --- |
| [JoLamp](JoLamp/README.md) | Drahtlos steuerbare Einmachglas-Tischlampe | Mechanische Passproben V1.6 und V1.7 |
| [JoLight / JoStage](JoLight/README.md) | Lichtlogik und Showsteuerung | Offline-Demo |
| [JoPrint](JoPrint/README.md) | Druckvorbereitung und Prüfteile | Statischer Offline-Check |
| [JoEnergy](JoEnergy/README.md) | Energieübersicht | Offline-Check der Messdatenqualität |
| [JoHome](JoHome/README.md) | Lokale Bedienoberfläche | Offline-Temperaturbeispiel mit Messlücke |
| [JoTasks](JoTasks/README.md) | Aufgabenverwaltung | Strukturierte Aufgabenmetriken |
| [JoControl](JoControl/README.md) | Anbindung und Auswertung lokaler Dienste | Vergleich von Testläufen |
| [JoData](JoData/README.md) | Bestandsaufnahme und Datenorganisation | Prüfsummenvergleich im Speicher |
| [JoMeasure](JoMeasure/README.md) | Messbox und Auswertung | CSV-Auswertung mit synthetischen Beispieldaten |
| [JoZoe-RDKS](JoZoe-RDKS/README.md) | Darstellung von Reifendruck-Messwerten | Projektübersicht |

Diese Ausschnitte sind keine produktiven Installationen. Die neuen Offline-Beispiele verwenden ausschließlich künstliche Daten. Tests: `python3 -m unittest discover -s tests -v`.

Zum Ausprobieren ohne Hardware: [JoLight-Offline-Demo](JoLight/README.md) oder [JoHome-Temperaturbeispiel](JoHome/README.md). [JoLamp-Passproben und bekannter V1.7-Druckfehler](JoLamp/README.md).
