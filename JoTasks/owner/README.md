# JoTasks / JoControl Owner – öffentlicher Quellstand

Dieser Quellbaum enthält den tatsächlichen bestehenden JoTasks-Owner mit
SQLite-Warteschlange, JoControl-Oberfläche, Entwicklungsplanung, Anbieter-
und Work-Übergabeverträgen, Ergebnis-/CI-Verifikation, Ressourcen- und
Sicherheitsprüfungen, sowie der zugehörigen ursprünglichen Regressionssuite.
Er stammt aus dem vollständig CI-geprüften vorbereiteten Quellstand `ccd1a61` und ist
keine zweite Warteschlange oder alternative Implementierung.

## Referenzprofil und Betrieb

Die Quellfreigabe enthält ein **lokales, synthetisches Referenzprofil**.
Private Host-, Konto-, Repository-, CI-, Auftrags- und historische
Deploymentbindungen wurden in konsistente Beispielwerte überführt.
Die öffentliche Fassung ist deshalb kein signiertes produktives Update,
kein Beleg für Freigaben eines realen Betreibers und kein Ersatz für die
private Installationskonfiguration. Lokale Authentifizierung, getrennte
Owner-Schreibrechte, exakte Bindungen, Scope-Kontrollen und Fail-closed-
Prüfungen bleiben wirksam. Der eingebaute Listener ist bei diesem Profil
auf `127.0.0.1` beschränkt; die voreingestellten Daten- und Konfigurations-
verzeichnisse heißen `jotasks-reference` und sind vom produktiven Owner getrennt.

Die Python-Standardbibliothek und Linux sind die Ausgangsumgebung.
In einer **frischen, isolierten** Testumgebung ohne produktive Konfiguration
können die lokalen Befehle nachvollzogen werden:

```sh
python3 -B jotasks.py --help
sh scripts/run_local_regression.sh --environment
sh scripts/run_local_regression.sh
```

Für einen rein lokalen Grundtest in einem neuen Testbenutzerprofil stehen
`init`, `list`, `setup-code` und `serve` zur Verfügung. Benutze dafür keine
vorhandene JoTasks-Datenbank, Authentifizierung, produktiven Dienste oder
Root-Installer. Die mitgelieferten Systemd-/Upgrade-/Provider-Quellen sind
Teil des überprüfbaren Programmcodes, jedoch nicht zur unbesehenen
Installation bestimmt. Ein realer Anbieter-/GitHub-Weg benötigt weiterhin
separat eingerichtete, vertrauenswürdige und exakt gebundene lokale
Konfigurationen. Beispiel-Identitäten sind absichtlich keine realen
Ausführungsberechtigungen. Die `docs/`-Dateien beschreiben ausgewählte
historische Vertragsentwürfe; sie sind keine aktuelle Freigabe.

Die CI nutzt disposable Ubuntu-Runners, die ursprüngliche vollständige
Unittest-Suite und den UID-1000-Dateimodus der bestehenden Prüfumgebung.
Der Code startet in CI keine produktiven Jo-Systeme, Dienste oder Anbieter.
Erfolgreiche CI ist nicht gleichbedeutend mit einer Installation oder
Geräte-/Anbieterabnahme.

`SOURCE_ORIGINS.json` führt die übernommenen Originaldateien, SHA-256-Werte,
gezielten Profilanpassungen und neuen Regressionen nachvollziehbar auf.
Die [geschützte projektübergreifende Arbeitsliste](docs/JOTASKS_WORKLIST.md) und die eng begrenzten JoData-Eingabeprüfungen sind mit den ursprünglichen Tests enthalten. Der neue Quellstand ist nicht als produktiv installiert bestätigt. Die spätere geprüfte Quellkorrektur öffnet die Arbeitslistenvorschau mit dem vorhandenen lesenden SQLite-Adapter (keine WAL-Umschaltung oder neue Datenbank) und schließt GitHub-Statuszeilen ohne passende Herkunft aus. Die originale Review-Suite bleibt gemeinsam mit den bereits öffentlichen, strengeren Prüfungen erhalten; die Vorschau ist keine Ausführungsberechtigung.

Die geprüfte Wiederverwendung vorhandener Pull Requests aus dem nachfolgenden ursprünglichen Quellstand `5cb3fa1` unterstützt eine exakte, unveränderliche Basis-, Kopf- und Baumbindung mit eigener lokaler Betreiberfreigabe. Die vorhandene Warteschlange und geschützte CI-/Merge-Prüfung werden wiederverwendet; kein Modellaufruf für bereits geprüfte Änderungen, keine Erweiterung bestehender Freigaben. Die öffentliche Referenz verwendet ausschließlich die synthetischen Repository-Bindungen; der echte Transport wird in Tests nur simuliert.

Die Entwicklungswarteliste aus dem nachfolgenden ursprünglichen Quellstand `668cb92` nimmt weitere reguläre, authentifizierte Entwurfsaufträge während eines laufenden Auftrags an. Dieselbe SQLite-Warteschlange und derselbe Worker erhalten Prioritätsänderungen, Abbruch vor dem Start und sequenzielle Abarbeitung. Die Warteliste gewährt weder eine geschützte Übernahme noch eine Installation; die praktische Abnahme bleibt von der öffentlichen Quellprüfung getrennt.

Die nächste ursprüngliche Version `c88732f` korrigiert die Anbieterauswahl für neue Aufträge: Codeänderungen bevorzugen Codex, Analyse und Dokumentation Gemini; Work ist nur ausdrücklich auswählbar. Signierte historische Routing-Versionen behalten ihre bisherige Bedeutung, unbestätigte Work-Ergebnisse werden nicht automatisch wiederholt. Die mobile Entwicklungsansicht hat einen Auftragseingang, getrennte Entwurfs- und Direktstartaktionen, eine priorisierte Warteliste sowie klare Status- und Historienanzeigen. Bestehende Schutzregeln und explizite Berechtigungen bleiben unverändert.

Bei einem großen Jo-System-Katalog verwendet die Entwurfsplanung die im Auftrag ausdrücklich benannten Teilmodule sowie die gemeinsamen Testpfade. Der vollständige Quellbaum und alle bestehenden Berechtigungsprüfungen bleiben gebunden. Ein weiterhin zu großer oder unklarer Bereich wird abgelehnt, nicht abgeschnitten. Das gilt auch für Work; ein erneuter realer Anbieterlauf und eine produktive Installation sind gesondert nachzuweisen.

Der Copilot-Vorschlagsparser prüft die begrenzte JSONL-Ausgabe der qualifizierten CLI 1.0.129 auf genau einen gebundenen, erfolgreichen Modellaufruf ohne Werkzeuge, Dateiänderungen oder BYOK. Erst die bestehende Owner- und Runner-Bindung kann eine Ausführung autorisieren; diese Quellergänzung aktiviert keinen Anbieter, keine Anmeldung und keine Netzfreigabe.

Der Mistral-Vibe-Vorschlagsparser prüft die begrenzte JSON-Ausgabe der qualifizierten CLI 3.2.10 auf einen vollständig gebundenen, werkzeuglosen Antwortzug. Die äußere Owner-/Runner-Isolation, genaue Anmeldeberechtigung und der tatsächliche Free-Tarif mit deaktiviertem Mehrverbrauch müssen getrennt nachgewiesen sein. Der Parser gibt nur das untrusted JSON-Ergebnis zurück; Gesprächs- und Reasoning-Daten bleiben privat. Er klassifiziert keine Kontingenterschöpfung und aktiviert keinen Anbieter.

Die vorhandene signierte Entwurfs-Warteschlange unterstützt im Quellcode jetzt ausdrücklich gewählte Copilot- (Routing v5) und Mistral-Vibe-Aufträge (Routing v6). Historische Routing-Versionen, gewöhnliche Standardauswahl und geschützte Übernahmen bleiben unverändert. Der vorhandene native Runner verwendet feste geprüfte Binär-/Runtime-Referenzen, getrennte private Anbieterzustände und begrenzte Antworten; Modellwerkzeuge bleiben deaktiviert. Mistrals Runtime-/OIDC-Prüfung ist auch in der flachen installierten Runner-Layoutreferenz verfügbar. Die Pfade und Pins dieser öffentlichen Referenz sind keine reale Installations- oder Anmeldekonfiguration. Produktive Anbieterinstallation und echte Ende-zu-Ende-Abnahme sowie Kontingenterschöpfung und automatischer Anbieterwechsel müssen getrennt nachgewiesen werden.

Historische private Betriebsakten, Rohprotokolle, Konfigurationen,
Schlüssel, Datenbanken, private Repository-Historie und Modelle fehlen
bewusst. Die bisherigen öffentlich nutzbaren read-only Adapter im
übergeordneten JoTasks-Verzeichnis bleiben als Kompatibilitätsoberflächen
bestehen und werden nicht als zweiter Owner betrieben.

[Öffentliche Entwicklung und Projektgrenzen](docs/PUBLIC_DEVELOPMENT.md) · [Lizenzzuordnung](LICENSE.md)
