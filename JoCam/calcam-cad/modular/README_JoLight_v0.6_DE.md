# Historischer Entwurf – keine Montagefreigabe

Dieser archivierte Stand ist kein geprüfter Last- oder Sicherheitsnachweis. Nicht über Personen oder über Kopf einsetzen. Alte STL-/3MF-/Bild-Dateinamen bezeichnen die damalige Ausgabe, nicht zusätzliche Dateien in diesem Repository. Siehe den aktuellen Prüfbericht im übergeordneten Ordner.

# JoLight Kamerahalter v0.6 - modularer, gepruefter Prototyp

Stand: 29.08.2026  
Lizenz: CC0 / Public Domain  
Status: CAD-geprueft. JCI-1-Verbindung und Modulschutz muessen vor einer Ueberkopfmontage real gedruckt und geprueft werden.

## Was v0.6 gegenueber v0.5 verbessert

- Die Lage des Kameramoduls wurde mit dem offiziellen Seeed-STEP-Modell neu bestimmt. Die Linse sitzt bei Y = +6,95 mm; das Flexkabel laeuft nach hinten (-Y).
- Der Modulschutz ist deshalb jetzt hinten offen. Das Flexkabel wird weder gefaltet noch als Halterung benutzt.
- Zwei positive Rastnuten halten den abnehmbaren Schutz. Die gepruefte innere FIRM-Passung 0,55 mm bleibt unveraendert.
- Die flache JCI-1-Basis ist 35,0 mm breit. Im 37,5-mm-Buegel bleiben 1,25 mm Spiel je Seite.
- Die drei M3-Bohrungen und Mutterntaschen liegen nicht mehr am Rand. Die kleinste geschlossene Wand ist 0,359 mm.
- Die optische Oeffnung wurde auf 12,0 x 12,0 mm vergroessert und die geschlossene Deckplatte durch einen luftigen Rahmen ersetzt.
- Die riskante Variante mit 0,0 mm Abstand wurde entfernt. Enthalten sind nur SAFE 1,0 mm und NOMINAL 0,5 mm.
- Eine universelle JCI-1-Kameraplatte bleibt als Ausgangspunkt fuer spaetere Kamera-Upgrades enthalten.

## Enthaltene Druckteile

| Teil | Datei | Zweck |
|---|---|---|
| JCI-1-Neigebasis | `JoLight_JCI1_tilt_base_v0.6.stl` | bleibt dauerhaft am Buegel |
| XIAO-Einsatz | `JoLight_XIAO_insert_v0.6_FIRM_0.55.stl` | austauschbarer, praktisch bestaetigter Platinenhalter |
| Modulschutz SAFE | `JoLight_OV3660_module_guard_v0.6_SAFE_1.0.stl` | zuerst drucken; 1,0 mm rechnerischer Abstand |
| Modulschutz NOMINAL | `JoLight_OV3660_module_guard_v0.6_NOMINAL_0.5.stl` | nur verwenden, wenn SAFE zu locker ist |
| Universalplatte | `JoLight_JCI1_universal_camera_plate_v0.6.stl` | Basis fuer spaetere Kameramodule |
| Montageschiene | `JoLight_rail_v0.6_COMPATIBLE.stl` | unveraendert kompatibel zu v0.4 |
| Neigebuegel/Schlitten | `JoLight_yoke_slider_v0.6_COMPATIBLE.stl` | unveraendert kompatibel zu v0.4 |
| Antennenclip | `JoLight_antenna_clip_v0.6_COMPATIBLE.stl` | U.FL-Kabel locker und knickfrei fuehren |
| FIRM-Test | `JoLight_retention_test_v0.6_FIRM_0.55.stl` | kleiner Passungstest vor dem Enddruck |

Zu den STL-Dateien liegen fuer die neu konstruierten Teile auch STEP-Dateien bei.

## Schrauben und Kleinteile

- 1 x M4 x 60 als Neigeachse
- 2 x M4-Unterlegscheibe, jeweils aussen am Buegel
- 1 x M4-Nyloc-Mutter
- 1 x M4 x 20 plus M4-Mutter fuer die Schlittenklemmung
- 4 x 4 x 25 mm Senkkopfschraube fuer 25-mm-OSB; keine 35-mm-Schrauben verwenden
- 3 x M3 x 8 plus 3 x M3-Mutter fuer XIAO-Einsatz und JCI-1-Basis
- optional 4 sehr kleine 0,5-mm-EVA- oder TPU-Pads fuer die SAFE-Anschlaege

## Empfohlener Druck

- Material: PETG; fuer reine Passungsproben ist PLA moeglich
- Duese 0,4 mm, Schichthoehe 0,20 mm
- 4 Perimeter, 5 obere/untere Schichten, 30-40 % Gyroid
- JCI-Basis, XIAO-Einsatz und Universalplatte mit der flachen Unterseite aufs Bett
- Modulschutz mit dem blauen Rahmen flach auf dem Bett bzw. kopfueber drucken; Rastarme nicht mit Stuetzmaterial fuellen
- Erst den FIRM-Test und den SAFE-Modulschutz drucken. NOMINAL nur bei nachweislich zu grossem Spiel verwenden.

## Zusammenbau

1. Strom und USB trennen. Kamera, Flexkabel und U.FL niemals unter Spannung mechanisch bearbeiten.
2. Drei M3-Muttern von unten in die JCI-1-Basis einsetzen.
3. Den XIAO-Einsatz von oben in die Basis setzen. Der einzelne hintere M3-Punkt macht die Richtung eindeutig.
4. Den Einsatz mit drei M3 x 8 befestigen. Nur handfest anziehen; Kunststoff nicht verformen.
5. XIAO-Platine mit USB-C nach vorne und der Linse nach oben in die bestaetigte FIRM-Passung einsetzen. Nur an den Platinenkanten druecken.
6. Das Kameramodul flach positionieren. Es darf nicht am Flexkabel haengen. Das Flexkabel laeuft frei nach hinten durch die offene Seite.
7. Zuerst den SAFE-Modulschutz senkrecht aufsetzen, bis beide seitlichen Rastnasen in den Nuten einrasten. Die vier Anschlaege duerfen das Modul ohne weiche Pads nicht beruehren.
8. Optional je ein 0,5-mm-Weichpad an die vier SAFE-Anschlaege kleben. Dadurch bleibt ungefaehr 0,5 mm wirksames Spiel. Keine 0,5-mm-Pads mit NOMINAL kombinieren.
9. Basis zwischen die Buegelarme setzen. M4 x 60 mit je einer Scheibe aussen durchstecken und mit der Nyloc so sichern, dass die Neigung noch einstellbar bleibt.
10. Antennenkabel locker und knickfrei in den Clip legen. Erst nach Sicht-, Zug- und Schuettelpruefung elektrisch anschliessen.

## Ausrichtung

- Tatsaechliche Linsenmitte: X = 400 / Y = 60 / Z = 650 mm
- Zielpunkt Rueckwandmitte: X = 400 / Y = 800 / Z = 350 mm
- Optische Achse: etwa 22,1 Grad nach unten
- Keine automatische Kamerabewegung und keinen Digitalzoom verwenden.

## Kamera spaeter upgraden

Die Schiene, der Neigebuegel und die JCI-1-Basis bleiben montiert. Fuer ein anderes Kameramodul wird nur ein neuer JCI-1-Einsatz beziehungsweise eine neue Halteplatte konstruiert. Die enthaltene Universalplatte besitzt Langloecher fuer erste Versuche. Der blaue Modulschutz ist auf die aktuelle Seeed-Kameraplatine abgestimmt und muss bei abweichenden Abmessungen ersetzt werden.

Seeed beschreibt das Kameramodul als austauschbar und stellt offene 3D-Daten bereit:

- https://wiki.seeedstudio.com/xiao_esp32s3_camera_usage/
- https://wiki.seeedstudio.com/SeeedStudio_XIAO_Series_Introduction/

## CAD-Pruefung

- alle 9 STL-Dateien: wasserdicht, jeweils genau ein Koerper
- Basis/Einsatz: 0,0 mm3 Ueberschneidung
- Buegel gegen Basis/Einsatz bei -10 Grad, 0 Grad und 22,1 Grad: jeweils 0,0 mm3 Ueberschneidung
- offizielles Kameramodell gegen SAFE und NOMINAL: Platine 0,0 mm3, Linsenvolumen 0,0 mm3 Ueberschneidung
- USB-C-Korridor: 14,0 mm
- optische Oeffnung: 12,0 x 12,0 mm

Diese CAD-Pruefung ersetzt keinen realen Probedruck. Vor einer dauerhaften Ueberkopfmontage muss der erste Druck mindestens 24 Stunden montiert bleiben und anschliessend erneut auf Rastung, Risse, Verzug und Kabelkontakt geprueft werden.
