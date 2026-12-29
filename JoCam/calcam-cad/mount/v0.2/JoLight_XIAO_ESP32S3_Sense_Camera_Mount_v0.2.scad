/*
 JoLight AI - XIAO ESP32-S3 Sense / OV3660 camera mount
 Version 0.2 - mechanical audit correction
 CC0 / public domain

 Corrected vs v0.1:
 - fit test is one connected printable body
 - cradle pivot bosses and pivot hole now share the X axis
 - yoke arms moved to the X sides so their pivot axis matches the cradle
 - yoke spacing is based on the cradle's true pivot-boss envelope
 - board channel has no aggressive front clips; final retention should be decided after fit test
 - rail / slider dovetail retained, with PETG clearance

 Mechanical basis from Seeed:
 - XIAO ESP32-S3 Sense with expansion board: 21 x 17.8 x 15 mm
 - OV3660 lens block: 8 x 8 mm
 - OV3660 FPC width around lens section: 6.5 mm
*/

$fn = 48;
part = "assembly"; // cradle, lens_clip, yoke_slider, rail, antenna_clip, fit_test, assembly

// Printing / fit
clearance = 0.40;       // radial/per-side design clearance for sliding fits
wall = 3.0;

// XIAO Sense overall envelope
board_h = 21.0;
board_w = 17.8;
board_d = 15.0;
board_side_clear = 0.40; // each side
board_depth_clear = 0.70;

// Cradle
cradle_w = 30;
cradle_h = 48;
back_t = 3;
inner_w = board_w + 2*board_side_clear; // 18.6
inner_d = board_d + board_depth_clear;  // 15.7
side_t = 3;
side_depth = inner_d + 0.9;
shelf_t = 3;
shelf_z = 18;
pivot_z = 28;
pivot_y = 1.5;
pivot_boss_d = 10;
pivot_boss_len = 7;
pivot_center_x = cradle_w/2 + 2.5; // +/-17.5
cradle_pivot_outer = 2*(pivot_center_x + pivot_boss_len/2); // 42 mm

// Lens clip
lens_clear = 8.6;
lens_aperture = 7.2;
lens_plate_w = 20;
lens_plate_h = 18;
lens_plate_t = 4;

// Rail and slider
mount_rail_len = 200;
mount_rail_w = 34;
mount_base_t = 4;
dovetail_h = 6;
dovetail_bottom_w = 21;
dovetail_top_w = 17;
slider_len = 52;
slider_h = 12;

// Yoke
pivot_gap = 0.8; // total free gap between cradle boss ends and yoke arms
yoke_inner_x = cradle_pivot_outer + pivot_gap;
arm_t = 6;
arm_depth = 18;
arm_h = 54;
yoke_pivot_z = slider_h + 44; // 56 mm: extra clearance for roughly +/-55 deg tilt

module rounded_box(size=[10,10,10], r=1.5) {
    linear_extrude(height=size[2], center=true)
        offset(r=r)
            square([size[0]-2*r,size[1]-2*r], center=true);
}

module capsule_slot(len=20, d=4, h=10) {
    hull() {
        translate([-len/2,0,0]) cylinder(d=d,h=h,center=true);
        translate([ len/2,0,0]) cylinder(d=d,h=h,center=true);
    }
}

module hex_nut_trap(flat=7.0, h=3.5) {
    cylinder(d=flat/cos(30), h=h, $fn=6, center=true);
}

module cradle() {
    rail_y0 = back_t/2 + side_depth/2;
    difference() {
        union() {
            // Rear plate: airflow remains open from the front.
            translate([0,0,cradle_h/2]) cube([cradle_w,back_t,cradle_h],center=true);

            // Side guide rails. 0.4 mm clearance per side for PETG fit.
            for (sx=[-1,1]) {
                x0 = sx*(inner_w/2 + side_t/2);
                translate([x0, rail_y0, 31])
                    cube([side_t,side_depth,27],center=true);
            }

            // Bottom support, with central relief for FPC / components.
            translate([0,rail_y0,shelf_z])
                difference() {
                    cube([inner_w+2*side_t,side_depth,shelf_t],center=true);
                    cube([9,side_depth+1,shelf_t+2],center=true);
                }

            // Pivot bosses: now truly coaxial with the M4 pivot hole (X axis).
            for (sx=[-1,1])
                translate([sx*pivot_center_x,pivot_y,pivot_z])
                    rotate([0,90,0]) cylinder(d=pivot_boss_d,h=pivot_boss_len,center=true);

            // Lower spine for the separate camera/lens carrier.
            translate([0,1.0,8]) cube([20,5,15],center=true);
        }

        // M4 pivot bore, X axis, through both bosses and the central plate.
        translate([0,pivot_y,pivot_z])
            rotate([0,90,0]) cylinder(d=4.5,h=cradle_pivot_outer+8,center=true);

        // Vertical M3 lens-carrier adjustment slots.
        for (sx=[-1,1])
            translate([sx*6,0.5,8]) rotate([90,0,0]) capsule_slot(10,3.4,10);

        // Antenna-lead relief.
        translate([-cradle_w/2,0,42]) rotate([90,0,0]) cylinder(d=3.5,h=12,center=true);

        // Optional 3 mm cable-tie slots for temporary prototype retention.
        for (z=[27,37]) {
            translate([-7,0,z]) cube([3.5,back_t+3,1.8],center=true);
            translate([ 7,0,z]) cube([3.5,back_t+3,1.8],center=true);
        }
    }
}

module fit_test() {
    // One-piece low-filament gauge. It checks board width/depth clearances only.
    test_h = 14;
    rail_y0 = 0;
    bridge_t = 3;
    difference() {
        union() {
            // Side rails
            for (sx=[-1,1]) {
                x0 = sx*(inner_w/2 + side_t/2);
                translate([x0,rail_y0,test_h/2])
                    cube([side_t,side_depth,test_h],center=true);
            }
            // rear bridge joins both rails into one printable body
            translate([0,-side_depth/2+bridge_t/2,1.5])
                cube([inner_w+2*side_t,bridge_t,3],center=true);
            // short floor pads at each side; center remains open
            for (sx=[-1,1])
                translate([sx*(inner_w/2-2.2),0,1.5])
                    cube([4.4,side_depth,3],center=true);
        }
        // large center relief
        translate([0,1.65,1.5]) cube([inner_w-8.8,13.3,5],center=true);
    }
}

module lens_clip() {
    difference() {
        union() {
            translate([0,0,lens_plate_t/2])
                rounded_box([lens_plate_w,lens_plate_h,lens_plate_t],1.5);
            translate([0,0,lens_plate_t+1.8])
                difference() {
                    cube([lens_clear+4,lens_clear+4,3.6],center=true);
                    cube([lens_clear,lens_clear,5],center=true);
                }
        }
        translate([0,0,lens_plate_t/2]) cylinder(d=lens_aperture,h=lens_plate_t+8,center=true);
        // FPC relief: official FPC section is 6.5 mm wide; 7.4 gives ~0.45 mm per side.
        translate([0,-lens_plate_h/2+2,lens_plate_t+1.8]) cube([7.4,8,5],center=true);
        for (sx=[-1,1]) {
            translate([sx*6,0,lens_plate_t/2]) cylinder(d=3.4,h=lens_plate_t+3,center=true);
            translate([sx*6,0,lens_plate_t-0.8]) hex_nut_trap(5.7,2.0);
        }
    }
}

module dovetail_male(length=mount_rail_len) {
    hull() {
        translate([0,0,0.25]) cube([length,dovetail_bottom_w,0.5],center=true);
        translate([0,0,dovetail_h-0.25]) cube([length,dovetail_top_w,0.5],center=true);
    }
}

module rail() {
    difference() {
        union() {
            translate([0,0,mount_base_t/2]) cube([mount_rail_len,mount_rail_w,mount_base_t],center=true);
            translate([0,0,mount_base_t]) dovetail_male(mount_rail_len-8);
        }
        for (x=[-82,82], y=[-12,12]) {
            translate([x,y,mount_base_t/2]) cylinder(d=4.6,h=mount_base_t+4,center=true);
            translate([x,y,mount_base_t+0.4]) cylinder(d1=9,d2=4.6,h=3,center=true);
        }
        for (x=[-60,-40,-20,0,20,40,60])
            translate([x,-mount_rail_w/2+1.0,mount_base_t-0.3]) cube([0.8,2,0.8],center=true);
    }
}

module slider_body() {
    female_bottom = dovetail_bottom_w + 2*clearance;
    female_top = dovetail_top_w + 2*clearance;
    outer_w = 38;
    difference() {
        translate([0,0,slider_h/2]) rounded_box([slider_len,outer_w,slider_h],2.0);
        hull() {
            translate([0,0,mount_base_t+0.25-clearance])
                cube([slider_len+4,female_bottom,0.8],center=true);
            translate([0,0,mount_base_t+dovetail_h-0.25+clearance])
                cube([slider_len+4,female_top,0.8],center=true);
        }
        translate([0,0,mount_base_t/2])
            cube([slider_len+4,mount_rail_w+0.8,mount_base_t+0.6],center=true);

        // M4 rail-clamp screw through Y side.
        translate([0,38/2-1,7.5]) rotate([90,0,0]) cylinder(d=4.5,h=16,center=true);
        translate([0,38/2-4.8,7.5]) rotate([90,0,0]) hex_nut_trap(7.2,3.6);
    }
}

module yoke_slider() {
    arm_center_x = yoke_inner_x/2 + arm_t/2;
    difference() {
        union() {
            slider_body();
            // Arms are now left/right in X, matching cradle pivot bosses.
            for (sx=[-1,1])
                translate([sx*arm_center_x,pivot_y,slider_h+arm_h/2-1])
                    rounded_box([arm_t,arm_depth,arm_h],1.5);
            // Low bridge stiffens the yoke without blocking tilt.
            translate([0,pivot_y,slider_h+5])
                rounded_box([yoke_inner_x+2*arm_t,arm_depth,8],1.5);
        }
        // M4 pivot bore along X axis.
        translate([0,pivot_y,yoke_pivot_z])
            rotate([0,90,0]) cylinder(d=4.5,h=yoke_inner_x+2*arm_t+6,center=true);

        // Clearance volume for cradle body during tilt.
        translate([0,pivot_y,slider_h+31])
            cube([yoke_inner_x-2,cradle_h+6,42],center=true);
    }
}

module antenna_clip() {
    difference() {
        translate([0,0,2]) rounded_box([35,14,4],1.5);
        for (x=[-10,10]) translate([x,0,0]) cube([3.5,10,8],center=true);
        translate([0,0,2]) cylinder(d=4.2,h=8,center=true);
    }
    for (y=[-1,1]) translate([0,y*6.0,4]) cube([31,2,4],center=true);
}

module assembly() {
    color("gold") rail();
    color("dimgray") yoke_slider();
    // Align cradle pivot to yoke pivot, no 90° rotation needed anymore.
    translate([0,0,yoke_pivot_z-pivot_z]) color("orange") cradle();
    // Visual-only placement of the lens carrier at the lower front of cradle.
    translate([0,4.2,yoke_pivot_z-pivot_z+8])
        rotate([90,0,0]) color("red") lens_clip();
}

if (part=="cradle") cradle();
else if (part=="lens_clip") lens_clip();
else if (part=="yoke_slider") yoke_slider();
else if (part=="rail") rail();
else if (part=="antenna_clip") antenna_clip();
else if (part=="fit_test") fit_test();
else assembly();
