// JoLamp modular V1.4a -- CAD draft, 2026-12-04 -- WECK RR100 850 ml
// MODULAR: LED column is reused. Controller tray can be swapped later.
// Prototype top plate sits on ALREADY VERIFIED V0.3d rim ring.
// It has NO guaranteed mechanical lock to that ring: use only stationary tests.
// Units: mm. Designed for FDM PETG/PLA, 0.4 mm nozzle.
// Copyright 2026, Open hardware concept; CC0-1.0.
$fn=72;
part = "assembly"; // led_zylinder | deck_adapter | platinenhalter | akku_dummy | bohrprobe | assembly
// Separate, unchanged V0.3d ring not included. No transport/locking approval.
// Prototype only; battery, fastening, thermal and electrical design not released.
// Board axes: x=60 mm, y=40 mm; hole pitch x=53.5, y=33.5.
// No heat-set insert specified until real insert dimensions are known.
// Pilot hole is a PARAMETER, choose only after coupon test.
pcb_x=60; pcb_y=40; pcb_pitch_x=53.5; pcb_pitch_y=33.5;
pcb_pilot=1.8; pcb_post_d=8; pcb_post_h=6;
center_hole_d=8; // provisional cable opening, user-required central hole
access_d=42; // deck adapter, flange remains 40 mm nominal
assert(pcb_pilot>0 && pcb_pilot<pcb_post_d-2);
assert(access_d/2+m3_clear/2<column_mount_pitch/sqrt(2));

// Stable interface (do not change between revisions)
column_flat_to_flat=52;
column_wall=2.2;
column_length=98;
column_mount_pitch=48; // NEW V1.2: four M3 holes OUTSIDE cylinder shell (48x48 square)
column_flange_d=80; // larger flange for screw clearance beyond hexagonal wall
// LED channel dimensions, adjust to ACTUAL strip width before permanent bonding.
led_channel_width=12.6;       // nominal 12-mm RGBW strip, +0.6 mm side clearance
led_channel_depth=0.65;      // from each outer flat; leaves >= 1.55 mm wall
led_channel_z_start=6;
led_channel_z_end=95;
cable_slot_width=6.0;
cable_top_z=86;
cable_top_height=8;
cable_bottom_z=10;
cable_bottom_height=6;
flange_t=6; // captive nut wells underneath the flange
m3_clear=3.4;
m3_nut_pocket_d=6.7; // ~5.8mm across flats, adjust for actual M3 nuts
m3_nut_pocket_depth=2.9;
// Tray must be removed for cylinder bolt access.

// Top assembly: independent 4-hole carrier interface; flat interface to V0.3d
lid_d=122;                 // original outer disc, overhangs glass; actual seating/retention unverified
lid_t=5;
tray_pitch_x=76;          // carrier mounting rectangle
tray_pitch_y=48;

// Removable controller carrier; known 60 x 40 mm perfboard pitch
tray_x=92;
tray_y=68;
tray_t=3.2;

// Utilities
module holes_square(p, dia, height) {
  for (x=[-p/2,p/2], y=[-p/2,p/2])
    translate([x,y,-.2]) cylinder(d=dia,h=height+.4);
}
module holes_rect(px,py,dia,height) {
  for (x=[-px/2,px/2],y=[-py/2,py/2])
    translate([x,y,-.2]) cylinder(d=dia,h=height+.4);
}
module slot_x(l,w,h) { hull() {translate([-(l-w)/2,0,0]) cylinder(d=w,h=h);translate([(l-w)/2,0,0]) cylinder(d=w,h=h);} }

// Reusable six-flat LED body: adhesive LED strip on each smooth flat face.
// Hollow central cavity reserved for future LiPo cartridge, with cable entry.
// One edge has a small notch at top for routing the LED wire.
module led_zylinder() {
 difference() {
  union() {
   // hex shell 52 mm across opposite flats, circumradius 30.02 mm
   linear_extrude(height=column_length) circle(r=column_flat_to_flat/sqrt(3),$fn=6);
   // mounting flange: located on TOP; ring remains open in the middle
   translate([0,0,column_length]) cylinder(d=column_flange_d,h=flange_t);
  }
  // Open hexagonal cavity: 2.2mm continuous walls; future battery insert fits.
  translate([0,0,-.2])
    linear_extrude(height=column_length+0.3)
      circle(r=(column_flat_to_flat-2*column_wall)/sqrt(3),$fn=6);
  // Six recessed flat LED strip seats, one on each external flat.
  // The hexagon's flat normals are at 30,90,... degrees.
  // Recesses deliberately end before the full top ring, so the wall
  // remains continuous below the flange; the slots lead wires inward.
  for (i=[0:5]) rotate([0,0,30+60*i]) {
    translate([column_flat_to_flat/2-led_channel_depth,
               -led_channel_width/2,led_channel_z_start])
      cube([led_channel_depth+1,led_channel_width,
            led_channel_z_end-led_channel_z_start]);
    // Upper 6x8 mm cable feedthrough to inside hollow tube.
    translate([column_flat_to_flat/2-column_wall-.5,
               -cable_slot_width/2,cable_top_z])
      cube([column_wall+1.5,cable_slot_width,cable_top_height]);
    // Lower 6x6 mm loop-through opening to the inner cable channel.
    translate([column_flat_to_flat/2-column_wall-.5,
               -cable_slot_width/2,cable_bottom_z])
      cube([column_wall+1.5,cable_slot_width,cable_bottom_height]);
  }
  // top flange cable access and battery access (40mm opening)
  translate([0,0,column_length-.1]) cylinder(d=40,h=flange_t+.3);
  // V1.2: four bolt locations outside the actual hexagonal cylinder wall.
  // The bolts can now be reached from above; no blocked blind holes.
  translate([0,0,column_length-.1]) holes_square(column_mount_pitch,m3_clear,flange_t+.3);
  // Hex nut recesses, open underneath the mounting flange.
  // M3 nuts can be inserted before fitting the adapter.
  for(x=[-column_mount_pitch/2,column_mount_pitch/2],
      y=[-column_mount_pitch/2,column_mount_pitch/2])
    translate([x,y,column_length-.1])
      cylinder(d=m3_nut_pocket_d,h=m3_nut_pocket_depth+.1,$fn=6);

 }
}

// Removable adapter plate; lays over existing tested V0.3d glass-seat ring.
// Cylinder and tray each have separate independent screws!
// Lower face is flat to avoid changing verified ring geometry.
module deck_adapter() {
 difference() {
  union(){
    cylinder(d=lid_d,h=lid_t);
    // Four distinct M3 carrier pillars: independent of cylinder screws.
    for(x=[-tray_pitch_x/2,tray_pitch_x/2], y=[-tray_pitch_y/2,tray_pitch_y/2])
      translate([x,y,lid_t]) cylinder(d=9,h=9);
  }
  // cylinder fastening, independent from carrier (M3 nuts in widened flange).
  // Screw heads sit in the space under the removable circuit board tray.
  holes_square(column_mount_pitch,m3_clear,lid_t+.4);
  // tray fastening, independent outer four M3 bolts
  holes_rect(tray_pitch_x,tray_pitch_y,m3_clear,lid_t+9+.4);
  // Large central cable and cooling pass-through to column
  translate([0,0,-.2]) cylinder(d=access_d,h=lid_t+.4);
  // 4 slots for straps / mounting options in later lid versions
  for (a=[0,90,180,270]) rotate([0,0,a])
   translate([0,52,-.2]) slot_x(9,3,lid_t+.4);
 }
}

// Removable controller tray; remove the tray before undoing column bolts.
// This avoids tool-access holes intersecting the actual PCB posts.
module platinenhalter() {
 difference(){
  union(){
   translate([-tray_x/2,-tray_y/2,0]) cube([tray_x,tray_y,tray_t]);
   for(x=[-pcb_pitch_x/2,pcb_pitch_x/2],y=[-pcb_pitch_y/2,pcb_pitch_y/2])
    translate([x,y,tray_t-.1]) cylinder(d=pcb_post_d,h=pcb_post_h+.1);
  }
  holes_rect(tray_pitch_x,tray_pitch_y,m3_clear,tray_t+.4);
  // Blind M2 pilot holes: provisional dimension, no insert seat yet.
  for(x=[-pcb_pitch_x/2,pcb_pitch_x/2],y=[-pcb_pitch_y/2,pcb_pitch_y/2])
   translate([x,y,tray_t+1]) cylinder(d=pcb_pilot,h=pcb_post_h-.8);
  translate([0,0,-.2]) cylinder(d=center_hole_d,h=tray_t+.4);
  // Two cable/strain-relief slots outside the PCB outline.
  for(y=[-27,27]) translate([0,y,-.2]) slot_x(18,5,tray_t+.4);
 }
}

// Cheap fit coupon with identical boss geometry and multiple pilot diameters.
// Left to right: 1.5, 1.7, 1.8, 1.9, 2.0 mm. Test using actual screw.
module bohrprobe(){
 ds=[1.5,1.7,1.8,1.9,2.0];
 difference(){
  union(){
   translate([-6,-6,0]) cube([60,12,tray_t]);
   for(i=[0:4]) translate([i*12,0,tray_t-.1]) cylinder(d=pcb_post_d,h=pcb_post_h+.1);
  }
  for(i=[0:4]) translate([i*12,0,tray_t+1]) cylinder(d=ds[i],h=pcb_post_h-.8);
 }
}

// Dimensionally symbolic future battery cassette gauge; not a lithium cell enclosure.
// Fits in core's D40 inner hole. Intended just for mechanical test, no real LiPo.
module akku_dummy() {
 difference() {
  union(){
   cube([35,12,75],center=true);
   translate([0,0,37.5]) cylinder(d=37,h=3);
  }
  // middle marking groove for orientation
  translate([-20,5,-30]) cube([40,2,60]);
 }
}

// visual-only display in assembled positions, do not export assembly as one STL
module assembly(){
 color("lightgray") deck_adapter();
 color("darkslategray") translate([0,0,-column_length-flange_t]) led_zylinder();
 color("seagreen") translate([0,0,lid_t+9]) platinenhalter();
 // PCB is visual reference only; not a fabricated part.
 color("green",.65) translate([-pcb_x/2,-pcb_y/2,lid_t+9+tray_t+pcb_post_h]) cube([pcb_x,pcb_y,1.6]);
}

if(part=="led_zylinder")led_zylinder();
else if(part=="deck_adapter")deck_adapter();
else if(part=="platinenhalter")platinenhalter();
else if(part=="akku_dummy")akku_dummy();
else if(part=="bohrprobe")bohrprobe();
else if(part=="assembly")assembly();
