// JoLamp V1.6 – parametrischer Unterbau, Entwurf 2026-12-05
// Maße in mm. Bestehender Glasadapter und oberes Elektronikgehäuse NICHT enthalten.
// Montage: Bodenring mit Zapfen in den Zylinder stecken; obere Anbindung offen.
// SPDX-License-Identifier: CC0-1.0
part = "preview"; // [preview,tube,bottom,test_tube]
$fn = 180;
glass_inside_height = 135;
bottom_clearance = 3;
adapter_intrusion = 0; // UNVERIFIZIERT: Abstand Glasrand bis oberes Zylinderende
cylinder_od = 50;
wall = 2;
ring_od = 64;
ring_height = 4;
spigot_height = 5;
fit_radial = 0.25;
ring_opening = 40;
chamfer = 0.8;
cable_slot_width = 8;
cable_slot_depth = 5;
probe_height = 12;
cylinder_id = cylinder_od - 2*wall;
spigot_od = cylinder_id - 2*fit_radial;
tube_height = glass_inside_height - bottom_clearance - adapter_intrusion - ring_height;
assert(tube_height > 2*cable_slot_depth + 2*spigot_height);
assert(ring_od > cylinder_od && ring_opening < spigot_od);
assert(fit_radial > 0 && chamfer < ring_height/2);
module tube(h, slot=true) {
    difference() {
        cylinder(d=cylinder_od,h=h);
        translate([0,0,-0.1]) cylinder(d=cylinder_id,h=h+0.2);
        // Offene Kabelnut am oberen Ende, Lage und tatsächliche Kabelgröße noch offen.
        if(slot) translate([-cable_slot_width/2,cylinder_id/2-1,h-cable_slot_depth])
            cube([cable_slot_width,wall+3,cable_slot_depth+0.1]);
    }
}
module bottom() {
    difference() {
        union() {
            cylinder(d1=ring_od-2*chamfer,d2=ring_od,h=chamfer);
            translate([0,0,chamfer-0.01]) cylinder(d=ring_od,h=ring_height-2*chamfer+0.02);
            translate([0,0,ring_height-chamfer]) cylinder(d1=ring_od,d2=ring_od-2*chamfer,h=chamfer);
            translate([0,0,ring_height-0.02]) cylinder(d=spigot_od,h=spigot_height+0.02);
        }
        translate([0,0,-0.1]) cylinder(d=ring_opening,h=ring_height+spigot_height+0.2);
    }
}
if(part=="tube") tube(tube_height);
else if(part=="bottom") bottom();
else if(part=="test_tube") tube(probe_height,false);
else if(part=="preview") {
    color("royalblue") bottom();
    color("steelblue",0.8) translate([0,0,ring_height]) tube(tube_height);
}
else assert(false,"Unknown part");
