/*
  JoCam v0.9 B+0.30 REALGETESTETE Passungsvariante. JoCam v0.7 camera kept BYTE-IDENTICAL.
  Real passungsprobe 2026-11-15: Among B+0.10/0.20/0.30, B+0.30 fits
  the v0.7 camera groove with moderate hand force and releases again.
  Based only on user physical testing, not yet a test of full printed base plate.
  NOTE: the NOMINAL cross-sections of the old B and v0.7 male already match after inversion.
  This trial therefore changes ONLY the total width of the NEW male key by +0.10/+0.20/+0.30 mm.
  It does NOT claim exact physical replication of the old B print; print orientation matters.
  No new latch. Desk prototype ONLY; not overhead or above people.
  Attribution: Seeedstudio bottom shell CC BY-SA; see original/SEEED_LICENSE.txt.
*/
/*
  JoCam v0.9 -- user-confirmed B+0.30 REVERSE dovetail on base, v0.7 camera strictly unchanged
  Female *groove* on underside of camera; 4 male dovetail keys on base.
  Keeps Seeed V2 enclosure original electronics-facing upper shell contours,
  its already-corrected FRONT (-Y) orientation, and original B slope / total
  nominal 0.30 mm width gap. Mounting direction: start camera BEHIND the rail (+Y), then slide
  camera toward FRONT (-Y) until the rail touches the closed REAR end
  of the camera groove. Never press the camera straight down.

  Original Seeed lower housing geometry: Grove_Vision_AI_V2_Enclosure_-_Bottom_-_v7.stl
  https://www.thingiverse.com/thing:6989378 | Seeed-derived shell CC BY-SA.
  This full mixed camera assembly/SCAD file is distributed CC BY-SA 4.0.
  JoCam-owned standalone stand geometry available CC0 separately.

  Not production approved. Shell/PCB/cables and mechanical retention must be
  tested on the bench, and no overhead use without secure slide lock.
  Dimensions millimeters. OpenSCAD commands:
     openscad -D 'part="base"' -o base.stl this_file.scad
     openscad -D 'part="camera"' -o camera.stl this_file.scad
*/
$fn=48;
part="base"; // base, camera, fit_male, fit_female, fit_male_small, assembly_102, assembly_142
male_extra_total=0.30; // mm TOTAL width addition above v0.7; user-tested best fit on 2026-11-15
plate_length=198;
plate_depth=72;
plate_thick=8;
slot_centers=[-71,-51,51,71];
// Original B plug test geometry. This design reverses its vertical direction.
channel_depth=3.8;
channel_w_bottom=15.40;
channel_w_top=11.60;
wall_slope=(channel_w_bottom-channel_w_top)/(channel_depth+0.5);
tongue_height=3.55;
clearance_B=0.30;
tongue_wide=channel_w_bottom-clearance_B; // 15.10
// Narrow top of ORIGINAL B, now the bottom of reversed male key.
tongue_narrow=channel_w_bottom-wall_slope*tongue_height-clearance_B;
tongue_length=21.3;
neck_width=9.4;
neck_drop=1.85;
// Female underside geometry; 8-mm reinforced floor with 44-degree self-supporting flanks.
extra_floor=8.0;
slot_depth=5.9; // roof >=2.1mm solid below original Seeed exterior bottom
pocket_width_at_entry=tongue_narrow+clearance_B-wall_slope*0.35;
pocket_width_upper=tongue_wide+clearance_B+0.35; // at z4.3
pocket_roof_width=12.5; // controlled bridge instead of a 15.8mm unsupported ceiling
pocket_y_front=-24.9;
pocket_y_stop=11.25;
// Mounted underside starts 1.50mm above plate for neck clearance.
mounted_floor_z=9.35;
male_key_z=9.70; // difference from camera floor = 0.35mm
cam_shell_x_shift=2.107974055;
cam_shell_y_shift=1.355347155;

module prismatic_y(xzpoints,y0,y1){
  translate([0,y1,0]) rotate([90,0,0])
    linear_extrude(height=y1-y0,convexity=10)
      polygon(points=[for(v=xzpoints) [v[0],v[1]]]);
}
module rounded_plate(w,d,t,r=3){
  linear_extrude(height=t) offset(r=r) square([w-2*r,d-2*r],center=true);
}
// Reversed copy of the v0.3-B tongue profile; wide at TOP, narrow at BASE.
// Neck bottom is at z=-1.85, tongue z=0..3.55.
module male_key(){
  union(){
    prismatic_y([
      [-(tongue_narrow+male_extra_total)/2,0], [(tongue_narrow+male_extra_total)/2,0],
      [(tongue_wide+male_extra_total)/2,tongue_height],[-(tongue_wide+male_extra_total)/2,tongue_height]
    ],-tongue_length/2,tongue_length/2);
    // 45-degree-ish neck transition avoids sudden 1.3-mm ledges at key foot.
    prismatic_y([
      [-neck_width/2,-neck_drop],[neck_width/2,-neck_drop],
      [(tongue_narrow+male_extra_total)/2,0.15],[-(tongue_narrow+male_extra_total)/2,0.15]
    ],-tongue_length/2,tongue_length/2);
  }
}
module female_groove(){
  // Slot is open at bottom and at FRONT. Flanks preserve tested B wall slope.
  // Above the widest area, a 45-degree tapered relief reduces bridge span
  // to 12.5mm, leaving a thick, continuous roof toward the PCB side.
  prismatic_y([
    [-pocket_width_at_entry/2,-0.20],[pocket_width_at_entry/2,-0.20],
    [ pocket_width_at_entry/2, 0.00],
    [ pocket_width_upper/2,4.30],
    [ pocket_roof_width/2,slot_depth],
    [-pocket_roof_width/2,slot_depth],
    [-pocket_width_upper/2,4.30],
    [-pocket_width_at_entry/2,0.00]
  ],pocket_y_front,pocket_y_stop);
}
module base_plate(){
  union(){
    // Four fixed positions / no need for two adjacent mounts on same side.
    difference(){
      rounded_plate(plate_length,plate_depth,plate_thick);
      for(x=slot_centers)
        translate([x,24,plate_thick-0.46])
          linear_extrude(height=0.8)
            text(x==-71?"L2":x==-51?"L1":x==51?"R1":"R2",
              size=5.8,halign="center",valign="center",font="Liberation Sans:style=Bold");
      translate([0,24,plate_thick-0.46])
        linear_extrude(height=0.8)
          text("CAL",size=5.8,halign="center",valign="center",font="Liberation Sans:style=Bold");
      translate([0,-1,plate_thick-.46]) cylinder(h=.8,d=2.0);
    }
    // Key neck sinks 0.15mm into base top to form ONE fused watertight body.
    for(x=slot_centers)
      translate([x,0,male_key_z]) male_key();
  }
}
module seeed_shell_bottom(){
  // Externally flat bottom z0, original standoffs and PCB interior above z0.
  // Keep the accepted v0.6 yaw: original -X/USB toward global -Y = FRONT.
  rotate([0,0,90])
    translate([0,0,7.5]) rotate([180,0,0])
      translate([cam_shell_x_shift,cam_shell_y_shift,0])
        import("original/Grove_Vision_AI_V2_Enclosure_-_Bottom_-_v7.stl", convexity=10);
}
module camera(){
  difference(){
    union(){
      // A broad, continuous external bottom: print this directly on the bed.
      // IMPORTANT: four neighboring base keys are only 20mm apart.
      // Lower 4.4mm narrower than 24mm lets unused adjacent keys pass.
      // Upper side cheeks rise at ~44deg (3.5mm / 3.6mm), printable without
      // a support block under the exterior shell walls.
      rounded_plate(23.60,48.40,4.40,2.6);
      hull(){
        translate([0,0,4.39]) rounded_plate(23.60,48.40,0.02,2.6);
        translate([0,0,extra_floor-0.02]) rounded_plate(30.60,48.40,0.02,2.6);
      }
      translate([0,0,extra_floor]) seeed_shell_bottom();
    }
    // Through the outer ADDITIONAL base only; don't invade electronics space.
    female_groove();
  }
}
module fit_male(){
  union(){
    rounded_plate(36,46,plate_thick);
    translate([0,0,male_key_z]) male_key();
  }
}
// Small printable surrogate of ONE base position; same XY geometry as the large base.
// The camera itself is the female counterpart. The old B coupon is retained as an extra reference.
module fit_male_small(){
  union(){
    rounded_plate(27,34,plate_thick,2.5);
    translate([0,0,male_key_z]) male_key();
  }
}
module fit_female(){
  difference(){
    union(){
      rounded_plate(23.6,46,4.4,2.6);
      hull(){
        translate([0,0,4.39]) rounded_plate(23.6,46,0.02,2.6);
        translate([0,0,extra_floor-0.02]) rounded_plate(30.6,46,0.02,2.6);
      }
    }
    female_groove();
  }
}
module assembly(half){
  color([0.23,0.30,0.42]) base_plate();
  for(x=[-half,half])
    color([0.95,0.67,0.27]) translate([x,0,mounted_floor_z]) camera();
}
if(part=="base") base_plate();
else if(part=="camera") camera();
else if(part=="fit_male") fit_male();
else if(part=="fit_male_small") fit_male_small();
else if(part=="fit_female") fit_female();
else if(part=="assembly_102") assembly(51);
else if(part=="assembly_142") assembly(71);
else if(part=="interference_L2") intersection(){base_plate();translate([-71,0,mounted_floor_z]) camera();}
else if(part=="interference_L1") intersection(){base_plate();translate([-51,0,mounted_floor_z]) camera();}
else if(part=="interference_R1") intersection(){base_plate();translate([ 51,0,mounted_floor_z]) camera();}
else if(part=="interference_R2") intersection(){base_plate();translate([ 71,0,mounted_floor_z]) camera();}
else echo("Select valid part");
