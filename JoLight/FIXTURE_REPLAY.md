# JoLight – Fixture-Sanity und Kameraantworten offline nachvollziehen

Dieses Paket veröffentlicht die ursprüngliche Auswahl und Reihenfolge der Prüfschritte aus `active_verification.py` und die Sanity-/Retry-Auswertung von `test_fixture_runner.py`. Verwendet die öffentlichen Profilmodelle, semantischen Research-Schritte und die vorhandene Vision-Fusion. Kein zweiter Controller und keine Live-Testfreigabe. Bis zu vier bereits vorgegebene synthetische Vorher-/Nachher-Paare werden in der Originalreihenfolge (Dimmer, Farbe, Effekte, optional virtuelle Bewegung) ausgewertet. Fehlende erforderliche Kamerarollen, ungültige Messwerte oder mehrdeutige Antworten bleiben erkennbar. Der Hazer bleibt ausgeschlossen.

`build_fixture_sanity_steps`, `select_next_probe` und `replay_fixture` sind direkt als Python-Funktionen nutzbar. Beispiele für die genaue Eingabestruktur stehen in [den Regressionstests](../tests/test_fixture_replay.py). Ein Paar bindet die `step_id` an `before` und `after`: jede Beobachtung benötigt eine Session-ID, passende `measurement_id` (`step_id:reference` bzw. `step_id:sample`), eindeutige synthetische Kamera- und Frame-ID, Kamera-Rolle, `result_state`, `frame_valid`, explizite Qualität von 0 bis 1 und bei gültigem Frame Helligkeit zwischen 0 und 1. Kameraausfälle werden nicht als 0 Helligkeit eingesetzt. Die Auswahl wechselt bei mehrdeutiger Evidenz zum nächsten noch nicht verwendeten Schritt. Ein fehlender Abschnitt ist kein bestandener Test.

```sh
python3 -m unittest discover -s tests -p test_fixture_replay.py -v
```

Die Statuswerte sind **ausschließlich Ergebnisse der synthetischen Auswertung**. Übergebene IDs und Messwerte sind keine nachgewiesenen realen Kameradaten. Keine Verbindung zu Lichtsteuerung, Netz, Kamera, Relais, Dateisystem oder produktiver Patch-Konfiguration; keine Freigabe und kein Hardware-Nachweis. Die laufende Entwicklung der echten Test-Worker, Kameraerfassung, Ausgabe- und Sicherheitsadapter bleibt separat.
