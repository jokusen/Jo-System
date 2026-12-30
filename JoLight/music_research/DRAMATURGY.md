<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoLight / JoLamp – virtueller Dramaturgievergleich

Der ursprüngliche gemeinsame JoLight-/MusicFire-Versuch vom
12. Dezember ist jetzt reproduzierbar mit den vorhandenen öffentlichen
Zeitstruktur-, Brain-, Energie-only-Rhythmus-, NullOutput- und
V0.1-MusicFire-Bausteinen. Der aktuelle produktive Brain und
die Ausgangsfreigaben bleiben vollständig unverändert.

```sh
python3 -B -m JoLight.music_research.dramaturgy_preview --synthetic
```

Der ursprüngliche virtuelle Blackout-/Release-/Restart-Versuch
bei Tick 999/1024/1049 wird hier mit 1.300 künstlichen 20-ms-
Merkmalsbeobachtungen durchgeführt. Keine Musik, keine PCM-
oder Audiodatei und kein Mikrofon. Beide isolierten Brains und
Engines benutzen ausschließlich künstliche Fixtures im
`NullOutput`. Der Kandidat erhält den optionalen
[zeitbasierten Strukturtracker](../TIMED_STRUCTURE.md);
die Basis behält ihren bisherigen Tracker. Die gleiche
frische Energiebeobachtung gelangt in beide; alte Beats,
manipulierte Abschnittsmarken und ungeprüfte Rhythmus-
/Taktfreigaben werden nicht übernommen.

Optional kann der Versuch eine ausdrücklich ausgewählte lokale
Kopie eines **vollständig abgeschlossenen** Dateisitzungsberichts
lesen, der mit `--include-features` erzeugt wurde
([Dateiversuch](SESSION.md)). Bis zu 4.650 aufsteigende frische
20-ms-Merkmalsbeobachtungen, keine Interpretation unbekannter
oder übersprungener Zeitpunkte; eine defekte Quelle wird vor
dem Preview abgewiesen. Die Datei enthält möglicherweise
private Merkmale und darf nicht öffentlich hochgeladen werden.

```sh
python3 -B -m JoLight.music_research.dramaturgy_preview \
  --session-report eigene-sitzung.json \
  --blackout 999 --release 1024 --restart 1049
```

Alle drei Tick-Indizes müssen gemeinsam gewählt, streng aufsteigend
und innerhalb der ausgewählten Kopie liegen. Ohne Indizes findet bei
einer externen Kopie kein künstlicher Zwischenblackout statt
(der Schluss wird immer dunkel geprüft). Bei synthetischer
Ausführung gelten standardmäßig die ursprünglichen Indizes.

## Gruppenvorschau und Nachweis

`JoLamp.hybrid.preview_frames` übernimmt den ursprünglichen
V0.1-Rahmenzusammenbau für reservierte Universen und 179-Kanal-
Kommandos. Die zwei künstlichen JoLamp-Gruppen an 1 und 180
werden in einem 512-Kanal-Array zusammengesetzt und der vorhandene
ArtDmx-Codec encodiert/dekodiert die Bytes nur im Speicher.
Überlappungen, nicht reservierte Universen, ungültige Modus-/
Dimmerwerte und Teiluniversen mit fehlendem Rampenkommando
werden abgelehnt. Eine vollständig fehlende Rampenantwort
erzeugt **kein** scheinbares normales Nullkommando. Bei
Blackout/Stop werden ausdrücklich beide Gruppen im Dark-Modus
als reine Bytevorschau geprüft. Keine Netzwerkschnittstelle
oder realer Sender wird konstruiert.

Tatsächlicher synthetischer Lauf am 30.12.2026:

- 1.300 Ticks, 1.250 freigegebene **virtuelle** Energie-only-
  Ticks, 50 dunkle Ticks. Ein Blackout, Release bleibt gestoppt,
  genau ein expliziter Neustart, abschließend beide virtuellen
  Engines und Gruppen dunkel.
- Legacy und Kandidat unterscheiden sich in 944 virtuellen
  Showframes; in 752 der 1.246 vergleichbaren Gruppenvorschauen
  unterscheiden sich die V0.1-Kommandos. Die jeweils vier
  anfänglich fehlenden Rampenkommandos bleiben als fehlend
  sichtbar. Keine unzulässigen Accent-/Strobe- oder Hazerwerte.
- Ausgabe enthält getrennte Abschnittszeiten und Übergänge
  sowie die Zähler, keine rohen Musikaufnahmen, tatsächlichen
  Geräteprofile, realen DMX-Frames oder ArtNet-Pakete.

Die unterschiedlichen Frames sind **kein Nachweis besserer
Musikalität, physischer Helligkeit oder tatsächlicher
Lampensicherheit**; sie zeigen nur, dass die beiden
Strukturvarianten die virtuelle bestehende Kette tatsächlich
beeinflussen. Reale Show-/Hardwareabnahme und live
freigegebene Regelung bleiben gesondert notwendig.
Die [Originalquellen](DRAMATURGY_ORIGINS.json) sind per SHA-256
zugeordnet. Eigene Software und Tests EUPL-1.2,
Anleitung CC-BY-SA-4.0. Vorherige Rechte bleiben unverändert.
