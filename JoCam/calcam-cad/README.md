# CalCam-Kamerahalter und Dual-Kamera-Gehäuse: Originalquellen

Zwei vom JoCam-Stock-Kamera-Halter getrennte mechanische Entwicklungsreihen
für die JoLight-Kalibrierkamera. Hier liegen die ursprünglich gespeicherten
editierbaren CAD-Quellen, nicht neue nachgezeichnete Modelle.

**Historische Prototypen. Kein Traglast-, Dauerfestigkeits-, Temperatur-,
Aufhängungs- oder physischer Passformnachweis. Nicht über Personen oder
über Kopf einsetzen.** Insbesondere ist der alte V0.1-Halter mit getrennten
Teilvolumen nicht für den Einsatz vorgesehen. Der V0.2-Linsenclip besteht
auch aus zwei Körpern. Bei V0.5 die historische CLOSE-0.0-Variante nicht
verwenden; sie wurde in V0.6 entfernt. Der aktuelle Stand dieses Archivs
ist keine Freigabe zur dauerhaften Montage.

## Vorhandene Originalrevisionen

- [Dual-Kamera V1](dual/v1), [V3](dual/v3), [V4](dual/v4): Gehäuse der
  Referenzkamera, Deckel und gemeinsame Grundplatte für die Referenz-
  und Kandidatenkamera. V3/V4 ändern den Halt des OV5640-Moduls; V4
  berücksichtigt die bewegliche, mitgelieferte Abdeckung der
  Kandidatenkamera. Kein fremdes Herstellergehäuse wird verteilt.
- [Halter V0.1](mount/v0.1), [V0.2](mount/v0.2), [V0.3](mount/v0.3),
  [V0.4](mount/v0.4): die historischen OpenSCAD-Quellen für die
  XIAO ESP32-S3 Sense / OV3660-Aufnahme, Anker und Neigebügel.
- [Modularer JCI-1-Halter V0.5/V0.6](modular): die ursprünglichen
  CadQuery-Generatoren, fünf exakt übernommene V0.4-Eingabemeshe als
  notwendige Abhängigkeit und die ursprünglichen Beschreibungen.
  V0.6 ergänzt den überarbeiteten Modulschutz und die Rastgeometrie.
  Vorherige physische Passproben betrafen Teilgeometrien, nicht die
  dauerhafte Lastaufnahme des vollständigen modularen Systems.

In [SOURCE_MANIFEST.json](SOURCE_MANIFEST.json) sind Quelle und SHA256
jedes übernommenen Stücks dokumentiert. Die sieben OpenSCAD-Dateien
sind byteidentisch. Die beiden Python-Generatoren verwenden unveränderte
ursprüngliche Geometrie, aber ein ausdrücklich neues Ausgabe-Verzeichnis
und keine lokale importierte Abhängigkeitskopie. Der ursprüngliche
Archivname dokumentiert lediglich die Herkunft. Die historischen
README-Dateien wurden mit dem oben genannten Warnhinweis versehen.
Eigene CAD-Geometrie und Generatoren: [CC0 1.0](../../LICENSES/CC0-1.0.txt);
Dokumentation: [CC BY 4.0](../../LICENSES/CC-BY-4.0.txt). Herstellermaße
sind Referenzwerte; Hersteller-STEP/STL-Modelle und externe Fotos werden
nicht mitgeliefert. Die ursprünglichen Preview-Skripte benötigten
nicht enthaltene andere Renderer bzw. Herstellergeometrie und gehören
nicht zum reproduzierbaren CAD-Kern dieses Pakets.

## Lokal nachbilden

OpenSCAD 2021.01, z. B. aus dem Ordner `dual/v4` (neue Ausgabedatei):
```sh
openscad -o neues-gehaeuse.stl --export-format binstl -D 'part="body"' calcam_dual_case_v4.scad
```
Die Varianten `body`, `lid`, `dual_base` und `print_plate` sind
in den drei Dual-Quellen vorhanden. Die Platte hat absichtlich drei
getrennte Druckteile. Eine `assembly_preview` ist ein anschauliches
Modell, keine Druckdatei. Die Halter-Quellen dokumentieren ihre
`part`-Auswahl und die früheren `snap_bump`-Varianten im Quelltext.
Keine reale Kamera muss dazu verbunden sein.

Python 3.12 mit eigener virtueller Umgebung; benötigte Bibliotheken
sind in `modular/requirements.txt` festgehalten. Aus dem Ordner
`modular`:
```sh
python3 -m pip install -r requirements.txt
python3 create_jolight_v06_modular.py --out neuer-cad-ausgabeordner
```
Der V0.5-Generator hat denselben Aufruf. Der Ausgabeordner muss
noch nicht existieren; die fünf mitgelieferten V0.4-Referenzen werden
nur gelesen. STEP, STL und der geometrische Diagnosebericht entstehen
dort. Keine Druckerkommunikation, kein G-Code und keine Änderung
der vorhandenen CAD-Quellen.

## Tatsächliche Wiederholungsprüfung

[CAD_VERIFICATION.json](CAD_VERIFICATION.json) dokumentiert die frischen
40 OpenSCAD- und 19 CadQuery-STL-Ausgaben. Alle 59 waren geschlossen,
mit konsistenter Winding-Richtung und positivem Volumen. Die Anzahl
der Mesh-Komponenten entsprach jeweils dem alten STL; Extents lagen
innerhalb 0,1 mm und Volumen innerhalb 0,5 Prozent des alten Exports.
Das sind **summarische Geometrievergleiche**, keine exakte
Oberflächen-Gleichheit oder physische Freigabe. Die getrennten Körper
der historischen V0.1/V0.2-Teile bleiben ein Befund, keine
reparierte Konstruktion. 17 der 19 modularen STLs waren byteidentisch
mit den alten Ausgaben. Die anderen beiden hatten dieselben
summarischen Geometriemerkmale.

Die ursprünglichen CadQuery-Schnittmengenprüfungen zeigten an
den untersuchten virtuellen Haltungen null Überlappungsvolumen
von Bügel, Basis und Einsatz; V0.6 zusätzlich null Überschneidung
mit den vereinfachten OV3660-Hüllkörpern. Das prüft nicht
Rastkraft, Reibung, Schrauben, Flexkabel, Passung, Toleranzen,
Bauteiltemperatur oder das tatsächliche Kameragehäuse. Vor realem
Betrieb sind diese Nachweise erforderlich. Alle Messungen in
diesem Paket sind reine CAD-Prüfungen; Hardware blieb unverändert.
