# Mitmachen

Neue Änderungen zuerst in einem eigenen Branch vorbereiten und als Pull Request gegen `main` einreichen. Beschreibe, was sich ändert, wie es getestet wurde und was noch offen ist.

## Vor dem Pull Request

```sh
python3 -m unittest discover -s tests -v
python3 -m JoLight.demo
```

GitHub prüft die Offline-Tests und die JoLight-Beispielausgabe. Die Prüfungen starten keine Drucker oder Lampen und benötigen keine Zugangsdaten zu Installationen.

Verwende nur erfundene Testdaten. Zugangsdaten, private Messwerte, reale Gerätekennungen, interne Adressen, Betriebsprotokolle und Rettungsdaten gehören weder in Dateien noch in Issues oder Testausgaben. Physische Tests bitte als solche dokumentieren und klar von Softwaretests unterscheiden. Die Lizenzzuordnung steht unter [Lizenzen](LICENSE.md).

## Lizenz für Beiträge

Prüfe vor der Einreichung die konkrete [Lizenzzuordnung](LICENSE.md).
Neue eigene Beiträge werden unter dem passenden neuen Standard
(EUPL-1.2 für Software, CERN-OHL-S-2.0 für Hardwarequellen,
CC-BY-SA-4.0 für eigenständige Dokumentation) bereitgestellt, sofern keine
abweichende, bereits geltende Lizenz erforderlich ist. Nenne in deinem
Pull Request die Herkunft neuer Dateien, ihre SPDX-Lizenzkennung und
gegebenenfalls verwendete Fremdquellen. Bestätige, dass du die Rechte hast,
den Beitrag unter dieser Lizenz bereitzustellen. Bestehende Copyright- und
Lizenzhinweise bleiben erhalten; bei unklarer Rechtslage zunächst nur
klären, nicht veröffentlichen.
