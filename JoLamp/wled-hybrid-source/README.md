<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLamp Hybrid V0.2 – ursprünglicher WLED-Integrationsstand

Quellarchiv, **nicht flashfreigegeben**. Dieser Patch stellt die zwei
ursprünglichen JoLamp-Entwicklungscommits für WLED v16.0.1 wieder her.
Damit ist neben dem separat veröffentlichten und korrigierten
[Offline-Vertrag](../hybrid/README.md) auch die tatsächliche frühere
ESP32-C3-Integration nachvollziehbar. Der unveränderte Originalstand
ist nicht die aktuelle gehärtete Python-Bibliothek.

* Upstream: [WLED v16.0.1](https://github.com/wled/WLED/tree/29b389df1c1aaec6ff53aea742d17063b985906c),
  Commit `29b389df1c1aaec6ff53aea742d17063b985906c`.
* Eigene Änderungen: V0.1 `6befc75f47aef342503aa3f0a6608cee425feb27`,
  V0.2 `bf95b36a9768fadca200b1738c40a7ccefdfc9e1`.
* Der Diff enthält alle 16 geänderten Dateien einschließlich
  Original-Encoder, Core-Hosttest, Beispiel-Buildprofil und
  WLED-Integrationsstellen. Er enthält keine Binärdatei, keinen
  privaten Gerätezustand, private Konfiguration oder produktive Daten.
* Original-WLED-Lizenz-/Urheberrechtshinweis: [UPSTREAM-LICENSE.txt](UPSTREAM-LICENSE.txt).
  WLED © 2016–heute Christian Schwinne und die jeweiligen WLED-Mitwirkenden,
  EUPL-1.2-or-later; die eigenen Originaldateien behalten ihre
  SPDX-Hinweise. Keine Änderung der Rechte an früher veröffentlichten
  Versionen. Eine vollständige Quellkopie mit Patch behält die
  Lizenz- und Urheberrechtshinweise des Upstream-Repositories.
* Das Original enthält eine V0.1-README und ein frühes Fixture-Beispiel;
  diese historischen Beschreibungen sind keine freigegebene
  V0.2-Betriebskonfiguration. Die ursprüngliche Build-Akzeptanz wurde
  für den exakten V0.2-Commit dokumentiert; neue Hardware-Abnahme
  und erneuter vollständiger ESP32-Build wurden hier nicht durchgeführt.

## Reproduzierbare Quellprüfung (ohne Gerät)

In einem separaten, leeren Arbeitsverzeichnis und ohne angeschlossenes
Gerät ausführen, nicht in einem installierten WLED-Verzeichnis.
Den absoluten Pfad zum Patch aus diesem Repository verwenden:

```sh
git clone --branch v16.0.1 --depth 1 https://github.com/wled/WLED.git wled-source-review
cd wled-source-review
test "$(git rev-parse HEAD)" = 29b389df1c1aaec6ff53aea742d17063b985906c
git apply --check /absolute/path/jo-hybrid-v02.patch
git apply --index /absolute/path/jo-hybrid-v02.patch
test "$(git write-tree)" = dbf004d4a832b6a3a2e453481a735f164aff9504
g++ -std=c++17 -Wall -Wextra -Werror -pedantic tests/jolamp/test_core.cpp -o /tmp/jolamp_original_core
/tmp/jolamp_original_core
python3 -B jolamp/artnet_frame.py
```

Der Patch wurde frisch auf das exakte öffentliche Upstream-Tag angewandt.
Der resultierende Git-Tree stimmt mit dem ursprünglichen V0.2-Commit
überein. 49.373 Core-Assertions sowie alle 334 Encoder-Adressen und
42 RGBW-Pixel geprüft. Die ursprüngliche Build-Konfiguration erscheint im Patch.
Die spätere Offline-Bibliothek enthält zusätzliche Korrekturen am Encoder
und an der Audiofilterung; dieser historische Patch wurde bewusst nicht
umgeschrieben.

## Keine Betriebsfreigabe

V0.2 ist ein Entwicklungskandidat für eine einzelne 6×7-Matrix mit
begrenzter Helligkeit. Die lokalen Zustands- und Lease-Gates sind
kein Authentifizierungsprotokoll. Die tatsächliche elektrische
Sicherheit, vollständige WLED-Ausgabepfade, asynchrone Presets,
netzbasiertes Replay und physische Dunkelschaltung sind nicht hier
abgenommen. Kein Flashen, OTA, Anschluss- oder Sendetest Bestandteil
dieser Veröffentlichung. Der ursprüngliche Testbuild ist nicht
gleichbedeutend mit einer erfolgreichen Installation.
