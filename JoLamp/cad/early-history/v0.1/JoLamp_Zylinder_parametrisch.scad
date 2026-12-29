/*
  JoStage / JoLamp V0.1 - parametric lamp test stand (MIT)
  Three FDM-printable independent objects: LED core, diffuser, base.
  Export with -D 'part="core"' etc. Values in millimetres.
  CHECK ACTUAL JAR INSIDE DIAMETER BEFORE PRINTING / CUTTING STRIPS.
*/
part = "assembly";       // "core", "diffuser", "base", "assembly"

led_columns = 6;         // core is a 6-sided column for 6 flat LED strips
core_height = 112;
core_corner_d = 56;      // across opposite corners of 6-sided core
core_wall = 2.6;
wire_notch_width = 6;
wire_notch_height = 8;

diffuser_height = 120;
diffuser_inner_d = 66;
diffuser_wall = 1.0;

base_d = 75;
base_floor = 4;
locating_height = 6;
clearance = 0.4;         // adjust for your printer

module hex_core() {
  difference() {
    cylinder(h=core_height, r=core_corner_d/2, $fn=6);
    translate([0,0,-0.2])
      cylinder(h=core_height+0.4, r=core_corner_d/2-core_wall, $fn=6);
    // Cable exits at the lower edge of all six flat surfaces.
    for (i=[0:led_columns-1]) {
      rotate([0,0,30+i*360/led_columns])
        translate([core_corner_d/2*cos(30)-4,-wire_notch_width/2,-0.2])
          cube([8,wire_notch_width,wire_notch_height+0.2]);
    }
  }
}

module diffuser() {
  difference() {
    cylinder(h=diffuser_height, d=diffuser_inner_d+2*diffuser_wall, $fn=128);
    translate([0,0,-0.2])
      cylinder(h=diffuser_height+0.4, d=diffuser_inner_d, $fn=128);
  }
}

module stand() {
  // Flat foot, small central hex peg for core, external diffuser guide ring.
  // Central wire hole is left open; no battery compartment in prototype.
  difference() {
    union() {
      cylinder(h=base_floor, d=base_d, $fn=128);
      translate([0,0,base_floor])
        cylinder(h=locating_height, r=core_corner_d/2-core_wall-clearance, $fn=6);
      translate([0,0,base_floor])
        difference() {
          cylinder(h=locating_height, d=diffuser_inner_d+2*diffuser_wall+3.4, $fn=128);
          translate([0,0,-0.1])
            cylinder(h=locating_height+0.2,
                     d=diffuser_inner_d+2*diffuser_wall+clearance, $fn=128);
        }
    }
    translate([0,0,-0.2]) cylinder(h=base_floor+locating_height+0.4,d=12,$fn=64);
  }
}

if (part == "core") hex_core();
else if (part == "diffuser") diffuser();
else if (part == "base") stand();
else if (part == "assembly") {
  color("#555555") translate([0,0,base_floor]) hex_core();
  color("#E8F2FF",0.35) translate([0,0,base_floor]) diffuser();
  color("#718098") stand();
}
