# Mitmachen

Neue Änderungen zuerst in einem eigenen Branch vorbereiten und als Pull Request gegen `main` einreichen. Beschreibe, was sich ändert, wie es getestet wurde und was noch offen ist.

## Vor dem Pull Request

```sh
python3 -m unittest discover -s tests -v
python3 -m JoLight.demo
```

GitHub prüft die Offline-Tests und die JoLight-Beispielausgabe. Die Prüfungen starten keine Drucker oder Lampen und benötigen keine Zugangsdaten zu Installationen.

Verwende nur erfundene Testdaten. Zugangsdaten, private Messwerte, reale Gerätekennungen, interne Adressen, Betriebsprotokolle und Rettungsdaten gehören weder in Dateien noch in Issues oder Testausgaben. Physische Tests bitte als solche dokumentieren und klar von Softwaretests unterscheiden. Die Lizenzzuordnung steht unter [Lizenzen](LICENSE.md).
