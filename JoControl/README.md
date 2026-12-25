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

## Testlauf-Ergebnisse vergleichen

`trends.summarize` nimmt bereits erfasste Laufmetadaten in zeitlicher Reihenfolge (neuester zuerst). Für einen Vergleich müssen Herkunft und Testsuite-Signatur übereinstimmend und die Quellrevisionen bekannt sein. Beispielsweise können numerische Metriken aus [JoTasks.run_history](../JoTasks/README.md#numerische-ergebnisse-aus-testprotokollen-lesen) übernommen werden; der tatsächliche Status und die Provenienz müssen unabhängig belegt werden. Eine kopierte Textzeile allein ist kein Ausführungs- oder Versionsnachweis.

Fehlende Teilzählungen und nicht abgeschlossene Aufträge gelten nicht als stabile oder wiederhergestellte Tests. Gemeldete Fehler oder fehlgeschlagene Tests zählen auch bei einem widersprüchlichen `done`-Status als Fehler. Ein vollständig belegter fehlgeschlagener Lauf ohne Zusammenfassung darf weiterhin als Abbruch verglichen werden; eine abweichende Testanzahl macht zwei vorhandene Summen unvergleichbar. Unzulässige Laufzeitwerte werden nicht als Zeitgewinn oder Zeitverlust interpretiert. Ein gleicher Teststand ist keine Garantie für funktionierende Produktion; Laufzeitänderungen sind nur Hinweise.

## Softwareänderungs-Vorschläge vorprüfen

Der ursprünglich in JoControl/JoTasks entwickelte reine Vorschlagsvertrag
(PR-B0) kann jetzt auch als eigenständige Offline-Prüfung verwendet werden.
Er ist absichtlich **kein ausführbarer Auftrag und keine Freigabe**.
Die öffentliche Variante benötigt Repository und Basiscommit ausdrücklich
als unabhängig ermittelte Referenz, statt ein privates Repository
einzubauen.

Beispiel mit fiktivem Repository und Basiscommit (als `vorschlag.json`
speichern):

```json
{
  "version": "jocontrol-software-change-proposal-v1",
  "issue_id": 31,
  "repository": "example-owner/example-project",
  "base_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "intent": "documentation_only",
  "paths": ["docs/SECURITY.md"],
  "test_profile": "jotasks-stdlib-simulated"
}
```

```sh
python3 -B -m JoControl.proposal_check --repository example-owner/example-project --base-sha aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa < vorschlag.json
```

Repository und Commit bei eigenen Vorschlägen selbst aus einer
vertrauenswürdigen, aktuellen Quelle ermitteln, nicht einfach aus der
ungeprüften Vorschlagsdatei übernehmen. Der Prüfer fragt GitHub nicht ab.
Er prüft die exakte Übereinstimmung sowie das feste Schema, die Issue-Nummer,
den historischen Testprofil-Bezeichner und den beschränkten Pfadumfang.
Dieser Vertrag gilt nur für die zwei ursprünglichen Vorschlagsarten:
`documentation_only` (Markdown unter `docs/`) oder `test_only`
(Testmodule unter `tests/` mit Dateinamen `test_*.py`). Höchstens drei
Pfade, Eingabe und kanonisches JSON höchstens 2048 Byte. Keine
Pfadüberläufe über Verzeichnisse, versteckten Komponenten, doppelten
Schlüssel, mehrdeutigen Groß-/Kleinschreibungen, kollidierenden Datei-
und Verzeichnispfade, reservierten Windows-Gerätenamen oder Zusatzfelder
wie Freigaben und Befehle. Es werden nur die angegebenen Zeichenketten
geprüft, nicht der wirkliche Dateisystem- oder Git-Zustand.

Exit 0 ergibt einen formal passenden, aber weiterhin **blockierten**
Vorschlag mit SHA-256 und einem deterministischen Branch-Namensvorschlag.
Die Prüfsumme bindet die Eingabefelder und die Reihenfolge der Pfadliste;
die Ausgabe sortiert die Pfade. Sie ist keine Signatur oder
Authentizitätsbestätigung. Exit 2 weist eine ungültige Eingabe mit einem
festen Fehlercode zurück. Ein formal passender Pfad sagt nichts über
den tatsächlichen Inhalt, mögliche gefährliche Testdateien, Symlinks,
vorhandene Dateien oder erforderliche weitere Prüfungen aus.
Keine Änderung an Arbeitskopien, Branches, Issues, CI, Jobwarteschlangen,
Betriebsfreigaben oder produktiven Diensten. Das Modul verändert
weder die aktive JoTasks-Ausführung noch deren Kontingentregeln.
