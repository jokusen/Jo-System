# JoTasks: vorhandene feste Diagnoseabläufe

Die drei bereits vom JoControl-Auftragszugang zugelassenen Workflow-Typen
haben jetzt ihre ursprüngliche Owner-Implementierung in der öffentlichen
Quelle: Systemübersicht, Dienstzustand und Root-Dateisystemkapazität.
Die unveränderten festen Befehlslisten enthalten nur lesende Abfragen
(`uptime`, `free`, `uname`, `systemctl --user is-active`, `ss -lnt`,
`df -h /`). Der ältere Autopilot-V1-Lesecheck verwendet dieselbe Liste
und dieselbe Resultatprüfung.

Diese Module starten keine Prozesse und öffnen selbst keine Datenbank.
Ausschließlich der bestehende JoTasks-Owner übergibt eine eigene
SQLite-Verbindung und den geprüften Diagnose-Callback. Er muss die
Auftragsannahme und seine Transaktionen über alle Eingänge hinweg
serialisieren; diese Funktionen sind keine Ausführungsberechtigung.

- `create_schema` ergänzt die bestehenden Workflow-Journal-Tabellen.
- `prepare` gehört in die vorhandene Claim-Transaktion des Owners
  (Parent running, erster Versuch, einmalig). `execute` beansprucht
  den gespeicherten Ablauf genau einmal und prüft Parent, Plan,
  Quellenbindung und aktuellen Schritt vor jeder lesenden Abfrage.
- Pro Schritt wird nur ein minimales Resultat und der Hash des
  vom vertrauenswürdigen Callback gelieferten Textes gespeichert.
  Keine IP-Adressen, Rohdiagnosen oder Gerätedaten im Bericht.
  Dieser Hash ist kein unabhängiger Hardware- oder Herkunftsnachweis.
- Erst `finalize` in derselben Parent-Abschlusstransaktion führt die
  verifizierten Schritte in den Abschlusszustand über.
- Bei Unterbrechung kann der vorhandene Owner `recover_abandoned`
  anwenden. Ein unklarer oder bereits abgeschlossener Auftrag wird
  nicht erneut ausgeführt und eine Wiederholung überschreibt nicht
  seinen bisherigen Abschlussbeleg.

Keine Änderungen an produktiven Diensten, keine zweite Warteschlange,
keine physische Aktion. Tests verwenden ein temporäres SQLite-Modell
als synthetischen Owner und künstliche Befehlsresultate. Python-Code MIT,
Dokumentation CC BY 4.0.
