// JoLamp / JoRDKS style pilot hole test, PETG, Ø2.2 mm nominal self-tapping screw
// All dimensions in mm. One piece, centered blind hole.
$fn=96;
body_d=12;
body_h=9;
pilot_d=1.7;
pilot_depth=7;
difference() {
 cylinder(d=body_d, h=body_h);
 translate([0,0,body_h-pilot_depth])
   cylinder(d=pilot_d,h=pilot_depth+0.1);
}
