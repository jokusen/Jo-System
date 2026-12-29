// JoLight CalCam dual-camera mechanical set v3
// Reference camera: Seeed XIAO ESP32-S3 Sense + OV5640 + heatsink
// Candidate camera: Seeed XIAO Vision AI Camera remains in its ORIGINAL foldable enclosure
// Units: mm
// Goal: simple PETG print, no supports, generous service clearance, no false precision on Early-Build candidate case.

$fn = 64;
part = "body"; // body | lid | dual_base | print_plate | assembly_preview

// ---------- Published reference envelopes ----------
xiao_len = 21.0;
xiao_w   = 17.8;
xiao_stack_h = 15.0;     // XIAO ESP32-S3 Sense incl. expansion board, without added heatsink
ov5640_head = 8.5;
ov5640_head_tol = 0.2;
ov5640_total_depth = 5.4; // drawing total module height
ov5640_depth_tol = 0.2;
main_sink_nom = 14.0;     // conservative nominal working envelope; real supplied sink must be dry-fitted
main_sink_h = 7.0;

vision_nom_w = 31.0;
vision_nom_d = 49.0;
vision_nom_h = 32.0;

// ---------- Reference CalCam enclosure ----------
old_w = 36.0;
old_d = 54.0;
old_total_h = 34.0;
wall = 2.4;
floor_t = 2.4;
body_h = 31.0;
lid_t = old_total_h - body_h; // 3.0

lens_center_x = old_w/2;
lens_center_z = 17.0;
// The OV5640 camera module itself is about 8.5 mm square and the lens/VCM occupies most of it.
// v3 therefore does NOT use the front wall to retain the module. A separate internal backing plate
// holds the camera, so the optical opening can be generous and cannot clamp the autofocus unit.
lens_aperture_d = 11.0;

// Board is mounted with the large XIAO heatsink facing DOWN.
rail_h = 8.0;
rail_w = 1.4;
board_x0 = (old_w-xiao_w)/2;
board_y1 = old_d-wall-1.0;
board_y0 = board_y1-xiao_len;

screw_x = [4.5, old_w-4.5];
screw_y = [4.5, old_d-4.5];

// OV5640 internal adhesive backing plate.
// Max module depth = 5.6 mm. Plate face at 8.4 mm from the outer front leaves ~0.4 mm
// between the lens front and inner wall at worst-case depth, without mechanically loading VCM/AF.
cam_plate_face_y = wall + 0.4 + ov5640_total_depth + ov5640_depth_tol; // 8.4
cam_plate_t = 1.8;
cam_plate_w = 14.0;
cam_plate_top = 24.0;
cam_plate_bottom = floor_t;
fpc_notch_w = 7.0; // published center/FPC width is about 6 mm; + tolerance
fpc_notch_bottom = 20.7;

module screw_positions() {
    for (x=screw_x) for (y=screw_y) translate([x,y,0]) children();
}

module camera_backing_plate() {
    // Full-height simple plate: camera adhesive/pad bonds to its FRONT face.
    // A top-center notch lets the FPC leave upward without a tight bend; rotate the
    // camera module if necessary so its FPC exits toward this notch.
    difference() {
        translate([lens_center_x-cam_plate_w/2, cam_plate_face_y, cam_plate_bottom])
            cube([cam_plate_w, cam_plate_t, cam_plate_top-cam_plate_bottom]);
        translate([lens_center_x-fpc_notch_w/2, cam_plate_face_y-0.5, fpc_notch_bottom])
            cube([fpc_notch_w, cam_plate_t+1.0, cam_plate_top-fpc_notch_bottom+0.5]);
    }
    // Two short rear braces make the thin plate robust without enclosing the camera.
    translate([lens_center_x-cam_plate_w/2, cam_plate_face_y+cam_plate_t, cam_plate_bottom])
        cube([2.0,4.0,7.0]);
    translate([lens_center_x+cam_plate_w/2-2.0, cam_plate_face_y+cam_plate_t, cam_plate_bottom])
        cube([2.0,4.0,7.0]);
}

module old_calcam_body() {
    difference() {
        union() {
            // floor + four walls
            cube([old_w, old_d, floor_t]);
            cube([wall, old_d, body_h]);
            translate([old_w-wall,0,0]) cube([wall, old_d, body_h]);
            cube([old_w, wall, body_h]);
            translate([0,old_d-wall,0]) cube([old_w, wall, body_h]);

            // screw bosses outside the PCB envelope
            screw_positions() cylinder(h=body_h, d=5.6);

            // edge support rails: central area stays free for the large heatsink
            translate([board_x0-0.2, board_y0, floor_t]) cube([rail_w, xiao_len, rail_h]);
            translate([board_x0+xiao_w-1.2, board_y0, floor_t]) cube([rail_w, xiao_len, rail_h]);

            // front anti-slide stops (outside central heatsink area)
            translate([board_x0-0.2, board_y0-1.2, floor_t+rail_h-1.6]) cube([3.0,1.2,1.6]);
            translate([board_x0+xiao_w-2.8, board_y0-1.2, floor_t+rail_h-1.6]) cube([3.0,1.2,1.6]);

            camera_backing_plate();
        }

        // generous optical opening; camera is retained on the backing plate, not by this hole
        translate([lens_center_x, -1, lens_center_z])
            rotate([-90,0,0]) cylinder(h=wall+2, d=lens_aperture_d);

        // USB-C service notch open to the top: avoids an unsupported bridge and avoids relying
        // on an unverified exact connector Z within the published 15 mm stack envelope.
        translate([old_w/2-8.25, old_d-wall-1.0, 3.0])
            cube([16.5, wall+2.0, body_h]);

        // antenna/coax notch near rear/top
        translate([old_w-wall-1.0, old_d-14.0, body_h-3.2])
            cube([wall+2.0, 6.0, 4.2]);

        // side vents around XIAO region
        for (z=[18.0,22.0,26.0]) {
            translate([-1, 34.0, z]) cube([wall+2.0, 11.0, 1.8]);
            translate([old_w-wall-1.0, 34.0, z]) cube([wall+2.0, 11.0, 1.8]);
        }

        // floor vents under heatsink cavity
        for (x=[13.2,16.4,19.6,22.8])
            translate([x-0.9, 34.5, -0.5]) cube([1.8, 12.0, floor_t+1.0]);

        // M2.5 self-tapping pilot holes
        screw_positions() translate([0,0,floor_t-0.1]) cylinder(h=body_h-floor_t+1.0, d=2.1);
    }
}

module old_calcam_lid() {
    difference() {
        cube([old_w, old_d, lid_t]);
        screw_positions() translate([0,0,-0.5]) cylinder(h=lid_t+1.0, d=2.9);
        for (x=[10.0,14.0,18.0,22.0,26.0])
            translate([x-1.0, 34.0, -0.5]) cube([2.0,13.0,lid_t+1.0]);
        // rear cable relief aligned with USB-C top-open body notch
        translate([old_w/2-8.5, old_d-3.2, -0.5]) cube([17.0,4.0,lid_t+1.0]);
    }
}

// ---------- Common dual-camera base ----------
module strap_pair(cx, cy, span, slot_len=12.0) {
    translate([cx-span/2, cy-slot_len/2, -0.5]) cube([3.2,slot_len,4.0]);
    translate([cx+span/2-3.2, cy-slot_len/2, -0.5]) cube([3.2,slot_len,4.0]);
}

module dual_camera_base() {
    plate_w = 92.0;
    plate_d = 62.0;
    plate_h = 3.0;
    left_x0 = 5.0;
    left_cx = left_x0 + old_w/2;
    right_x0 = 54.0;
    right_cx = right_x0 + vision_nom_w/2;

    difference() {
        cube([plate_w,plate_d,plate_h]);
        for (x=[4.5,plate_w-4.5]) for (y=[4.5,plate_d-4.5])
            translate([x,y,-0.5]) cylinder(h=plate_h+1.0,d=4.5);
        // Optional straps only; no hard walls around either unit.
        strap_pair(left_cx, 20.0, old_w-4.0);
        strap_pair(right_cx, 41.0, vision_nom_w-3.0);
    }
}

// ---------- Preview only (not a replacement case) ----------
module new_vision_ai_preview() {
    color([0.92,0.92,0.92]) cube([vision_nom_w,vision_nom_d,11.0]);
    color([0.96,0.96,0.96]) translate([0,1.0,10.0]) cube([vision_nom_w,4.0,22.0]);
    color([0.08,0.08,0.08]) translate([vision_nom_w/2,0.5,21.0])
        rotate([-90,0,0]) cylinder(h=5.0,d=5.0);
}

module print_plate() {
    dual_camera_base();
    translate([100,0,0]) old_calcam_body();
    translate([100,60,0]) old_calcam_lid();
}

module assembly_preview() {
    color([0.55,0.55,0.55]) dual_camera_base();
    translate([5,4,3]) {
        color([0.22,0.22,0.22]) old_calcam_body();
        translate([0,0,body_h]) color([0.36,0.36,0.36]) old_calcam_lid();
    }
    translate([54,6.5,3]) new_vision_ai_preview();
}

if (part=="body") old_calcam_body();
else if (part=="lid") old_calcam_lid();
else if (part=="dual_base") dual_camera_base();
else if (part=="print_plate") print_plate();
else assembly_preview();
