// JoLamp V1.21 - editable prototype CAD, mm
// Assembly coordinates: top of V1.20 support is z=0 here.
part="assembly"; // [assembly,tray,rail,fit_coupon]
$fn=96;
tray_w=46; tray_l=66; tray_h=3;
board_w=40; board_l=60; pitch_x=33.5; pitch_y=53.5;
spacer_h=6; spacer_sw=4;
side_play=0.25; vertical_play=0.4;
mount_x=25; mount_y=29.25; mount_d=3.2;
base_h=5.5; inner_x=tray_w/2+side_play;
ledge_x=20.5; outer_x=32.5;
rail_y=35; guide_half_length=24;
lip=2; lip_h=1.6;
nut_af=5.8; nut_depth=2.7;
m2_clear=2.3; m2_head=4.2;
module tray(){
 difference(){
  translate([-tray_w/2,-tray_l/2,0]) cube([tray_w,tray_l,tray_h]);
  translate([-17,-24,-0.1]) cube([34,48,tray_h+0.2]);
  for(x=[-pitch_x/2,pitch_x/2],y=[-pitch_y/2,pitch_y/2]){
   translate([x,y,-0.1]) cylinder(d=m2_clear,h=tray_h+0.2);
   translate([x,y,-0.01]) cylinder(d1=m2_head,d2=m2_clear,h=(m2_head-m2_clear)/2+0.01);
  }
 }
}
module rail(){
 difference(){
  union(){
   translate([ledge_x,-rail_y,0]) cube([outer_x-ledge_x,2*rail_y,base_h]);
   translate([inner_x,-guide_half_length,base_h]) cube([outer_x-inner_x,2*guide_half_length,tray_h+vertical_play+lip_h]);
   translate([inner_x-lip,-guide_half_length,base_h+tray_h+vertical_play]) cube([lip+0.01,2*guide_half_length,lip_h]);
   // Rear stop, inserted from negative Y
   translate([ledge_x,tray_l/2+0.25,base_h]) cube([outer_x-ledge_x,rail_y-tray_l/2-0.25,tray_h+vertical_play]);
  }
  for(y=[-mount_y,mount_y]){
   translate([mount_x,y,-0.1]) cylinder(d=mount_d,h=base_h+0.2);
   translate([mount_x,y,base_h-nut_depth]) rotate([0,0,30]) cylinder(d=nut_af/cos(30),h=nut_depth+0.1,$fn=6);
  }
 }
}
module fit_coupon(){
 // short replica of the actual channel, independent of mounting holes
 intersection(){rail();translate([18,-10,-0.1]) cube([16,20,20]);}
 translate([0,0,0]) difference(){
  translate([-9,-10,0]) cube([18,20,tray_h]);
  translate([-7,-8,-0.1]) cube([14,16,tray_h+0.2]);
 }
}
module assembly(){
 rail();mirror([1,0,0]) rail();
 color("steelblue")translate([0,0,base_h])tray();
 for(x=[-pitch_x/2,pitch_x/2],y=[-pitch_y/2,pitch_y/2])
  color("gold")translate([x,y,base_h+tray_h]) cylinder(d=spacer_sw/cos(30),h=spacer_h,$fn=6);
 color("seagreen",0.7)translate([-board_w/2,-board_l/2,base_h+tray_h+spacer_h]) cube([board_w,board_l,1.6]);
}
if(part=="tray")tray();
else if(part=="rail")rail();
else if(part=="fit_coupon")fit_coupon();
else assembly();
