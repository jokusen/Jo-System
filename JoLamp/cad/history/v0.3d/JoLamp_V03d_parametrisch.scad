/*
  JoLamp V0.3d - Passprobe fuer WECK RR100 / 850 ml
  Copyright (c) 2026 - CC0 1.0, freie Nutzung

  Messungen des GLASES (vom Nutzer):
  - max. Glaswulst-Aussendurchmesser 107.5 mm
  - Glasoeffnung oben ca. 95 mm, tiefer konisch bis 91 mm
  - Rundwulst ca. 5 mm breit und 1.7 mm hoch
  - Glashoehe 147 mm

  Form der glasigen Rundwulst ist NICHT vollstaendig vermessen.
  Diese Nut ist eine naehrungsweise parabolische Rundkontur
  (KEIN exakt vermessenes Negativprofil).

  Druckstellung: flache Oberseite nach unten auf dem Druckbett,
  Zentrierschuerze/Nut zeigen im Druck nach OBEN.
  Bei Benutzung den Ring UMDREHEN.

  Nur lose aufliegende Passprobe. Keine Verriegelung.
*/

$fn = 192;

// Steuerbarer Profil-Parameter (zuerst 1.3 mm drucken)
nut_tiefe = 1.3;            // [1.0, 1.3, 1.6] mm
nut_breite = 4.8;           // mm (ungefaehre Rundwulstbreite 5 mm)
nut_mittradius = 50.7;     // mm, an mittlere Wulstzone angenaehert

// Geometrie aus dem bereits getesteten V0.3c-Aussenring
ring_aussen_d = 115.0;      // mm
zentrierung_innen_d = 108.5; // mm, war am Glas grundsaetzlich passend
zentrierung_tiefe = 2.2;   // mm, laeuft aussen um die Glaswulst

// Neu: Auflagering greift naeher an die oeffnungsseitige Rundwulst
ring_oeffnung_d = 95.2;    // mm, KEIN innerer Zentrierkragen
platte_dicke = 2.8;        // mm, Rest unter tiefster Nut >=1.2 mm
nut_stuetzpunkte = 48;
nut_kantenabsenkung = 0.08; // damit Nut in die Oberflaeche schneidet
eps = 0.05;

// Kontrolle: Auflageradius der Nut muss im Material liegen
nut_r_min = nut_mittradius - nut_breite/2;
nut_r_max = nut_mittradius + nut_breite/2;
assert(nut_r_min > ring_oeffnung_d/2 + 0.5,
       "Nut reicht zu nah an die Innenkante");
assert(nut_r_max < zentrierung_innen_d/2 - 0.6,
       "Nut reicht zu nah an die aeussere Zentrierung");
assert(nut_tiefe <= platte_dicke - 1.1,
       "Unter der Nut bleibt zu wenig Material");

// Der Kreisbogen ist eine sanfte, druckbare Naeherung an die Glaswulst.
// Das Profil wird in die Unterseite des spaeter umgedrehten Rings gefraest.
module rundwulst_nut() {
    rotate_extrude(convexity=10, $fn=192)
        polygon(points=concat(
            [[nut_r_min, platte_dicke+eps]],
            [for (i=[0:nut_stuetzpunkte])
                let(r=nut_r_min + nut_breite*i/nut_stuetzpunkte,
                    v=(r-nut_mittradius)/(nut_breite/2))
                [r, platte_dicke - nut_kantenabsenkung - (nut_tiefe-nut_kantenabsenkung)*(1-v*v)]
            ],
            [[nut_r_max, platte_dicke+eps]]
        ));
}

module passring() {
    difference() {
        union() {
            // Flache Deckelauflage
            difference() {
                cylinder(d=ring_aussen_d, h=platte_dicke);
                translate([0,0,-eps])
                    cylinder(d=ring_oeffnung_d, h=platte_dicke+2*eps);
            }
            // Bereits erprobte Aussenzentrierung; keine Klammern
            translate([0,0,platte_dicke-0.25])
                difference() {
                    cylinder(d=ring_aussen_d, h=zentrierung_tiefe+0.25);
                    translate([0,0,-eps])
                        cylinder(d=zentrierung_innen_d, h=zentrierung_tiefe+0.25+2*eps);
                }
        }
        rundwulst_nut();
    }
}

passring();
