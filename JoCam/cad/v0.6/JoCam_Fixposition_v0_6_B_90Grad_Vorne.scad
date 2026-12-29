/*
 JoCam v0.6-B – 90 Grad nach vorne, Stecker unveraendert / modular KiCam TABLE prototype, millimetres
 Based on the verified geometry of:
   JoCam_Fixposition_Prototyp_v0_2.scad (2026-11-12)
   JoCam_Passung_v0_3.scad (2026-11-13), plug variant B
 All original JoCam bracket CAD: CC0. Third-party source housing lower part:
   Seeedstudio "Grove Vision AI V2 Enclosure - Bottom - v7.stl"
   https://www.thingiverse.com/thing:6989378  CC BY-SA
 Test-use only. No latch: a camera can SLIDE OUT if tipped or suspended.
 No overhead installation, no use above people, no hardware/DMX actuation.
 Original Seeed shell exterior face has been verified geometrically (z=7.5).
 Forward (-Y) is the open groove entry edge on the base. Camera USB end faces FRONT.
 Inner PCB standoffs are opposite the connector. Actual electronics,
 cable clearance, fastening and mechanical retention require manual test.

 PARTS: part="base", "camera_shell", "fit_socket_B", "fit_plug_B",
        "assembly_102", "assembly_142", "assembly_L2_R1"
*/
$fn=48;
part="assembly_102";
plate_length=198;
plate_depth=72;
plate_thick=8;
slot_centers=[-71,-51,51,71];
// Shell center-to-center baselines: 102 mm (L1/R1), 142 mm (L2/R2).
channel_depth=3.8;
channel_w_bottom=15.4;
channel_w_top=11.6;
channel_y_end=11.25;
slot_height=channel_depth+0.5;
// Exact v0.3-B male slope and width relationship (plug B nominal 0.30mm total width gap).
wall_slope=(channel_w_bottom-channel_w_top)/slot_height;
clearance_B=0.30;
tongue_height=3.55;
tongue_length=21.3;
tongue_w_bottom=channel_w_bottom-clearance_B;
tongue_w_top=channel_w_bottom-wall_slope*tongue_height-clearance_B;
// v0.3-B undersurface is 0.15 mm above the plate face when tongue rests on groove floor.
body_underside=tongue_height+0.40;
cam_shell_x_shift=2.107974055;
cam_shell_y_shift=1.355347155;

module prismatic_y(xzpoints,y0,y1){
  translate([0,y1,0]) rotate([90,0,0])
    linear_extrude(height=y1-y0,convexity=10)
      polygon(points=[for(v=xzpoints) [v[0],v[1]]]);
}
module rounded_plate(w,d,t){
  linear_extrude(height=t) offset(r=3) square([w-6,d-6],center=true);
}
module slot_cut(x,yfront=-36.1,yend=channel_y_end){
  translate([x,0,0]) prismatic_y([
    [-channel_w_bottom/2, plate_thick-channel_depth],
    [ channel_w_bottom/2, plate_thick-channel_depth],
    [ channel_w_top/2, plate_thick+0.5],
    [-channel_w_top/2, plate_thick+0.5]
  ],yfront,yend);
}
module base_plate(){
  difference(){
    rounded_plate(plate_length,plate_depth,plate_thick);
    for(x=slot_centers) slot_cut(x);
    // Labels engraved in the rear empty zone, away from the slide grooves.
    for(x=slot_centers)
      translate([x,24,plate_thick-0.45]) linear_extrude(height=0.75)
        text(x == -51 ? "L1" : x == -71 ? "L2" : x == 51 ? "R1" : "R2",
             size=5.6,halign="center",valign="center",font="Liberation Sans:style=Bold");
    translate([0,24,plate_thick-0.45]) linear_extrude(height=0.75)
      text("CAL",size=5.8,halign="center",valign="center",font="Liberation Sans:style=Bold");
    // A center-reference indicator; not a drilled fixing hole.
    translate([0,-1,plate_thick-0.45]) cylinder(h=0.75,d=2);
  }
}
module male_tongue_B(){
  // Original tested B profile, no snap lock; tongue slides along Y.
  prismatic_y([
    [-tongue_w_bottom/2,0],
    [ tongue_w_bottom/2,0],
    [ tongue_w_top/2,tongue_height],
    [-tongue_w_top/2,tongue_height]
  ],-tongue_length/2,tongue_length/2);
  // Narrow neck identical in width to v0.3 test B; intersects the shell pedestal.
  translate([-4.7,-tongue_length/2,tongue_height-0.2])
    cube([9.4,tongue_length,2.05]);
}
module seeed_shell_bottom(){
  // ORIGINAL: z=7.5 is the broad CLOSED EXTERIOR floor;
  // z=0 contains small inner standoffs (circuit-board side).
  // Rotate the entire original shell: exterior now faces DOWN (z=0),
  // inner standoffs / PCB side face UP (toward z=7.5).
  // 90 degrees in plan view: camera long axis from left/right to front/back.
  // The notched/USB end (original -X) becomes -Y = FRONT; hinge end +Y = REAR.
  // Do NOT rotate the B dovetail tongue!  It still slides along Y into the base.
  rotate([0,0,90])
    translate([0,0,7.5]) rotate([180,0,0])
      translate([cam_shell_x_shift,cam_shell_y_shift,0])
        import("original/Grove_Vision_AI_V2_Enclosure_-_Bottom_-_v7.stl",convexity=10);
}
module assembled_shell_local(){
  union(){
    translate([0,0,-body_underside]){
      // Plug B is now UNDER the closed outside floor, not inside the PCB space.
      // Its narrow 9.4-mm neck intersects only the exterior floor plastic,
      // providing a fused, one-piece printable solid.
      male_tongue_B();
    }
    seeed_shell_bottom();
  }
}
module printable_shell(){
  // Plug B rests on bed; the shell exterior broad face overhangs it.
  // OrcaSlicer: enable supporting structures under the floor overhang.
  translate([0,0,body_underside]) assembled_shell_local();
}
module fit_socket_B(){
  difference(){
    rounded_plate(36,46,plate_thick);
    slot_cut(0,-23.1,channel_y_end);
  }
}
module fit_plug_B(){
  male_tongue_B();
  translate([-12.5,-12,body_underside]) cube([25,24,4]);
}
module assembled_shell_at(x){
  // Groove floor z=4.2; shell EXTERIOR floor begins at z=8.15.
  translate([x,0,plate_thick-channel_depth+body_underside]) assembled_shell_local();
}
module assembly(left_x,right_x){
  color([0.22,0.28,0.35]) base_plate();
  color([0.93,0.73,0.32]) assembled_shell_at(left_x);
  color([0.93,0.73,0.32]) assembled_shell_at(right_x);
}
if(part=="base") base_plate();
else if(part=="camera_shell") printable_shell();
else if(part=="fit_socket_B") fit_socket_B();
else if(part=="fit_plug_B") fit_plug_B();
else if(part=="assembly_102") assembly(-51,51);
else if(part=="assembly_142") assembly(-71,71);
else if(part=="assembly_L2_R1") assembly(-71,51);
else echo("Unknown part");
