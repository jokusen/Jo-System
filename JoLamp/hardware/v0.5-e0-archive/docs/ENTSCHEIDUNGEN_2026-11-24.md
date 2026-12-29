> **HISTORISCH / NICHT NACHBAUEN.** Die erneute KiCad-Prüfung vom 29.12.2026 hat erhebliche Netzlistenfehler einschließlich einer fälschlichen Verbindung von Versorgung und Masse festgestellt. Die ursprünglichen Angaben unten sind Entwurfsabsichten, keine funktionierende Schaltung. Siehe [Befund](../README.md).

# JoLamp Control V0.5 – verbindliche Auswahl (24.11.2026)

**Vom Nutzer bestätigt:**

1. Waveshare Solar Power Manager (D): **ohne Batteriehalter**. Versorgung über getrennt eingebauten, geschützten 1S-LiPo; seine Größe und Eignung bleiben offen.
2. Das hochgeladene STEP-Modell `esp32 c3 supermini.step` **passt mechanisch** zum vorhandenen ESP32-C3 SuperMini (V1601).

**Konsequenz:** Keine erneute mechanische Grundsatzprüfung des ESP-Modells nötig. Das bestehende 16-Pin-THT-Footprint ist weiterhin **elektrisch vorläufig**: Padnummerierung anhand der echten Aufdrucke/Pinout kontrollieren.

**Weitere Schritte vor einer Fertigung:**
- Verbindliche Anschluss- und Bohrzeichnung für Waveshare (D) **ohne** Batteriehalter bestätigen.
- KiCad-Schaltplan/Netzliste mit ESP32, 74AHCT125, 5-V-Verteilung, LED-Schalter, Schutzbeschaltung, Stecker und Sicherungen erstellen.
- USB-Rückspeisung und Modul-Stromgrenzen dokumentieren und prüfen.
- Schaltplan-ERC, Board-DRC, Fertigungsprüfungen und Hardware-Tests.

Die Glasauflage V0.3d (Nuttiefe 1,3 mm) bleibt unverändert.
