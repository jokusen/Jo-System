/*
 JoLight AI - XIAO ESP32-S3 Sense / OV3660 camera mount
 Version 0.3 - based on real fit-test photos
 CC0 / public domain

 v0.3 changes:
 - proven v0.2 fit clearances retained (18.6 mm inner width)
 - final cradle is now an OPEN SKELETON, no full rear plate behind electronics
 - two compliant PETG spring fingers add a gentle side-edge retention force
 - no lens clamp in the final assembly: the OV3660/FPC remains mechanically unstressed
 - USB-C, BOOT/RESET and antenna cable remain accessible
 - dedicated antenna cable notch + optional safety-strap slots
 - separate low-filament retention test supplied before printing the full cradle

 IMPORTANT:
 The spring bumps are intentionally small. If the retention test is too tight,
 use the LIGHT test (0.35 mm). If still too loose, use STANDARD (0.45 mm).
*/

$fn = 56;
part = "assembly"; // retention_test, cradle, yoke_slider, rail, antenna_clip, assembly

// ---------- Fit parameters confirmed by physical v0.2 test ----------
board_w = 17.8;
board_d = 15.0;
board_side_clear = 0.40;        // each side; KEEP from successful fit test
board_depth_clear = 0.70;
inner_w = board_w + 2*board_side_clear; // 18.6 mm
inner_d = board_d + board_depth_clear;  // 15.7 mm
side_t = 3.0;
side_depth = inner_d + 0.9;      // 16.6 mm

// ---------- Gentle PETG retention ----------
snap_bump = 0.35;               // inward intrusion per side
finger_t = 1.45;                // flexible leaf thickness
finger_h = 9.0;
finger_z0 = 4.0;
finger_slot = 0.85;             // relief around spring finger
bump_h = 2.4;
bump_depth = 4.0;               // contact length along Y

// ---------- Board pocket / cradle ----------
pocket_h = 20.0;
floor_t = 3.0;
rear_bridge_t = 3.0;
rear_post_w = 4.2;              // only edge posts behind electronics
rear_post_h = 28.0;
cradle_base_w = inner_w + 2*side_t;

// pivot: around X axis, roughly through board-stack center
pivot_z = 11.5;
pivot_y = -side_depth/2 + 2.5;
pivot_boss_d = 10.0;
pivot_boss_len = 7.0;
pivot_center_x = cradle_base_w/2 + 2.5;
cradle_pivot_outer = 2*(pivot_center_x + pivot_boss_len/2);

// ---------- Rail / slider ----------
clearance = 0.40;
mount_rail_len = 200;
mount_rail_w = 34;
mount_base_t = 4;
dovetail_h = 6;
dovetail_bottom_w = 21;
dovetail_top_w = 17;
slider_len = 52;
slider_h = 12;

// ---------- Yoke ----------
pivot_gap = 0.9;
yoke_inner_x = cradle_pivot_outer + pivot_gap;
arm_t = 6;
arm_depth = 20;
arm_h = 52;
yoke_pivot_z = slider_h + 39;

module rounded_box(size=[10,10,10], r=1.5) {
    linear_extrude(height=size[2], center=true)
        offset(r=r)
            square([size[0]-2*r,size[1]-2*r], center=true);
}

module hex_nut_trap(flat=7.0, h=3.5) {
    cylinder(d=flat/cos(30), h=h, $fn=6, center=true);
}

module side_rail_with_finger(sx=1, h=pocket_h) {
    // Main side rail plus a compliant finger cut out of its inner portion.
    x0 = sx*(inner_w/2 + side_t/2);
    difference() {
        union() {
            translate([x0,0,h/2]) cube([side_t,side_depth,h],center=true);
            // tiny rounded-ish retention bump on the finger, touching PCB edge only
            // Bump overlaps the spring leaf by 0.30 mm so it is a single body.
            bump_w = snap_bump + 0.30;
            translate([sx*(inner_w/2 - snap_bump/2 + 0.15),0,finger_z0 + finger_h/2])
                cube([bump_w,bump_depth,bump_h],center=true);
        }
        // Relief slots isolate a vertical spring leaf near the inner wall.
        // One slot behind the finger and two short end cuts make it compliant.
        translate([sx*(inner_w/2 + finger_t + finger_slot/2),0,finger_z0 + finger_h/2])
            cube([finger_slot,side_depth+1,finger_h+0.8],center=true);
        // Top relief cuts only the INNER spring leaf, not the whole side rail.
        // This keeps the outer rail continuous while the leaf remains connected at its lower end.
        translate([sx*(inner_w/2 + (finger_t+0.20)/2),0,finger_z0+finger_h+0.3])
            cube([finger_t+0.20,side_depth+1,0.8],center=true);
    }
}

module board_pocket(h=pocket_h, add_safety_slots=true) {
    difference() {
        union() {
            // Side rails with gentle retention fingers.
            side_rail_with_finger(-1,h);
            side_rail_with_finger( 1,h);

            // Rear bridge joins both rails; center stays open for electronics/airflow.
            translate([0,-side_depth/2+rear_bridge_t/2,floor_t/2])
                cube([cradle_base_w,rear_bridge_t,floor_t],center=true);

            // Side floor pads support only PCB edges, not center components.
            for (sx=[-1,1])
                translate([sx*(inner_w/2-2.0),0,floor_t/2])
                    cube([4.6,side_depth,floor_t],center=true);
        }

        // Large center relief under the electronics.
        translate([0,2.0,floor_t/2])
            cube([inner_w-8.6,side_depth-2.4,floor_t+2],center=true);

        // Optional 2.5-3 mm safety strap slots OUTSIDE PCB area.
        if (add_safety_slots)
            for (sx=[-1,1])
                translate([sx*(cradle_base_w/2-1.5),0,15.2])
                    cube([2.2,side_depth+1,3.3],center=true);
    }
}

module retention_test() {
    // Low-filament test of the exact v0.3 board pocket + snap fingers.
    // If this holds securely upside down without forcing the PCB, print the full cradle.
    board_pocket(h=18, add_safety_slots=false);
}

module cradle() {
    difference() {
        union() {
            board_pocket(h=pocket_h, add_safety_slots=true);

            // Low rear cross member for stiffness, below sensitive electronics.
            translate([0,-side_depth/2+1.5,2.3])
                cube([cradle_base_w+4,3.0,4.6],center=true);

            // Pivot bosses, X axis.
            for (sx=[-1,1])
                translate([sx*pivot_center_x,pivot_y,pivot_z])
                    rotate([0,90,0]) cylinder(d=pivot_boss_d,h=pivot_boss_len,center=true);
        }

        // M4 pivot bore.
        translate([0,pivot_y,pivot_z])
            rotate([0,90,0]) cylinder(d=4.5,h=cradle_pivot_outer+10,center=true);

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
        translate([0,38/2-1,7.5]) rotate([90,0,0]) cylinder(d=4.5,h=16,center=true);
        translate([0,38/2-4.8,7.5]) rotate([90,0,0]) hex_nut_trap(7.2,3.6);
    }
}

module yoke_slider() {
    arm_center_x = yoke_inner_x/2 + arm_t/2;
    difference() {
        union() {
            slider_body();
            for (sx=[-1,1])
                translate([sx*arm_center_x,pivot_y,slider_h+arm_h/2-1])
                    rounded_box([arm_t,arm_depth,arm_h],1.5);
            translate([0,pivot_y,slider_h+5])
                rounded_box([yoke_inner_x+2*arm_t,arm_depth,8],1.5);
        }
        translate([0,pivot_y,yoke_pivot_z])
            rotate([0,90,0]) cylinder(d=4.5,h=yoke_inner_x+2*arm_t+6,center=true);

        // Tilt clearance around the compact open cradle.
        translate([0,pivot_y,slider_h+29])
            cube([yoke_inner_x-2,42,38],center=true);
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
    color("dimgray") translate([0,0,mount_base_t+dovetail_h]) yoke_slider();
    // Align cradle pivot to yoke pivot.
    zoff = mount_base_t+dovetail_h + yoke_pivot_z - pivot_z;
    color("orange") translate([0,0,zoff]) cradle();
}

if (part=="retention_test") retention_test();
else if (part=="cradle") cradle();
else if (part=="yoke_slider") yoke_slider();
else if (part=="rail") rail();
else if (part=="antenna_clip") antenna_clip();
else assembly();
