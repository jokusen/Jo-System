// JoLamp V1.19 — ENTWURF, keine Druckfreigabe
// mm; z=0 = Anlagefläche am oberen Ende des LED-Zylinders V1.18.
// Die alte V0.3d-STL muss vor Druckfreigabe abgeglichen werden.
// SPDX-License-Identifier: CC0-1.0
$fn=120;
part="assembly"; // [assembly,auflage,schiene,schiene_links,schieber]
plate_d=115; plate_h=4;
spigot_d=45.8; spigot_h=5; spigot_chamfer=.3; bore_d=40;
collar_id=108.5; collar_h=2.2;
groove_w=4.8; groove_depth=1.3;
groove_r=51.25; // VORLAEUFIG: aus Glas-Aussen-Ø107.5 und Wulstbreite 5 abgeleitet
// Lage der Glasauflage relativ zur Zylinderanlage ist mit Original-STL abzugleichen.
seat_offset=0; // vorläufig, nicht mit tatsächlichem Adapter abgeglichen
tray_x=66; tray_y=46; tray_h=3;
board_x=60; board_y=40; board_pitch_x=53.5; board_pitch_y=33.5;
board_mount_d=2.4; // Entwurf: passend zum realen Metallabstandshalter festlegen
board_spacer_h=5; // nur Platzhalter für Vorschau
slide_clearance=.25; slide_vertical_clearance=.4;
rail_x=68; rail_inner=tray_y/2+slide_clearance;
rail_outer=33.25; rail_floor=8; rail_lip=1.5; rail_lip_h=1.6;
rail_mount_x=25; rail_mount_y=29.25; rail_mount_d=3.2;
assert(groove_r+groove_w/2<collar_id/2);
assert(groove_r-groove_w/2>sqrt(rail_mount_x*rail_mount_x+rail_mount_y*rail_mount_y)+3.2);
assert(sqrt(pow(rail_x/2,2)+pow(rail_outer,2))<plate_d/2-5);
assert(board_pitch_x/2+board_mount_d/2<tray_x/2 && board_pitch_y/2+board_mount_d/2<tray_y/2);
module ring(od,id,h){difference(){cylinder(d=od,h=h);translate([0,0,-.05])cylinder(d=id,h=h+.1);}}
module auflage(){
 rr=(pow(groove_w/2,2)+pow(groove_depth,2))/(2*groove_depth);
 // Reconstructed nominal contour: exact original remains to be checked.
 profile=concat([[bore_d/2,-spigot_h],[spigot_d/2-spigot_chamfer,-spigot_h],[spigot_d/2,-spigot_h+spigot_chamfer],[spigot_d/2,0],[groove_r-groove_w/2,seat_offset]],
 [for(i=[1:23]) let(r=groove_r-groove_w/2+groove_w*i/24) [r,seat_offset+groove_depth-rr+sqrt(rr*rr-pow(r-groove_r,2))]],
 [[groove_r+groove_w/2,seat_offset],[collar_id/2,seat_offset],[collar_id/2,seat_offset-collar_h],[plate_d/2,seat_offset-collar_h],[plate_d/2,plate_h],[bore_d/2,plate_h]]);
 difference(){
  rotate_extrude($fn=180) polygon(profile);
  for(x=[-rail_mount_x,rail_mount_x],y=[-rail_mount_y,rail_mount_y]){
   translate([x,y,-.1])cylinder(d=rail_mount_d,h=plate_h+.2,$fn=32);
   translate([x,y,-.01])cylinder(d1=6.2,d2=rail_mount_d,h=1.5,$fn=32);
  }
 }
}
module schiene(){
 // In Montagekoordinaten, rechte Führung. Links spiegeln.
 difference(){
  union(){
   translate([-rail_x/2,rail_inner-rail_lip,0])cube([rail_x,rail_outer-rail_inner+rail_lip,rail_floor]);
   translate([-rail_x/2,rail_inner,rail_floor-.02])cube([rail_x,rail_outer-rail_inner,tray_h+slide_vertical_clearance+rail_lip_h+.02]);
   translate([-rail_x/2,rail_inner-rail_lip,rail_floor+tray_h+slide_vertical_clearance])cube([rail_x,rail_outer-rail_inner+rail_lip,rail_lip_h]);
   // mechanischer Endanschlag, Einschub von -X.
   translate([rail_x/2-1,rail_inner-rail_lip,rail_floor-.02])cube([1,rail_lip+.02,tray_h+slide_vertical_clearance+.02]);
  }
  for(x=[-rail_mount_x,rail_mount_x]){
   translate([x,rail_mount_y,-.1])cylinder(d=rail_mount_d,h=rail_floor+tray_h+slide_vertical_clearance+rail_lip_h+.2,$fn=32);
   translate([x,rail_mount_y,rail_floor+tray_h+slide_vertical_clearance+rail_lip_h-2.6])cylinder(d=6.5,h=2.7,$fn=6);
  }
 }
}
module schieber(){
 difference(){
  translate([-tray_x/2,-tray_y/2,0])cube([tray_x,tray_y,tray_h]);
  for(x=[-board_pitch_x/2,board_pitch_x/2],y=[-board_pitch_y/2,board_pitch_y/2])translate([x,y,-.1])cylinder(d=board_mount_d,h=tray_h+.2,$fn=32);
  translate([-15,-8,-.1])cube([30,16,tray_h+.2]);
 }
}
module assembly(){
 color("steelblue")auflage();
 color("royalblue")translate([0,0,plate_h])schiene();
 color("royalblue")translate([0,0,plate_h])mirror([0,1,0])schiene();
 color("slategray")translate([0,0,plate_h+rail_floor])schieber();
 color("seagreen")translate([-board_x/2,-board_y/2,plate_h+rail_floor+tray_h+board_spacer_h])cube([board_x,board_y,1.6]);
}
if(part=="auflage")translate([0,0,plate_h])rotate([180,0,0])auflage();
else if(part=="schiene")translate([0,0,rail_outer])rotate([-90,0,0])schiene();
else if(part=="schiene_links")mirror([0,1,0])translate([0,0,rail_outer])rotate([-90,0,0])schiene();
else if(part=="schieber")schieber();
else assembly();
