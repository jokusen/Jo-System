# JoTasks: strukturierte Aufgabenmetriken

`telemetry.event` nimmt nur bekannte Zahlenfelder und überprüfte Kennungen entgegen. Damit lassen sich Testergebnisse einheitlich verarbeiten, ohne freie Protokolltexte zu übernehmen.

Diese Fassung enthält keinen Aufgabenläufer, Zugriff auf externe Dienste, Freigaben oder Host-Konfiguration. Der [Offline-Test](../tests/test_offline_modules.py) nutzt erfundene Kennungen und Zahlen.

## Ressourcenkoordination mit JoData

Der vorhandene Planungskern `resource_coordination.plan` bewertet übergebene Metadaten der beiden bestehenden Warteschlangen. Er empfiehlt, laufende Arbeit zu beenden, fällige Priorität-0-Prüfungen nicht zu verdrängen, optionale Arbeit bei Ressourcenengpässen zurückzustellen und bei konkurrierender optionaler Arbeit anhand der letzten beobachteten Abschlüsse abzuwechseln.

Mit Python 3.10+ können vorbereitete, vollständige lokale JSON-Zustandskopien ausgewertet werden:

```sh
python3 -B -m JoTasks.resource_coordination eigene-warteschlangen-kopie.json
```

Erfundenes Beispiel für eine mögliche Eingabe zum Bewertungszeitpunkt 1000:

```json
{
  "now": 1000,
  "data": [["sha256/beispiel", "analyse", 4, 900, "CONTINUE", 950]],
  "tasks": [["queued", 900, null, 1]],
  "tasks_running": 0,
  "reasons": []
}
```

- `data`: Zeilen aus Name, Gruppe, Priorität (0–100), Fälligkeitszeit, Status, letztem Abschlusszeitpunkt oder null.
- `tasks`: Zeilen aus Status, Fälligkeitszeit, Abschlusszeitpunkt oder null und Übereinstimmungsmerkmal (0/1) für eine geplante kurze Prüfung. Bei wartenden Einträgen bezeichnet 1 eine aktuell passende geplante Prüfung; bei abgeschlossenen Einträgen bezeichnet 1 einen nachgewiesenen Abschluss dieser Aufgabenklasse, unabhängig von inzwischen abgelaufenen Freigaben. Nicht passende Abschlüsse (0) verändern die Reihenfolge nicht. Den ursprünglichen, nur für wartende Aufträge ermittelten Freigabewert deshalb nicht unverändert als Abschlussmerkmal exportieren.
- `tasks_running`: Zahl **aller** laufenden JoTasks-Aufträge, nicht nur der in `tasks` dargestellten geplanten Prüfungen.
- `reasons`: bereits beobachtete Ressourcenhindernisse aus der bestehenden Ressourcenprüfung. Leere Liste nur bei tatsächlich vorliegenden Prüfergebnissen ohne Hindernisse.
- `now`: gemeinsamer beobachteter Bewertungszeitpunkt; alle Zeiten in Unix-Sekunden bzw. in der synthetischen Eingabe derselben Zeitbasis.

Das Beispiel ergibt `SHORT_CHECK_WINDOW`. Der Leser begrenzt die Eingabe auf 256 KiB und je 256 Zeilen pro Liste; fehlerhafte Eingaben liefern `MEASUREMENTS_UNKNOWN` (Rückgabecode 2). Der Aufrufer muss Vollständigkeit, gemeinsame Zeitbasis, Aktualität und Herkunft der Metadaten vor Verwendung selbst nachweisen. Der Planungskern liest keine produktiven Warteschlangen, startet nichts, reserviert keine Ressourcen und erteilt keine Freigaben. `authorizes_execution` bleibt immer false. Eine Empfehlung ist weder eine Zusage noch ein Schutz vor Rennen zwischen unabhängigen Lesern. Die vorhandenen JoData-/JoTasks-Warteschlangen und ihre geprüften Freigabewege bleiben maßgeblich; die private Host-Anbindung ist hier nicht enthalten. Reale Auftragsnamen, Gründe und Ausgaben nicht öffentlich weitergeben.

Python-Code: [MIT](../LICENSES/MIT.txt).
