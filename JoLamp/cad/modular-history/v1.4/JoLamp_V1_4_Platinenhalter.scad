// JoLamp modular V1.4 -- WECK RR100 850 ml
// MODULAR: LED column is reused. Controller tray can be swapped later.
// Integrated WECK RR100 bead groove directly in lid adapter; V0.3d source CAD unavailable.
// Groove reconstructed from measurements; first print requires fit verification.
// Units: mm. Designed for FDM PETG/PLA, 0.4 mm nozzle.
// Copyright 2026, Open hardware concept; CC0-1.0.
$fn=72;
part = "platinenhalter"; // led_zylinder | deck_adapter | platinenhalter | akku_dummy | assembly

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
tray_driver_access_d=9.0;

// Top assembly: independent 4-hole carrier interface
lid_d=122;                 // outer disc; fits in nominal WECK rim envelope
lid_t=5;  // includes 1.3mm recessed bead groove; uninterrupted top thickness 3.7mm
tray_pitch_x=76;          // carrier mounting rectangle
tray_pitch_y=48;

// Glass bead on WECK RR100 850ml (measured by user)
// Approximate inferred annular footprint: inner diameter 96.5 mm, outer diameter 108.5 mm.
// Glass maximum bead outside Ø107.5, glass entry Ø95 near bead.
// Depth 1.3 mm as in successful V0.3d prototype, but original ring CAD is NOT available.
groove_inner_d=96.5;   // radially inner edge of milled relief
groove_outer_d=108.5;  // radially outer edge of milled relief
groove_depth=1.3;    // bottom to top of annular groove
// Custom PCB tray for 60x40 mm perfboard with 51.6x31.6 mm hole centers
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

// Integrated glass-seat lid: the annular recess accommodates the RR100 top bead.
// No separate pass ring required. Geometry is reconstructed, not the exact V0.3d source.
// Same 48x48 column mount and 76x48 tray mount as V1.2.
module deck_adapter() {
 difference() {
  union(){
    cylinder(d=lid_d,h=lid_t);
    // Four distinct M3 carrier pillars: independent of cylinder screws.
    for(x=[-tray_pitch_x/2,tray_pitch_x/2], y=[-tray_pitch_y/2,tray_pitch_y/2])
      translate([x,y,lid_t]) cylinder(d=9,h=9);
  }
  // Underside annular bead relief; z=0 is the bottom printing face.
  // The large central support land and outer retaining wall form a stable single piece.
  translate([0,0,-0.1]) difference() {
    cylinder(d=groove_outer_d,h=groove_depth+0.1);
    translate([0,0,-0.1]) cylinder(d=groove_inner_d,h=groove_depth+0.3);
  }
  // cylinder fastening, independent from carrier (M3 nuts in widened flange).
  // Screw heads sit in the space under the removable circuit board tray.
  holes_square(column_mount_pitch,m3_clear,lid_t+.4);
  // tray fastening, independent outer four M3 bolts
  holes_rect(tray_pitch_x,tray_pitch_y,m3_clear,lid_t+9+.4);
  // Large central cable and cooling pass-through to column
  translate([0,0,-.2]) cylinder(d=27,h=lid_t+.4);
  // 4 slots for straps / mounting options in later lid versions
  for (a=[0,90,180,270]) rotate([0,0,a])
   translate([0,52,-.2]) slot_x(9,3,lid_t+.4);
 }
}

// V1.4: purpose-built, removable perfboard holder. Mounted PCB 60 x 40 mm.
// Four PCB holes at x= +/-25.8, y= +/-15.8 mm (51.6 x 31.6 mm).
// Self-tapping plastic screws nominal 2.2 x 8 mm: VERIFY actual board hole
// diameter and screw fit on a printed test boss before mounting hardware.
pcb_pitch_x=51.6;
pcb_pitch_y=31.6;
pcb_standoff_h=6.0;
pcb_boss_d=8.0;
pcb_pilot_d=1.7;
pcb_pilot_bottom=tray_t-1.0;
pcb_pilot_depth=pcb_standoff_h+1.2;

module platinenhalter() {
 difference() {
  union() {
   // Flat 92x68 mm carrier; PCB lifted 6 mm over its upper face.
   translate([-tray_x/2,-tray_y/2,0]) cube([tray_x,tray_y,tray_t]);
   for (x=[-pcb_pitch_x/2,pcb_pitch_x/2],
        y=[-pcb_pitch_y/2,pcb_pitch_y/2])
     translate([x,y,tray_t]) cylinder(d=pcb_boss_d,h=pcb_standoff_h,$fn=48);
  }
  // Unchanged V1.3 removable-tray interface to glass lid: 76 x 48 mm.
  holes_rect(tray_pitch_x,tray_pitch_y,m3_clear,tray_t+.4);
  // Access to the LED-cylinder fastening screws without removing deck adapter.
  // Diameter 7.2 mm prevents contact with the nearby PCB screw bosses.
  holes_square(column_mount_pitch,7.2,tray_t+.4);
  // Four blind pilot holes: approx. 7 mm drilled into the 9.2 mm structure.
  for (x=[-pcb_pitch_x/2,pcb_pitch_x/2],
       y=[-pcb_pitch_y/2,pcb_pitch_y/2])
    translate([x,y,pcb_pilot_bottom]) cylinder(d=pcb_pilot_d,h=pcb_pilot_depth,$fn=32);
  // Central pass-through for LED wiring, under the raised board.
  translate([-7,-5,-.2]) cube([14,10,tray_t+.4]);
  // Side cable exit toward three-way screw terminal: open along +X rim.
  translate([tray_x/2-13,-7,-.2]) cube([13.2,14,tray_t+.4]);
  // Rear USB-C wiring clearance notch; actual USB connector accessibility
  // must still be checked on the finished assembly.
  translate([-tray_x/2-.1,-8,-.2]) cube([9,16,tray_t+.4]);
 }
}

// Print this test boss first to verify a 2.2 mm self-tapping screw bite in PETG.
module schraubdom_test() {
 difference() {
  cylinder(d=12,h=3+pcb_standoff_h,$fn=64);
  translate([0,0,2]) cylinder(d=pcb_pilot_d,h=pcb_standoff_h+.2,$fn=32);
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
 color("seagreen") translate([0,0,lid_t+8]) platinenhalter();
}

if(part=="led_zylinder")led_zylinder();
else if(part=="deck_adapter")deck_adapter();
else if(part=="platinenhalter")platinenhalter();
else if(part=="akku_dummy")akku_dummy();
else if(part=="schraubdom_test")schraubdom_test();
else if(part=="assembly")assembly();
