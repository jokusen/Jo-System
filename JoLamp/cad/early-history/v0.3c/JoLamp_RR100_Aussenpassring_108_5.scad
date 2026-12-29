// JoLamp V0.3c - WECK RR100 Aussenpassring - reiner Passformtest
// Vom Benutzer gemessen: Glaswulst maximal D=107.5 mm, Hoehe 1.7 mm.
// Der Deckel wird nur aufgelegt, nicht eingerastet oder geklemmt.
$fn = 192;

glas_aussen_d = 107.5;
spiel_durchmesser = 1.0; // 0.5 mm radial pro Seite
kragen_innen_d = glas_aussen_d + spiel_durchmesser; // 108.5
ring_aussen_d = 115;
auflage_oeffnung_d = 99; // freie Mitte; druckbarer schmaler Test-Ring
auflage_dicke = 2.0;
kragen_tiefe = 2.2;

// Auf flacher Auflageseite drucken, vor dem Test umdrehen.
union() {
    // Auflageplatte, in welche der Glasrand von unten hineingeht.
    difference() {
        cylinder(d=ring_aussen_d, h=auflage_dicke);
        translate([0,0,-0.1]) cylinder(d=auflage_oeffnung_d, h=auflage_dicke+0.2);
    }
    // Aussenzentrierung; keine Klemm- oder Rastkontur.
    translate([0,0,auflage_dicke]) difference() {
        cylinder(d=ring_aussen_d, h=kragen_tiefe);
        translate([0,0,-0.1]) cylinder(d=kragen_innen_d, h=kragen_tiefe+0.2);
    }
}
