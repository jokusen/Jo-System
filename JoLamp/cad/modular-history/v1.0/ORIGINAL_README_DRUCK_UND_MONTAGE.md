# JoLamp – modularer Drucksatz V1 (Prototyp)

## Zweck

Ein **dauerhaft wiederverwendbarer sechseckiger LED-Zylinder** plus zwei voneinander **unabhängig verschraubte** Baugruppen: ein flacher Deckel-/Ringadapter und ein auswechselbarer Universal-Platinenträger für den gegenwärtigen Lochrasteraufbau.

Die verifizierte WECK-RR100-Rundwulst-Geometrie aus der früheren **V0.3d** wird **nicht nachgebaut oder verändert**. Der neue `deck_adapter.stl` ist lediglich eine **flache Auflageplatte** für den bereits vorhandenen, passend gedruckten Ring. **Die beiden Teile besitzen noch keine formschlüssige Verriegelung.** Nur für standfeste Tests auf einer ebenen Fläche. Vor dem Einbau Passung, Kippfestigkeit und Rutschsicherung prüfen; nicht an dieser Platte tragen oder aufhängen.

## Druckdateien

- `led_zylinder.stl`: 6 glatte Außenflächen für LED-Streifen, wiederverwendbares Basisteil, 98 mm aktiver Körper + 4 mm Montageflansch. Außen sechseckig 52 mm über Flächen, maximale Ausdehnung am oberen Flansch 67 mm; zentrale Öffnung für späteres Akku-Einsatzmodul.
- `deck_adapter.stl`: Ø 122 mm, 4 mm Basis, 4 Befestigungssäulen je 9 mm für die auswechselbare Platinenebene.
- `platinenhalter.stl`: 92 × 68 × 7,2 mm einschließlich 4-mm-Auflagepunkten. Ausgelegt als **universeller, nicht maßgenauer** Lochraster-Träger mit Schraub- und Kabelbindermöglichkeiten. Keine Befestigungspunkte der realen Platine aus den Fotos als nachgemessen ausgegeben.
- `akku_dummy.stl`: **optional** – nur ein mechanischer Platzhalter für künftige Akku-Kassetten. Kein geeigneter Akkuhalter, nicht mit realem LiPo verwenden.
- `JoLamp_Modular_V1.scad`: parametrisierbarer OpenSCAD-Quelltext; oben `part` ändern, um Bauteile einzeln zu exportieren.

## Standardisierte, getrennte Schnittstellen

- LED-Zylinder: **4× M3**, 36 × 36 mm quadratischer Lochabstand.
- Wechselträger: **4× M3**, 76 × 48 mm rechteckiger Lochabstand.
- Deshalb kann die Platinenaufnahme gewechselt werden, während der **Zylinder separat am Adapter verschraubt bleibt**.
- LED-Streifen vorerst mit geeigneten rückstandslösbaren Klebestreifen/Kapton auf Außenflächen befestigen. Darauf achten, dass die Streifen keine elektronischen Kontakte gegen Metall/Kupfer kurzschließen. Keine Befestigung direkt mit heißen Klebepunkten auf dem LiPo.
- Ein künftiger 1S-LiPo könnte in eine neue, gegen Druck und Wärme geschützte Kassette im Inneren passen. Die genaue Akkudimension wird *erst nach Auswahl der Zelle* festgelegt.

## Druckparameter

| Bauteil | Orientierung | Layer | Wände | Material | Supports |
|---|---|---|---|---|---|
| Zylinder | offen auf der Unterkante, Flansch nach oben | 0,20 mm | 3–4 | PETG empfohlen | normalerweise nein |
| Deckadapter | flache Unterseite auf Druckbett | 0,20 mm | 4 | PETG empfohlen | nein |
| Platinenträger | flache Unterseite auf Druckbett | 0,20 mm | 4 | PETG empfohlen | nein |
| Akku-Dummy (optional) | flache große Seite auf Bett | 0,20 mm | 3 | PETG/PLA | ggf. prüfen |

Für den ersten Innenraum-Test geht auch PLA, für wärmere Technikhaube und künftigen Gartenbetrieb lieber PETG. Bei PETG Brücken, Bohrungen und Überhängen nach Druck prüfen. M3-Bohrungen nominal 3,4 mm; bei Bedarf leicht nacharbeiten.

## Benötigte Befestigungsmittel (Vorschlag)

- Zylinder an Adapter: 4× M3×12–16 mm, 4× M3-Mutter (je nach Schraubenkopf und Unterlegscheibe)
- Platinenhalter an Adapter: 4× M3×20 mm, 4× M3-Mutter
- Unterlegscheiben empfohlen, Kabelbinder oder kleine M2-Nylonschrauben zur Lochrasterbefestigung.

### Aufbau (spannungsfrei)

1. Alten V0.3d-Passring auf dem Glas testen; neue Adapterplatte **nur auflegen** und sicherstellen, dass sie vollflächig aufliegt. Wenn sie kippelt oder leicht rutscht, nicht mit Technik belasten. Bei Bedarf weiche rutschhemmende, nicht permanent geklebte Auflagen verwenden.
2. Adapterplatte separat auf den umgedrehten LED-Zylinder setzen, die vier inneren M3-Schrauben durch die Löcher stecken und unter dem Flansch mit Muttern befestigen.
3. Platinenträger mit vier **anderen** M3-Schrauben an den vier äußeren Abstandssäulen der Adapterplatte befestigen; dadurch ist er austauschbar, ohne die vier Zylinderschrauben zu lösen.
4. Lochrasterplatine mit isolierenden Abstandshaltern und kleinen Schrauben/Kabelbindern sichern. USB-C-Buchse und die 3-polige Klemme müssen zugänglich bleiben. Bauteile nicht unter Zug verspannen.
5. LED-Streifen außen auf dem Zylinder befestigen, Kabel durch die zentrale Öffnung nach oben führen. Leitungsspiel und Zugentlastung vorsehen.
6. Den kompletten Aufbau **erst nach mechanischem Gleichgewichtstest** auf den Ring stellen. Akku-, Netzteil- und Leitungstechnik zunächst außerhalb/ohne Spannung testen.

## Noch nicht final / Abnahme

1. Durch Fotos lassen sich die genauen **Außenmaße der Lochrasterplatine** nicht zuverlässig bestimmen. Der Universalträger ist absichtlich größer. Erst mit Messschieber prüfen, bevor endgültig verschraubt wird.
2. Flache Oberseite des vorhandenen gedruckten V0.3d-Rings und seine tatsächliche Auflagefläche fehlen als CAD-Referenz. Der neue Adapter ist daher **keine bestätigte Passung zum Ring** und ersetzt ihn nicht. Ein verschraubter oder verriegelter Ringadapter kann später auf Basis der echten Ring-STL entstehen.
3. Zylinder und Ladetechnik haben noch **keine** für Akkubetrieb oder Wasserschutz nachgewiesene Wärme-/Brandschutz- oder Dichtungsauslegung.
4. 5-V-Versorgung, Datenleitung und Absicherung vor dem elektrischen Betrieb nach Schaltplan/Messung prüfen.
5. LED-Klebestreifen müssen ausreichend von einem späteren Akku thermisch entkoppelt werden; die 40-mm-Deckelöffnung ist **kein** fertiger Lüftungs-/LiPo-Einbaunachweis.

## Drucktest-Check

- [ ] Zylinder passt bequem durch kleinsten Glasinnendurchmesser von 91 mm (max. Flansch Ø67 mm).
- [ ] Auf dem Glasboden bleiben mit 147-mm-Glashöhe voraussichtlich rund 30–40 mm Luft; tatsächlich montiert nachmessen.
- [ ] Zylinder- und Trägerschrauben greifen unabhängig.
- [ ] Kein Kontakt zwischen Leiterplattenlötseite und Druckteil ohne isolierende Abstandshalter.
- [ ] Adapterplatte sitzt auf dem getesteten Ring ohne Kippeln und ohne Schieben.
