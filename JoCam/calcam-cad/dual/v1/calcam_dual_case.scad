// JoLight CalCam dual-camera mechanical set
// Old/reference CalCam: XIAO ESP32-S3 Sense + OV5640
// New/candidate camera: Seeed XIAO Vision AI Camera keeps its factory 3D-printed enclosure.
// Units: mm
// Designed from published envelopes with conservative print clearances.

$fn = 64;
part = "body"; // body | lid | dual_base | print_plate | assembly_preview

// Published camera envelopes
old_w = 31;
old_d = 49;
old_h_total = 32;
new_w_nom = 31;
new_d_nom = 49;
new_h_nom = 32;

wall = 2.2;
floor_t = 2.2;
body_h = 29;
lid_t = old_h_total - body_h; // 3 mm

// XIAO ESP32-S3 Sense published envelope with expansion board: 21 x 17.8 x 15 mm
xiao_len = 21;
xiao_w = 17.8;
xiao_stack_h = 15;
board_clear = 1.2;

// OV5640 camera module drawing: ~8.5 mm square camera head, lens barrel ~7.4 mm
camera_head = 8.5;
camera_pocket = 9.6;
lens_aperture_d = 9.0;
lens_center_z = 16;

screw_x = [3.5, old_w-3.5];
screw_y = [3.5, old_d-3.5];

module screw_positions() {
    for (x=screw_x) for (y=screw_y) translate([x,y,0]) children();
}

module old_calcam_body() {
    difference() {
        union() {
            // simple open-top shell
            cube([old_w, old_d, floor_t]);
            cube([wall, old_d, body_h]);
            translate([old_w-wall,0,0]) cube([wall, old_d, body_h]);
            cube([old_w, wall, body_h]);
            translate([0,old_d-wall,0]) cube([old_w, wall, body_h]);

            // corner screw bosses
            screw_positions() cylinder(h=body_h, d=5.4);

            // low board guide rails. Board lies flat with USB-C toward rear wall.
            board_x0 = (old_w - (xiao_w + board_clear))/2;
            board_y0 = old_d - wall - xiao_len - 1.4;
            translate([board_x0-1.0, board_y0, floor_t]) cube([1.2, xiao_len, 2.0]);
            translate([board_x0+xiao_w+board_clear-0.2, board_y0, floor_t]) cube([1.2, xiao_len, 2.0]);
            // short front stops, leaving middle free for components/flex
            translate([board_x0-1.0, board_y0-1.1, floor_t]) cube([4.0,1.2,2.0]);
            translate([board_x0+xiao_w+board_clear-2.8, board_y0-1.1, floor_t]) cube([4.0,1.2,2.0]);
        }

        // OV5640 lens opening through the front wall
        translate([old_w/2, -1, lens_center_z])
            rotate([-90,0,0]) cylinder(h=wall+2, d=lens_aperture_d);

        // shallow locating pocket on inside front wall for the ~8.5 mm camera head.
        // Existing module adhesive can bond the module to this flat pocket.
        translate([old_w/2-camera_pocket/2, wall-1.05, lens_center_z-camera_pocket/2])
            cube([camera_pocket, 1.15, camera_pocket]);

        // generous USB-C rear access
        translate([old_w/2-7.2, old_d-wall-1, 2.2]) cube([14.4, wall+2, 8.2]);

        // side antenna/coax exit near rear; doubles as a small vent
        translate([old_w-wall-1, old_d-13, 9]) cube([wall+2, 8, 4.5]);

        // side ventilation slots above board/heatsink region
        for (z=[18,22,26]) {
            translate([-1, 31, z]) cube([wall+2, 10, 1.6]);
            translate([old_w-wall-1, 31, z]) cube([wall+2, 10, 1.6]);
        }

        // M2.5 self-tapping pilot holes
        screw_positions() translate([0,0,floor_t-0.1]) cylinder(h=body_h-floor_t+1, d=2.05);
    }
}

module old_calcam_lid() {
    difference() {
        cube([old_w, old_d, lid_t]);
        // M2.5 clearance holes
        screw_positions() translate([0,0,-0.5]) cylinder(h=lid_t+1, d=2.9);

        // ventilation above XIAO/heatsink. Four simple slots.
        for (x=[8.0,12.8,17.6,22.4])
            translate([x-1.1, 28, -0.5]) cube([2.2, 15, lid_t+1]);
    }
}

// Tiny corner stop; low enough not to cover ports/vents.
module corner_stop(x,y,sx,sy) {
    h=4.0;
    t=2.0;
    arm=6.0;
    // Two overlapping bars form a manifold L-stop. The stop sits mostly outside
    // the nominal camera footprint so the published envelope keeps its clearance.
    hx0 = sx>0 ? x-t : x-arm;
    hy0 = sy>0 ? y-t : y;
    vx0 = sx>0 ? x-t : x;
    vy0 = sy>0 ? y-t : y-arm;
    translate([hx0,hy0,2.8]) cube([arm+t,t,h]);
    translate([vx0,vy0,2.8]) cube([t,arm+t,h]);
}

module dual_camera_base() {
    plate_w = 76;
    plate_d = 57;
    plate_h = 3;
    fit_w = 32.2; // 1.2 mm total allowance over nominal 31 mm early-build case width
    fit_d = 50.2; // 1.2 mm total allowance over nominal 49 mm depth
    gap = 5.0;
    x1 = (plate_w - (2*fit_w + gap))/2;
    x2 = x1 + fit_w + gap;
    y0 = (plate_d-fit_d)/2;

    difference() {
        union() {
            cube([plate_w,plate_d,plate_h]);

            // low corner locators for reference camera
            corner_stop(x1, y0, +1,+1);
            corner_stop(x1+fit_w, y0, -1,+1);
            corner_stop(x1, y0+fit_d, +1,-1);
            corner_stop(x1+fit_w, y0+fit_d, -1,-1);

            // low corner locators for factory Vision AI enclosure
            corner_stop(x2, y0, +1,+1);
            corner_stop(x2+fit_w, y0, -1,+1);
            corner_stop(x2, y0+fit_d, +1,-1);
            corner_stop(x2+fit_w, y0+fit_d, -1,-1);
        }

        // Four M4.5 mounting holes to screw the plate to a test rig/wood/adapter.
        for (x=[4.5,plate_w-4.5]) for (y=[4.5,plate_d-4.5])
            translate([x,y,-0.5]) cylinder(h=plate_h+1, d=4.5);

        // Optional 10 mm strap slots for each camera. Leave unused if friction/tape is enough.
        for (cx=[x1+fit_w/2, x2+fit_w/2]) {
            translate([cx-fit_w/2+2.0, plate_d/2-5.5, -0.5]) cube([3.2,11,plate_h+1]);
            translate([cx+fit_w/2-5.2, plate_d/2-5.5, -0.5]) cube([3.2,11,plate_h+1]);
        }
    }
}

module print_plate() {
    // All printable pieces laid out flat for a typical 220 x 220 mm FDM bed.
    dual_camera_base();
    translate([84,0,0]) old_calcam_body();
    translate([84,55,0]) old_calcam_lid();
}

module assembly_preview() {
    color("gray") dual_camera_base();
    // printed old CalCam case on left
    translate([5.3,4,3]) color([0.25,0.25,0.25]) old_calcam_body();
    translate([5.3,4,3+body_h]) color([0.4,0.4,0.4]) old_calcam_lid();
    // nominal bounding box for factory Vision AI enclosure only (not printable part)
    translate([39.8,4.6,3]) color([0.9,0.9,0.9,0.45]) cube([new_w_nom,new_d_nom,new_h_nom]);
}

if (part=="body") old_calcam_body();
else if (part=="lid") old_calcam_lid();
else if (part=="dual_base") dual_camera_base();
else if (part=="print_plate") print_plate();
else assembly_preview();
