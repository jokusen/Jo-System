// JoLamp V0.4 – ausschließlich mechanischer Prototyp
// Maße in mm. CC0 1.0. Glaspassung ist IMPORT der am Glas bestätigten STL V0.3d.
// Bei geänderter Referenzdatei: CAD im selben Ordner lassen.
// Auswahl: "deckel", "haube", "haubendeckel", "ledtraeger", "diffusor", "montage"
part = "deckel";
$fn=96;

lid_d = 115;
plate_z = 5;
plate_h = 3.2;
housing_d = 87;
housing_wall = 2.4;
housing_h = 32;
core_h = 100;
core_outer_d = 54; // Eckenmaß Hexagon, keine Glas-Kollision erwartet, real prüfen
led_channel_w = 11;
led_channel_depth = 0.9;
diffuser_outer_d = 72;
diffuser_wall = 1.6;
diffuser_h = 104;

// Deckel: Oberseite des Passrings bei z=5, Oberplatte steht darüber.
module deckel(){
  difference(){
    union(){
      // ERPROBTE Glasauflage geometrisch unverändert
      import("Referenz_Passring_V03d_erprobt.stl", convexity=10);
      // vollständig überlappende Platte für zusammenhängenden Körper
      translate([0,0,4.65]) cylinder(d=lid_d,h=plate_h+0.35);
      // kleiner Bund oben zur Haubenpositionierung
      translate([0,0,plate_z+plate_h-0.1])
        difference(){ cylinder(d=housing_d-0.7,h=2.5); cylinder(d=housing_d-5.2,h=2.7); }
    }
    // Zentrale Kabeldurchführung; Montagebohrungen des LED-Trägers
    translate([0,0,4.5]) cylinder(d=14,h=9);
    for(a=[0:120:359]) rotate([0,0,a]) translate([17,0,4.5]) cylinder(d=3.3,h=9);
    // Verschraubung des separat demontierbaren Diffusors (M3)
    for(a=[30:120:359]) rotate([0,0,a]) translate([33,0,4.5]) cylinder(d=3.3,h=5);
    // Befestigung der Technikhaube: 3 Durchgangslöcher, ohne Gewinde
    for(a=[60:120:359]) rotate([0,0,a]) translate([40.1,0,4.5]) cylinder(d=3.2,h=8);
  }
}

// Gehäuse ist separater Ring ohne Bodenkontakt; Platzhalter für Elektrokomponenten
module haube(){
  difference(){
    union(){
      difference(){cylinder(d=housing_d,h=housing_h); translate([0,0,-0.1]) cylinder(d=housing_d-2*housing_wall,h=housing_h+0.2);}
      // 3 äußere Laschen nahe Fuß, verschraubbar an Deckel
      for(a=[60:120:359]) rotate([0,0,a]) translate([40.1,0,2.8]) cylinder(d=7,h=5.5,center=true);
    }
    for(a=[60:120:359]) rotate([0,0,a]) translate([40.1,0,-0.2]) cylinder(d=3.2,h=8);
    // Lüftungsöffnungen unter der Haubenoberkante
    for(a=[0:45:315]) rotate([0,0,a]) translate([housing_d/2-1,0,housing_h-7])
      rotate([0,90,0]) cylinder(d=3,h=6,center=true,$fn=20);
  }
}
module haubendeckel(){
  difference(){
    union(){cylinder(d=housing_d+1,h=2.6); translate([0,0,2.5]) cylinder(d=housing_d-2*housing_wall-0.7,h=2);}
    // Rand zum Herausheben; Aussparungen für Elektronik erst nach Auswahl konstruieren
  }
}

// Der Träger ist ein eigenes Teil, hängt mit 3 M3 Schrauben unter dem Deckel.
// Zum Drucken mit oberem Flansch auf dem Bett nach Slicer-Ausrichtung prüfen.
module ledtraeger(){
  difference(){
    union(){
      cylinder(d=43,h=4);
      translate([0,0,3.8]) cylinder(d=core_outer_d,h=core_h,$fn=6);
    }
    // Kabelkanal, reduziert Gewicht und schafft Lötzugang
    translate([0,0,-0.1]) cylinder(d=20,h=core_h+4.5);
    // Montageschrauben im Flansch
    for(a=[0:120:359]) rotate([0,0,a]) translate([17,0,-0.1]) cylinder(d=3.3,h=4.3);
    // 6 Streifenführungen, je 11 mm breit und knapp 1 mm tief
    for(a=[0:60:359]) rotate([0,0,a+30])
      translate([core_outer_d*cos(30)/2-led_channel_depth/2,0,3.8+core_h/2])
        cube([2.5,led_channel_w,core_h-4],center=true);
  }
}
module diffusor(){
  // Einfache steckbare, offene Diffusorhülse, keine Rastung oder Gewinde
  difference(){
    union(){
      difference(){
        cylinder(d=diffuser_outer_d,h=diffuser_h);
        translate([0,0,-0.2]) cylinder(d=diffuser_outer_d-2*diffuser_wall,h=diffuser_h+0.4);
      }
      // 3 Laschen am oberen Hülsenende zur Verschraubung im Deckel
      for(a=[30:120:359]) rotate([0,0,a]) translate([33,0,diffuser_h-3]) cylinder(d=9,h=3);
    }
    for(a=[30:120:359]) rotate([0,0,a]) translate([33,0,diffuser_h-3.2]) cylinder(d=3.3,h=3.5);
  }
}

if(part=="deckel") deckel();
else if(part=="haube") haube();
else if(part=="haubendeckel") haubendeckel();
else if(part=="ledtraeger") ledtraeger();
else if(part=="diffusor") diffusor();
else if(part=="montage"){
  color("#333333") deckel();
  color("#444444") translate([0,0,plate_z+plate_h]) haube();
  color("#666666") translate([0,0,plate_z+plate_h+housing_h]) haubendeckel();
  color("#D9A34D") translate([0,0,4.5]) rotate([180,0,0]) ledtraeger();
  color("#E9E5D5",0.4) translate([0,0,4.65-diffuser_h]) diffusor();
}
