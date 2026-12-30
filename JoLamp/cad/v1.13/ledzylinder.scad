// JoLamp V1.13 – nominal tube; source generator make_tube.py defines exported mesh
// height dependent on actual deckel seating; no top fastener specified
$fn=240;
height=128;
od=50;
id=46;
slot_width=8;
slot_depth=5;
difference() {
 cylinder(d=od,h=height);
 translate([0,0,-0.1]) cylinder(d=id,h=height+0.2);
 translate([-slot_width/2,22,height-slot_depth]) cube([slot_width,5,slot_depth+0.1]);
}
