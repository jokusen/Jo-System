/*
 JoCam Steckpassung: v0.3 TESTMODELLE, 2026-11-13
 Original connector CAD by JoCam / CC0. No Seeed-derived geometry included.
 Fixes v0.2: match dovetail side slope and reduce width/height gap.
 Female socket is GEOMETRICALLY UNCHANGED from v0.2.
 The print pieces are ONLY diagnostic coupons; use neither for overhead mounting
 nor to retain a camera under load.
 Units: millimeters
*/
$fn=40;
part="set"; // set, A, B, C, socket, assembled_B
plate_thick=8;
channel_depth=3.8;
channel_w_bottom=15.4;
channel_w_top=11.6;
channel_y_end=11.25;
tongue_height=3.55;
tongue_length=21.3;
// Groove is 4.3 mm high in the CAD: from z4.2 to z8.5.
slot_height=channel_depth+0.5;
wall_slope=(channel_w_bottom-channel_w_top)/slot_height;
handle_underside=channel_depth+0.15; // 0.15 mm above plate top when tongue rests on slot floor
function clearance(letter)=letter=="A" ? 0.50 : letter=="B" ? 0.30 : 0.15;
function bottom_width(letter)=channel_w_bottom-clearance(letter);
function top_width(letter)=channel_w_bottom-wall_slope*tongue_height-clearance(letter);
module prismatic_y(xzpoints,y0,y1){
  translate([0,y1,0]) rotate([90,0,0])
    linear_extrude(height=y1-y0,convexity=10)
      polygon(points=[for(v=xzpoints) [v[0],v[1]]]);
}
module base_blank(w,d,t){
  linear_extrude(height=t) offset(r=3) square([w-6,d-6],center=true);
}
module female_socket(){
  difference(){
    base_blank(36,46,plate_thick);
    prismatic_y([
      [-channel_w_bottom/2,plate_thick-channel_depth],
      [channel_w_bottom/2,plate_thick-channel_depth],
      [channel_w_top/2,plate_thick+0.5],
      [-channel_w_top/2,plate_thick+0.5]
    ],-23.1,channel_y_end);
  }
}
module male_plug(letter){
  difference(){
    union(){
      prismatic_y([
        [-bottom_width(letter)/2,0],
        [bottom_width(letter)/2,0],
        [top_width(letter)/2,tongue_height],
        [-top_width(letter)/2,tongue_height]
      ],-tongue_length/2,tongue_length/2);
      translate([-4.7,-tongue_length/2,tongue_height-0.2])
        cube([9.4,tongue_length,2.05]);
      translate([-12.5,-12,handle_underside]) cube([25,24,4]);
    }
    // Engraved letter on broad upper face for reliable comparison.
    translate([0,0,handle_underside+3.55])
      linear_extrude(height=0.65)
        text(letter,size=8,halign="center",valign="center",font="Liberation Sans:style=Bold");
  }
}
module set_of_three(){
  translate([-42,0,0]) male_plug("A");
  male_plug("B");
  translate([42,0,0]) male_plug("C");
}
module assembled_B(){
  color([.24,.3,.37]) female_socket();
  // tongue floor at 8-3.8 = 4.2 mm, handle underside z8.15 mm.
  color([.92,.72,.29]) translate([0,0,plate_thick-channel_depth]) male_plug("B");
}
if (part=="set") set_of_three();
else if (part=="socket") female_socket();
else if (part=="assembled_B") assembled_B();
else if (part=="A" || part=="B" || part=="C") male_plug(part);
else echo("Unknown part");
