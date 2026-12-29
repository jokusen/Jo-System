/*
 JoLight AI - XIAO ESP32-S3 Sense / OV3660 camera mount
 Version 0.4 - checked and improved after the real STANDARD 0.45 fit test
 CC0 / public domain

 v0.4 changes:
 - real STANDARD 0.45 test result carried forward: fit is safe but slightly loose
 - recommended FIRM retention is now 0.55 mm per side
 - rounded/tapered lead-in on both spring bumps instead of a hard square edge
 - top entry edges are chamfered to protect the PCB while inserting it
 - thin outer spring-wall spine reinforced by 0.40 mm without changing the pivot
 - rail widened to 42 mm; M4 countersinks corrected and moved away from the dovetail
 - slider widened to 46 mm to match the stronger rail
 - open skeleton, electrical access and mechanically unstressed OV3660/FPC retained

 IMPORTANT:
 Print the FIRM 0.55 retention test before the full cradle. The EXTRA 0.65
 setting is only the fallback if FIRM is still too loose on the same printer.
*/

$fn = 56;
part = "assembly"; // retention_test, cradle, yoke_slider, rail, antenna_clip, assembly

// ---------- Fit parameters confirmed by the physical v0.2/v0.3 tests ----------
board_w = 17.8;
board_d = 15.0;
board_side_clear = 0.40;        // each side; KEEP from successful fit test
board_depth_clear = 0.70;
inner_w = board_w + 2*board_side_clear; // 18.6 mm
inner_d = board_d + board_depth_clear;  // 15.7 mm
side_t = 3.0;
side_depth = inner_d + 0.9;      // 16.6 mm

// ---------- PETG retention (recommended v0.4 FIRM setting) ----------
snap_bump = 0.55;               // FIRM; use 0.65 only if the FIRM test is loose
finger_t = 1.45;                // flexible leaf thickness
finger_h = 9.0;
finger_z0 = 4.0;
finger_slot = 0.85;             // relief around spring finger
bump_h = 2.7;
bump_flat_h = 1.3;
bump_depth = 4.8;               // contact length along Y
outer_skin_extra = 0.40;        // reinforces the formerly 0.70-mm outer spine
entry_chamfer_x = 0.70;
entry_chamfer_z = 0.90;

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
mount_rail_w = 42;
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

module tapered_retention_bump_positive() {
    // Trapezoidal X/Z profile, extruded along Y. The shallow ramps protect
    // the plated PCB edge during insertion and removal.
    rotate([90,0,0])
        linear_extrude(height=bump_depth, center=true)
            polygon([
                [inner_w/2 + 0.10, finger_z0 + finger_h/2 - bump_h/2],
                [inner_w/2 + 0.10, finger_z0 + finger_h/2 + bump_h/2],
                [inner_w/2 - snap_bump, finger_z0 + finger_h/2 + bump_flat_h/2],
                [inner_w/2 - snap_bump, finger_z0 + finger_h/2 - bump_flat_h/2]
            ]);
}

module tapered_retention_bump(sx=1) {
    if (sx > 0) tapered_retention_bump_positive();
    else mirror([1,0,0]) tapered_retention_bump_positive();
}

module entry_chamfer_cut_positive(h=pocket_h) {
    rotate([90,0,0])
        linear_extrude(height=side_depth+1.0, center=true)
            polygon([
                [inner_w/2-0.05, h-entry_chamfer_z],
                [inner_w/2-0.05, h+0.10],
                [inner_w/2+entry_chamfer_x, h+0.10]
            ]);
}

module entry_chamfer_cut(sx=1, h=pocket_h) {
    if (sx > 0) entry_chamfer_cut_positive(h);
    else mirror([1,0,0]) entry_chamfer_cut_positive(h);
}

module side_rail_with_finger(sx=1, h=pocket_h) {
    // Main side rail plus a compliant finger cut out of its inner portion.
    x0 = sx*(inner_w/2 + side_t/2);
    difference() {
        union() {
            translate([x0,0,h/2]) cube([side_t,side_depth,h],center=true);
            // Reinforcement stays outside the calibrated board pocket and does
            // not move the pivot bosses or the optical centreline.
            translate([sx*(inner_w/2+side_t+outer_skin_extra/2),0,h/2])
                cube([outer_skin_extra,side_depth,h],center=true);
            tapered_retention_bump(sx);
        }
        // Relief slots isolate a vertical spring leaf near the inner wall.
        // One slot behind the finger and two short end cuts make it compliant.
        translate([sx*(inner_w/2 + finger_t + finger_slot/2),0,finger_z0 + finger_h/2])
            cube([finger_slot,side_depth+1,finger_h+0.8],center=true);
        // Top relief cuts only the INNER spring leaf, not the whole side rail.
        // This keeps the outer rail continuous while the leaf remains connected at its lower end.
        translate([sx*(inner_w/2 + (finger_t+0.20)/2),0,finger_z0+finger_h+0.3])
            cube([finger_t+0.20,side_depth+1,0.8],center=true);

        // Gentle funnel at the top; no sharp printed edge against the PCB.
        entry_chamfer_cut(sx,h);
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
    // Low-filament test of the exact v0.4 board pocket + tapered spring fingers.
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
        for (x=[-82,82], y=[-15.7,15.7]) {
            translate([x,y,mount_base_t/2]) cylinder(d=4.6,h=mount_base_t+4,center=true);
            // Correct orientation: small diameter inside, wide opening at top.
            translate([x,y,mount_base_t-1.3]) cylinder(d1=4.6,d2=8.8,h=2.6,center=true);
        }
        for (x=[-60,-40,-20,0,20,40,60])
            translate([x,-mount_rail_w/2+1.0,mount_base_t-0.3]) cube([0.8,2,0.8],center=true);
    }
}

module slider_body() {
    female_bottom = dovetail_bottom_w + 2*clearance;
    female_top = dovetail_top_w + 2*clearance;
    outer_w = 46;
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
        translate([0,outer_w/2-1,7.5])
            rotate([90,0,0]) cylinder(d=4.5,h=outer_w/2+8,center=true);
        translate([0,outer_w/2-4.8,7.5])
            rotate([90,0,0]) hex_nut_trap(7.2,3.6);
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
    // The slider surrounds the rail base and dovetail at the same Z origin.
    color("dimgray") yoke_slider();
    // Align cradle pivot to yoke pivot.
    zoff = yoke_pivot_z - pivot_z;
    color("orange") translate([0,0,zoff]) cradle();
}

if (part=="retention_test") retention_test();
else if (part=="cradle") cradle();
else if (part=="yoke_slider") yoke_slider();
else if (part=="rail") rail();
else if (part=="antenna_clip") antenna_clip();
else assembly();
