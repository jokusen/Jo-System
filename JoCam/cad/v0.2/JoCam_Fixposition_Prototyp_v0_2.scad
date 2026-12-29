/*
  JoCam fixed-position camera prototype v0.2, millimetres
  CC0 for base and original connector geometry. 
  Seeedstudio original bottom shell is imported for camera_shell_adaptor:
  "Grove_Vision_AI_V2_Enclosure_-_Bottom_-_v7.stl".
  Seeedstudio model: https://www.thingiverse.com/thing:6989378
  License for Seeed-derived shell: CC BY-SA, see included LICENSE.txt.
  N.B. geometry not yet physically fit-tested. Check assembly/ventilation/cable exit.
  Four precisely indexable positions, NOT a continuously movable rail.
  Sliding in from the FRONT edge along Y into a dovetail slot; no screws.
  Camera kit left/right positions interchangeable (left is -X).
*/
$fn=44;
part="assembly"; // base, camera_shell, fit_socket, fit_plug, assembly
plate_length=198;
plate_depth=72;
plate_thick=8;
slot_centers=[-71,-51,51,71];
// Nominal *camera shell center* baseline: 102 mm / 142 mm.
// Camera optical centres may differ: calibrate physically after assembly.
channel_depth=3.8;
channel_w_bottom=15.4;
channel_w_top=11.6;
channel_y_end=11.25;
// The bottom dovetail tongue is narrower than the receiving pocket.
tongue_w_bottom=14.55;
tongue_w_top=10.8;
tongue_height=3.2;
tongue_length=21.3;
cam_shell_x_shift=2.107974055;
cam_shell_y_shift=1.355347155;

// Extrude a cross-section in X/Z in Y direction.
module prismatic_y(xzpoints,y0,y1) {
    translate([0,y1,0]) rotate([90,0,0])
        linear_extrude(height=y1-y0, convexity=10)
            polygon(points=[for(v=xzpoints) [v[0],v[1]]]);
}
module base_blank(w,d,t) {
    linear_extrude(height=t) offset(r=3) square([w-6,d-6],center=true);
}
module slide_socket(cx,yfront=-36.1,yend=channel_y_end){
    // trapezoid 3.8 mm down into base and opening upward.
    translate([cx,0,0]) prismatic_y([
      [-channel_w_bottom/2,plate_thick-channel_depth],
      [channel_w_bottom/2,plate_thick-channel_depth],
      [channel_w_top/2,plate_thick+0.5],
      [-channel_w_top/2,plate_thick+0.5]
    ],yfront,yend);
}
module base_plate(){
  difference(){
    base_blank(plate_length,plate_depth,plate_thick);
    for(x=slot_centers) slide_socket(x);
    // shallow engravings, away from camera mounts
    for(x=slot_centers){
      translate([x,23,plate_thick-0.46]) linear_extrude(height=0.7)
        text(x<0?(x == -51?"L1":"L2"):(x == 51?"R1":"R2"),
           size=6,halign="center",valign="center",font="Liberation Sans:style=Bold");
    }
    translate([0,24,plate_thick-0.5]) linear_extrude(height=0.8)
      text("CAL",size=6,halign="center",valign="center",font="Liberation Sans:style=Bold");
    // reference markers around center (not drilled attachment holes)
    translate([0,-1,plate_thick-.45]) cylinder(h=.7,d=2.0);
    // X-axis center guide for optional CalCam footprint; reserved only.
    for(x=[-24,24]) translate([x,20,plate_thick-.4])
      cube([1,4,1],center=true);
  }
}
module male_tongue(){
    // tongue z=0..3.2; intentionally not a spring hook
    prismatic_y([
      [-tongue_w_bottom/2,0],
      [ tongue_w_bottom/2,0],
      [ tongue_w_top/2,tongue_height],
      [-tongue_w_top/2,tongue_height]
    ],-tongue_length/2,tongue_length/2);
    // narrow neck above top slot. This ties the tongue to the flat shell underside.
    translate([-4.7,-tongue_length/2,tongue_height-0.2]) cube([9.4,tongue_length,2.05]);
}
module shell_in_standard_axes(){
    translate([cam_shell_x_shift,cam_shell_y_shift,0])
      import("original/Grove_Vision_AI_V2_Enclosure_-_Bottom_-_v7.stl",convexity=10);
}
module camera_shell(){
    // adapter's origin is at shell nominal centre.
    // Original case bottom z=0..7.5; extension z=-4.75..0.
    union(){
      translate([0,0,-4.75]){
        // Main vertical pedestal reaches the roof of the original shell's
        // hollow underside. Must be checked for collisions with camera innards!
        translate([-4.7,-10.65,3.0]) cube([9.4,21.3,7.95]);
        male_tongue();
      }
      shell_in_standard_axes();
    }
}
module printable_shell(){
    // Put original flat top face of Seeed bottom on build plate.
    // Sliding tongue points UP; minimal supports expected, verify in slicer.
    translate([0,0,7.5]) rotate([180,0,0]) camera_shell();
}
module fit_socket(){
  // small test socket, same channel and front entry as the full plate
  // y=-23..23; slot open from -23, ends at +11.25
  difference(){
    base_blank(36,46,plate_thick);
    slide_socket(0,-23.1,channel_y_end);
  }
}
module fit_plug(){
  // non-camera pull handle for testing tightness and sliding motion
  translate([0,0,0]) male_tongue();
  translate([-12.5,-12,tongue_height+1.45]) cube([25,24,4.0]);
}
module assembled_shell(x){
  // shell tongue bottom nominal around z=4.3; plate top z8,
  // shell's physical base around z=9.05.
  translate([x,0,plate_thick-channel_depth+0.25+4.75]) camera_shell();
}
module assembly(){
  color([0.22,0.28,0.34]) base_plate();
  color([0.93,0.73,0.27]) assembled_shell(-51);
  color([0.93,0.73,0.27]) assembled_shell(51);
  // outer slots remain unoccupied, no false 3rd camera included.
}
if(part=="base") base_plate();
else if(part=="camera_shell") printable_shell();
else if(part=="fit_socket") fit_socket();
else if(part=="fit_plug") fit_plug();
else if(part=="assembly") assembly();
else echo("part must be base, camera_shell, fit_socket, fit_plug or assembly");
