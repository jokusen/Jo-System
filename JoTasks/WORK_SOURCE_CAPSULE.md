# JoTasks: exakte Quellpakete und KI-Kandidaten

Die vorhandenen Work-Quellpakete werden hier als öffentlicher, lokal
nutzbarer Quellcode veröffentlicht: deterministischer ZIP-Aufbau,
vollständige Git-Baumprüfung, SHA-256-Prüfung aller Bytes, statischer
Kandidatenvergleich und der ursprüngliche textbasierte Antigravity-Adapter
für zwei ausdrücklich begrenzte Testaufträge.

## Vorhandenes Quellpaket bauen und prüfen

Ein vertrauenswürdiger, sauberer lokaler SHA-1-Git-Checkout und unabhängig
vom Owner geprüfte Repository-/Head-/Tree-Identitäten sind Voraussetzung.
Kein Netzwerk, kein Checkout, kein Provideraufruf. Externe Git-Filter werden
nicht zugelassen. Der vollständige getrackte Baum landet in einem
**privaten** ZIP; das Archiv kann private Quelltexte enthalten und darf
nicht automatisch weitergegeben oder veröffentlicht werden. Der vorhandene
Launcher muss explizit mit geprüftem SHA-256 bereitgestellt werden. Er
wird als Byteinhalt aufgenommen und verifiziert, jedoch nicht ausgeführt.

```python
from JoTasks.work_source_preflight import CapsuleScope, verify
from JoTasks.build_source_capsule import build

# Ausschließlich vom bereits bestehenden Owner geprüfte Werte einsetzen.
# Das Beispiel beschreibt die Schnittstelle, es startet keine Entwicklung.
def local_capsule(root, output, launcher, trusted_head, trusted_tree, trusted_launcher_sha):
    scope = CapsuleScope("example/fixture", required_paths=("tests/test_demo.py",))
    receipt = build(root, trusted_head, trusted_tree, output, scope=scope,
                    launcher=launcher, launcher_sha256=trusted_launcher_sha)
    return verify(output, receipt["archive_sha256"], trusted_head, trusted_tree,
                  scope=scope, launcher_sha256=trusted_launcher_sha)
```

Der ursprüngliche Archivaufbau bleibt erhalten (`manifest.json`,
`source/...`, gepinnter `work_source_preflight.py`-Byteinhalt). Die
öffentliche Implementierung verlangt alle Vertrauens-Pins als explizite
Eingabe statt privater fest eingebauter Repository-IDs. Bei einem
repositorybezogenen V2-Auftrag mit Issue-Marker gibt der Owner zusätzlich
den unabhängigen geprüften Basis-Head/Baum und die Repository-ID vor.
Nur der genau bestimmte hinzugefügte Marker ist gegenüber dem Basisbaum
zulässig. Mehrdeutige Pfade, nicht reguläre ZIP-Mitglieder, geänderte
Quellbytes, fehlende Dateien und falsche Launcher-Prüfsummen werden
abgelehnt. Ziel-Dateien werden nicht überschrieben; eine optionale
Extraktion benötigt ein vorhandenes leeres privates Verzeichnis.

## Antigravity-Auftragsvorbereitung und Ergebnisprüfung

`antigravity_provider.prepare` nimmt die frische geprüfte Vorbereitung
des vorhandenen Owners und das exakte Quellpaket entgegen. Nur die beiden
bestehenden eingeschränkten Testdatei-Profile werden verarbeitet.
Die Anforderungs-ID bleibt die ursprüngliche repositorybezogene
Issue-ID-Bindung. `argv` beschreibt den ursprünglichen textbasierten
nativen Aufruf; es startet ihn nicht. Der Prompt kann private Quelle
enthalten und wäre bei einem späteren Kommandozeilenaufruf für
entsprechend berechtigte lokale Prozessbeobachter sichtbar. Der Code
erteilt keine Ausführungsberechtigung und bestätigt keine aktuelle
Modellverfügbarkeit oder Kontingente.

`review` baut die Anfrage aus den frisch vom Owner bereitgestellten
Nachweisen neu auf, bevor die gespeicherte Antwort als Kandidat übernommen
wird. `append_methods` und `candidate_policy` prüfen statisch, dass nur
neue konkrete Testmethoden hinzukommen; sie kompilieren, aber **führen
keinen Kandidatencode aus**. Modellmeldung und Prüfsumme sind kein
Funktions- oder Auslieferungsnachweis. Die vorhandene
vertrauenswürdige Testumgebung und die anschließende Owner-Abnahme
bleiben separat erforderlich. Die eigentliche private Launcher-/Owner-
Anbindung und der reale Provider-Aufruf sind nicht Teil dieses
öffentlichen Pakets.

Alle Tests verwenden synthetische Git-Checkouts, ZIPs, Vorbereitung
und Provider-Antworten. Keine echte Anmeldung oder Quelle wird
hochgeladen, keine Zusatzcredits oder Modellaufrufe.
Python-Code MIT, Dokumentation CC BY 4.0.
