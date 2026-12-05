// JoLamp V1.7: parametrische Bajonett-Passprobe. mm / Grad.
// SPDX-License-Identifier: MIT
part="plate";
lock_angle=20; lift=0; // male, female, seam, plate, assembly
$fn=240;
base_r=32; bore_r=20; base_h=4;
spigot_r=22.85; spigot_h=8;
body_r=25; collar_r=26; inner_r=23;
lug_r=24.7; lug_angle=10; entry_half=7; stop_angle=27;
track_bottom=2.8; track_top=6.0; lug_bottom=3.15; lug_full=5.0; lug_top=5.5;
collar_h=9; sample_h=12;
module sector(profile, start, sweep) {
 rotate([0,0,start]) rotate_extrude(angle=sweep,convexity=10,$fn=240) polygon(profile);
}
module male(){
 union(){
  rotate_extrude() polygon([[bore_r,0],[base_r-0.8,0],[base_r,.8],[base_r,3.2],[base_r-.8,4],[spigot_r,4],[spigot_r,base_h+spigot_h],[bore_r,base_h+spigot_h]]);
  for(a=[0,120,240]) sector([[spigot_r-.15,base_h+lug_bottom],[spigot_r+.01,base_h+lug_bottom],[lug_r,base_h+lug_full],[lug_r,base_h+lug_top],[spigot_r-.15,base_h+lug_top]],a-lug_angle/2,lug_angle);
 }
}
module female(){
 difference(){
  rotate_extrude() polygon([[inner_r,0],[collar_r,0],[collar_r,collar_h],[body_r,collar_h+1],[body_r,sample_h],[inner_r,sample_h]]);
  for(a=[0,120,240]){
   sector([[inner_r-.4,-.1],[collar_r+.4,-.1],[collar_r+.4,track_top],[inner_r-.4,track_top]],a-entry_half,2*entry_half);
   sector([[inner_r-.4,track_bottom],[collar_r+.4,track_bottom],[collar_r+.4,track_top],[inner_r-.4,track_top]],a-entry_half,stop_angle+entry_half);
  }
 }
}
module seam(){difference(){cylinder(r=10,h=8);translate([0,0,-.1])cylinder(r=8,h=8.2);}}
if(part=="male") male();
else if(part=="female") female();
else if(part=="seam") seam();
else if(part=="assembly") {male(); color("orange",.6) translate([0,0,base_h+lift]) rotate([0,0,-lock_angle]) female();}
else if(part=="collision") intersection(){male();translate([0,0,base_h+lift])rotate([0,0,-lock_angle])female();}
else {translate([-39,0,0])male();translate([39,0,0])female();}
