// Optional small annular fit gauge; same groove dimensions as V1.3 lid.
$fn=120;
difference(){
  difference(){ cylinder(d=114,h=4);translate([0,0,-.1]) cylinder(d=93,h=4.2); }
  translate([0,0,-.1])difference(){
    cylinder(d=108.5,h=1.4);
    translate([0,0,-.1]) cylinder(d=96.5,h=1.6);
  }
}
