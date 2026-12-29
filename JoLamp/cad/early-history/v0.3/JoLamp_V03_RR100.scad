/*
  JoLamp V0.3 – WECK RR100 850 ml – OpenSCAD (MIT)
  AUFGELEGTER Deckel: keine Schnapper, keine Klammern am Glas.
  Alle Maße in mm. Gemessene Werte vom 22.11.2026:
  Glas innen an Öffnung = 91; Glas Außenrand max = 107.5;
  Randwulst radial ca 5, Höhe ca 1.7; Glashöhe = 147.

  Druckteile: passring, lid_base, centering_ring, tech_cover,
              led_core, diffuser. part="assembly" ist nur Vorschau.

  Vor dem langen Druck PASSRING drucken und AUFLEGEN, nicht aufdrücken.
  Zur Sicherheit 3D-Druck-Spaltmaße und Glasform in echt prüfen.
*/

part = "assembly"; // passring|lid_base|centering_ring|tech_cover|led_core|diffuser|assembly
$fn=128;

// ---- gemessen / Passung ----------------------------------------------
jar_opening_d = 91;
jar_outer_lip_d = 107.5;
jar_height = 147;
ring_clearance_diametral = 1.5; // 89.5 mm Zentrierring bei Ø 91
centering_d = jar_opening_d-ring_clearance_diametral;

// ---- Auflagedeckel / obere Elektronikkammer ---------------------------
lid_d = 114;
lid_floor_t = 3.0;
tech_wall_h = 35;
tech_wall_t = 3.0;
tech_wall_outer_d = 112;
tech_wall_inner_d = tech_wall_outer_d-2*tech_wall_t;

// Zentrierring wird separat verschraubt: gute Drucklage ohne Support
ring_inside_d = 78;
ring_depth = 3;
ring_mount_bolt_circle_r = 40.2;
ring_holes_d = 3.4; // M3 Spiel
ring_nut_corners_d = 6.5; // M3 Mutter als Sechseck (Prüfpassung)
ring_nut_depth = 2.5;

// ---- LED-Kern / separater Diffusor ------------------------------------
core_corner_d = 54;           // Außendurchmesser über sechseckige Ecken
core_height = 100;
core_wall_t = 2.6;
core_cap_t = 5;
core_mount_x = 15;            // zwei M3-Schrauben x = +/-15
core_wire_d = 10;
diffuser_inner_d = 72;
diffuser_wall_t = 1.2;
diffuser_height = 104;
diffuser_lip_d = diffuser_inner_d-0.6;
diffuser_lip_h = 5;

// ---- kleine Hilfsmodule ----------------------------------------------
module hexagon(d,h) { cylinder(d=d,h=h,$fn=6); }
module m3_holes_ring(h) {
  for (a=[30,150,270])
    translate([ring_mount_bolt_circle_r*cos(a),ring_mount_bolt_circle_r*sin(a),-0.2])
      cylinder(d=ring_holes_d,h=h+0.4,$fn=28);
}

// Ring für reinen Passversuch: flach auf der großen Platte drucken,
// danach mit kleinem Innenring nach unten auf das Glas auflegen.
module passring() {
  // Materialarmer Passversuch: zwei Kreisringe, verbunden durch vier
  // radiale Stege. Flach drucken und zum Test mit innerem Kragen nach unten.
  union() {
    difference() {
      cylinder(d=lid_d,h=2.2);
      translate([0,0,-0.1]) cylinder(d=98,h=2.4);
    }
    difference() {
      cylinder(d=centering_d,h=2.2);
      translate([0,0,-0.1]) cylinder(d=ring_inside_d,h=2.4);
    }
    for (a=[0,90,180,270])
      rotate([0,0,a]) translate([38,-3,0]) cube([14,6,2.2]);
    translate([0,0,2.0])
      difference() {
        cylinder(d=centering_d,h=ring_depth+0.2);
        translate([0,0,-0.1]) cylinder(d=ring_inside_d,h=ring_depth+0.4);
      }
  }
}

// Unterteil der Technikkammer: trägt den Kern via zwei M3-Schrauben,
// Zentrierring via drei M3-Schrauben. Bei Druckunterseite flach auflegen.
module lid_base() {
  difference() {
    union() {
      cylinder(d=lid_d,h=lid_floor_t);
      translate([0,0,lid_floor_t])
        difference() {
          cylinder(d=tech_wall_outer_d,h=tech_wall_h);
          translate([0,0,-0.1]) cylinder(d=tech_wall_inner_d,h=tech_wall_h+0.2);
        }
    }
    // 3x Schraubloch zur Befestigung des unterseitigen Zentrierrings
    m3_holes_ring(lid_floor_t);
    // 2x Schraubloch für hängenden Kern
    for(x=[-core_mount_x,core_mount_x])
      translate([x,0,-0.2]) cylinder(d=3.4,h=lid_floor_t+0.4,$fn=28);
    // Kabeldurchlass in der Mitte; Entgratung/Kantenschutz vorsehen
    translate([0,0,-0.2]) cylinder(d=core_wire_d,h=lid_floor_t+0.4);
    // Belüftung am oberen Ende der Kammer; nicht spritzwasserfest!
    for(a=[0,180])
      rotate([0,0,a])
        translate([tech_wall_outer_d/2-1.5,-8,lid_floor_t+tech_wall_h-9])
          cube([4,16,5]);
  }
}

// Zentrierring mit zusätzlicher Diffusor-Führung.
// Nach dem Druck umdrehen: die 3-mm-Ringseite wird an die Deckelunterseite
// geschraubt und der schmalere Ring zeigt nach unten in den Diffusor.
module centering_ring() {
  // Ring als druckbare, zusammenhängende Einheit: flache ringförmige
  // Grundfläche, darauf der Zentrierkragen und die schmalere Diffusorlippe.
  // Montage mit der flachen Seite am Deckel, Kranze zeigen nach unten.
  difference() {
    union() {
      difference() {
        cylinder(d=centering_d,h=1.5);
        translate([0,0,-0.1]) cylinder(d=66,h=1.7);
      }
      translate([0,0,1.3])
        difference() {
          cylinder(d=centering_d,h=ring_depth-1.3);
          translate([0,0,-0.1]) cylinder(d=ring_inside_d,h=ring_depth-1.1);
        }
      translate([0,0,1.3])
        difference() {
          cylinder(d=diffuser_lip_d,h=diffuser_lip_h+0.7);
          translate([0,0,-0.1]) cylinder(d=66,h=diffuser_lip_h+0.9);
        }
    }
    m3_holes_ring(ring_depth);
    // M3 Muttern liegen an der unteren, später sichtbaren Seite.
    // Der Ring ist nur ein Zentrierteil, kein belastbarer Verschluss.
    for(a=[30,150,270])
      translate([ring_mount_bolt_circle_r*cos(a),ring_mount_bolt_circle_r*sin(a),ring_depth-ring_nut_depth])
        cylinder(d=ring_nut_corners_d,h=ring_nut_depth+0.1,$fn=6);
  }
}

// Lose obere Abdeckung der Technikkammer. Auflagefläche flach auf Bett
// drucken, dann umdrehen. Bei späterem Akkuaufbau fixieren/sichern.
module tech_cover() {
  cover_index_d = tech_wall_inner_d-0.9;
  difference() {
    union() {
      cylinder(d=lid_d,h=3);
      translate([0,0,3])
        difference() {
          cylinder(d=cover_index_d,h=3);
          translate([0,0,-0.1]) cylinder(d=cover_index_d-6,h=3.2);
        }
    }
    // Luftöffnungen, keine Wasserdichtheit
    for(a=[0:45:315])
      translate([37*cos(a),37*sin(a),-0.1]) cylinder(d=5,h=3.3,$fn=30);
  }
}

// Hex-Kern: lokale Z=0 ist Montagefläche (beim Druck auf dem Bett),
// für die Montage wird er umgedreht. Innere M3-Muttern können durch
// das offene, untere Ende eingesetzt werden.
module led_core() {
  difference() {
    union() {
      hexagon(core_corner_d,core_cap_t);
      translate([0,0,core_cap_t])
        difference() {
          hexagon(core_corner_d,core_height-core_cap_t);
          translate([0,0,-0.1]) hexagon(core_corner_d-2*core_wall_t,core_height-core_cap_t+0.2);
        }
    }
    translate([0,0,-0.2]) cylinder(d=core_wire_d,h=core_cap_t+0.4);
    for(x=[-core_mount_x,core_mount_x]) {
      translate([x,0,-0.2]) cylinder(d=3.4,h=core_cap_t+0.4,$fn=30);
      translate([x,0,core_cap_t-2.5]) cylinder(d=6.5,h=2.7,$fn=6);
    }
    // sechs kleine Kabel-Austritte am freien Ende
    for(a=[0:60:300])
      rotate([0,0,a+30])
        translate([core_corner_d/2*cos(30)-3.0,-3,core_height-9]) cube([8,6,10]);
  }
}

module diffuser() {
  difference() {
    cylinder(d=diffuser_inner_d+2*diffuser_wall_t,h=diffuser_height);
    translate([0,0,-0.2]) cylinder(d=diffuser_inner_d,h=diffuser_height+0.4);
  }
}

module assembly() {
  color("#5E6E73") lid_base();
  color("#8596A1") rotate([180,0,0]) centering_ring();
  // bei der Darstellung wird der Ring als separates Teil unter dem Deckel gezeigt
  color("#D6A148") rotate([180,0,0]) led_core();
  color("#BEDDDD",0.45) translate([0,0,-3]) rotate([180,0,0]) diffuser();
  color("#83999F",0.65) translate([0,0,lid_floor_t+tech_wall_h+3]) rotate([180,0,0]) tech_cover();
}

if(part=="passring") passring();
else if(part=="lid_base") lid_base();
else if(part=="centering_ring") centering_ring();
else if(part=="tech_cover") tech_cover();
else if(part=="led_core") led_core();
else if(part=="diffuser") diffuser();
else if(part=="assembly") assembly();
else echo("Unbekanntes Teil");
