/* JoLamp V0.3b - Passring, WECK RR100 850 ml
   Auflegedeckel OHNE Klemmen / Verriegelung
   Nutzermaße: Glas-Innen-Ø 91 mm; äußerer Rand-Ø 107.5 mm
   Passung am Glas testen - nicht mit Gewalt aufsetzen
   Lizenz: CC0-1.0
*/
$fn=180;
center_d=90.5; // Auswahl: 90.2 / 90.5 / 90.8 mm
lid_d=114;
inner_hole_d=78;
flange_h=2.2;
collar_depth=3.0;
// Z=0 liegt beim Drucken auf dem Bett. Für Test UNBEDINGT umdrehen!
module ring(d_outer,d_inner,h){
    difference(){
        cylinder(d=d_outer,h=h);
        translate([0,0,-.2]) cylinder(d=d_inner,h=h+.4);
    }
}
union(){
  ring(lid_d,98,flange_h);                       // äußerer Auflagering
  ring(center_d,inner_hole_d,flange_h);          // innen liegende Auflage
  for(a=[0,90,180,270]) rotate([0,0,a])
      translate([37.8,-4,0]) cube([14,8,flange_h]); // 4 stabile Stege
  translate([0,0,flange_h-.2])
     ring(center_d,inner_hole_d,collar_depth+.2); // Zentrierkragen: im Test NACH UNTEN
}
