/*
 JoCam / CalCam Multihalter v0.1 - parametric functional concept
 CC0 for original design parts in this file; not a derivative of Seeed's housing.
 IMPORTANT: Adapter's upper face is NOT YET tied to the genuine Seeed lower shell!
 Use Seeed source STL/STEP to replace / align upper adapter geometry before final assembly.
 OpenSCAD: part="base" | "kicam_adapter" | "calcam_adapter" | "fit_coupon" | "assembly".
 Units: mm. Printed PETG prototype, no guarantee of fit without a small test.
*/
$fn=48;
part="assembly";

// Fits on Anycubic i3 Mega / Mega S build plate 210 x 210 mm.
base_length=195;
base_depth=64;
base_height=6;
base_corner_r=4;

rail_length=177;
rail_height=4;
rail_half_width_base=6.4;
rail_half_width_top=8.0;

// First-build geometry. See snap tolerances. Modify after fit coupon.
snap_gap=5.5;    // flex-arm working length; supported above rail by stop pads
adapter_width=33;
adapter_depth=49;
adapter_plate=3.2;
calcam_adapter_size=43;

// Shape extended along X. Input profile coordinates [y,z].
module x_extrusion(profile,len) {
    rotate([0,90,0]) linear_extrude(height=len,center=true,convexity=8)
       polygon(points=[for(p=profile) [-p[1],p[0]]]);
}
module rounded_prism_x_y(w,d,r,h) {
  linear_extrude(height=h) offset(r=r) square([w-2*r,d-2*r],center=true);
}
module plate_m4_holes() {
    for(x=[-88,88],y=[-24,24])
       translate([x,y,-0.1]) cylinder(h=base_height+0.2,d=4.4);
}
module camera_base() {
    difference() {
      union(){
        rounded_prism_x_y(base_length,base_depth,base_corner_r,base_height);
        // one continuous dovetail rail: no interfering studs at unused positions
        x_extrusion([
           [-rail_half_width_base,base_height],
           [ rail_half_width_base,base_height],
           [ rail_half_width_top,base_height+rail_height],
           [-rail_half_width_top,base_height+rail_height]
          ],rail_length);
      }
      plate_m4_holes();
      // Discrete engraved marks; the clips can move continuously between marks.
      for(x=[-80,-60,-40,0,40,60,80])
        translate([x,-22,base_height-0.65])
          linear_extrude(height=0.8) text(str(abs(x)),size=5,
            halign="center",valign="center",font="Liberation Sans:style=Bold");
      for(x=[-80,-60,-40,0,40,60,80])
        translate([x,-13,base_height-0.5]) cube([0.75,5,1.2],center=true);
      // orientation for the assembly
      translate([0,23,base_height-0.65])
        linear_extrude(height=0.8) text("CAL / CENTRE",size=5,
          halign="center",valign="center",font="Liberation Sans");
    }
}

// Profile of a split flex jaw, designed to snap down onto the trapezoid rail.
// Exact flex performance must be checked by the fit coupon before full print.
function jaw_profile()=[
  [8.75,0], [10.15,0], [10.15,-9.0],
  [8.25,-9.0], [7.05,-8.1], [7.05,-7.75],
  [8.75,-7.5]
];
module snap_jaws(){
    for(s=[-1,1])
      for(x=[-7.5,7.5])
        translate([x,0,0])
        x_extrusion([for(p=jaw_profile()) [s*p[0],p[1]]],6.8);
}

module capsule_slot(w,l,h){
    hull() for(y=[-(l-w)/2,(l-w)/2])
      translate([0,y,0]) cylinder(h=h,d=w);
}
module camera_adapter(width=adapter_width,depth=adapter_depth,cam=false){
  difference(){
    union(){
      // Flat interface face, must be merged with authentic Seeed lower case CAD.
      rounded_prism_x_y(width,depth,3,adapter_plate);
      snap_jaws();
      // Stop pads touch the rail top before the flex arms bottom out.
      for(x=[-8,8]) translate([x,0,-snap_gap/2+0.08])
        cube([6.5,8,snap_gap-0.16],center=true);
    }
    // Generic provisional M3 slots, not claimed to match the Seeed case!
    // For KiCams use these only as a transfer template until the original STL is imported.
    if(!cam)
      for(x=[-10.5,10.5],y=[-15.5,15.5])
        translate([x,y,-0.1]) capsule_slot(3.3,5.8,adapter_plate+0.2);
    if(cam)
      for(x=[-13,13],y=[-13,13])
        translate([x,y,-0.1]) capsule_slot(3.3,6.5,adapter_plate+0.2);
  }
}

module fit_coupon(){
    // independent short base and one half-adapter for a low-cost 5-minute fit check
    difference(){
      union(){
        rounded_prism_x_y(48,40,3,base_height);
        x_extrusion([
           [-rail_half_width_base,base_height],
           [ rail_half_width_base,base_height],
           [ rail_half_width_top,base_height+rail_height],
           [-rail_half_width_top,base_height+rail_height]
          ],44);
      }
      for(x=[-17,17]) translate([x,14,-0.1]) cylinder(h=base_height+0.2,d=4.1);
    }
}

module printing_adapter(cam=false){
   // Lay flat on bed, keep flex jaws pointing up, no support under adapter.
   translate([0,0,adapter_plate]) rotate([180,0,0])
      camera_adapter(width=cam?calcam_adapter_size:adapter_width,
                     depth=cam?calcam_adapter_size:adapter_depth,cam=cam);
}

module visual_camera(){
    // Orientation and size illustration only, not exact Seeed geometry.
    color([0.92,0.92,0.87,0.46]) translate([0,0,adapter_plate])
       cube([31,49,30],center=false);
}
module assembly(){
  color([0.28,0.34,0.40]) camera_base();
  for(x=[-60,60])
    translate([x,0,base_height+rail_height+snap_gap]){
      color([0.95,0.77,0.25]) camera_adapter();
      color([0.82,0.86,0.91,0.38])
        translate([-15.5,-24.5,adapter_plate]) cube([31,49,27]);
    }
  // Center just reserved, no CalCam adapter assumed fitted yet.
}

if(part=="base") camera_base();
else if(part=="kicam_adapter") printing_adapter();
else if(part=="calcam_adapter") printing_adapter(cam=true);
else if(part=="fit_coupon") fit_coupon();
else if(part=="assembly") assembly();
else echo("Choose part in: base, kicam_adapter, calcam_adapter, fit_coupon, assembly");
