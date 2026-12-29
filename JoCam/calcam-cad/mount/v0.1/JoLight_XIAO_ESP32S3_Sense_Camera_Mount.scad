/*
 JoLight AI - XIAO ESP32S3 Sense / OV3660 camera mount
 Parametric OpenSCAD source, released CC0 / public domain by request.

 Basis:
 - Seeed XIAO ESP32S3 Sense assembled electronics: 21 x 17.8 x 15 mm
 - OV3660 optical module: 8 x 8 mm lens base, ~5.3 mm optical depth

 Hardware:
 - 2x M4x25 (tilt pivots) + washers + nyloc nuts
 - 1x M4x20 clamp screw + M4 hex nut (rail clamp)
 - 2x M3x10 + M3 nuts (lens carrier)
 - 4x 4.0-4.5 mm wood screws for OSB rail

 Print recommendation: PETG, 0.20 mm layer, 4 perimeters, 30-40% infill.
*/

$fn = 48;
part = "assembly";  // cradle, lens_clip, yoke_slider, rail, antenna_clip, fit_test, assembly

// Printer/tolerance parameters
clearance = 0.40;
wall = 3.0;

// Official overall XIAO Sense dimensions (assembled board stack)
board_h = 21.0;
board_w = 17.8;
board_d = 15.0;

// Cradle geometry
cradle_w = 30;
cradle_h = 48;
back_t = 3;
rail_depth = board_d + 1.6;
inner_w = board_w + 0.8;
side_t = 3;
pivot_z = 28;
pivot_boss_d = 10;

// Lens clip / optical module
lens_base = 8.0;
lens_clear = 8.6;
lens_aperture = 7.2;
lens_plate_w = 20;
lens_plate_h = 18;
lens_plate_t = 4;

// Dovetail mounting rail
mount_rail_len = 200;
mount_rail_w = 34;
mount_base_t = 4;
dovetail_h = 6;
dovetail_bottom_w = 21;
dovetail_top_w = 17;
slider_len = 52;

module rounded_box(size=[10,10,10], r=1.5) {
    // fast Minkowski-ish rounded XY prism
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
    // across-flats -> circumscribed diameter
    cylinder(d=flat/cos(30), h=h, $fn=6, center=true);
}

module cradle() {
    difference() {
        union() {
            // back plate
            translate([0,0,cradle_h/2]) cube([cradle_w,back_t,cradle_h],center=true);

            // board side rails; open front for cooling and heat sinks
            for (sx=[-1,1]) {
                x0 = sx*(inner_w/2 + side_t/2);
                translate([x0, (rail_depth+back_t)/2, 31])
                    cube([side_t,rail_depth,27],center=true);
                // front retention lips, keep components free
                translate([sx*(inner_w/2 + side_t - 0.7), back_t+rail_depth-0.7, 31])
                    cube([1.4,1.4,27],center=true);
            }

            // bottom shelf for board stack, central gap leaves FPC/cables free
            translate([0,(rail_depth+back_t)/2,18])
                difference() {
                    cube([inner_w+2*side_t,rail_depth,3],center=true);
                    cube([9,rail_depth+1,5],center=true);
                }

            // pivot bosses
            for (sx=[-1,1])
                translate([sx*(cradle_w/2+2.5),1.5,pivot_z])
                    rotate([90,0,0]) cylinder(d=pivot_boss_d,h=7,center=true);

            // lower lens-mount spine
            translate([0,1.0,8]) cube([20,5,15],center=true);
        }

        // M4 pivot holes, coaxial X direction
        translate([0,1.5,pivot_z]) rotate([0,90,0]) cylinder(d=4.5,h=cradle_w+14,center=true);

        // vertical M3 slots for lens clip, +/- 5.5 mm X and 8 mm Z travel
        for (sx=[-1,1])
            translate([sx*6,0.5,8]) rotate([90,0,0]) capsule_slot(10,3.4,10);

        // antenna lead notch at upper-left edge
        translate([-cradle_w/2,0,42]) rotate([90,0,0]) cylinder(d=3.5,h=12,center=true);
    }
}

module lens_clip() {
    difference() {
        // thin plate with raised lens pocket surround
        union() {
            translate([0,0,lens_plate_t/2])
                rounded_box([lens_plate_w,lens_plate_h,lens_plate_t],1.5);
            translate([0,0,lens_plate_t+1.8])
                difference() {
                    cube([lens_clear+4,lens_clear+4,3.6],center=true);
                    cube([lens_clear,lens_clear,5],center=true);
                }
        }

        // front optical aperture
        translate([0,0,lens_plate_t/2]) cylinder(d=lens_aperture,h=lens_plate_t+8,center=true);

        // FPC escape slot downward from lens pocket
        translate([0,-lens_plate_h/2+2,lens_plate_t+1.8]) cube([7.4,8,5],center=true);

        // M3 mounting holes
        for (sx=[-1,1])
            translate([sx*6,0,lens_plate_t/2]) cylinder(d=3.4,h=lens_plate_t+3,center=true);

        // Nut pockets on front face (standard M3 ~5.5 mm AF)
        for (sx=[-1,1])
            translate([sx*6,0,lens_plate_t-0.8]) hex_nut_trap(5.7,2.0);
    }
}

module dovetail_male(length=mount_rail_len) {
    // printable male dovetail along X, sitting from Z=0..dovetail_h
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
        // 4 countersunk-ish OSB mounting holes
        for (x=[-82,82], y=[-12,12]) {
            translate([x,y,mount_base_t/2]) cylinder(d=4.6,h=mount_base_t+4,center=true);
            translate([x,y,mount_base_t+0.4]) cylinder(d1=9,d2=4.6,h=3,center=true);
        }
        // center marks every 20mm (shallow grooves)
        for (x=[-60,-40,-20,0,20,40,60])
            translate([x,-mount_rail_w/2+1.0,mount_base_t-0.3]) cube([0.8,2,0.8],center=true);
    }
}

module slider_body() {
    // female dovetail slider with open underside; dims defined around rail
    female_bottom = dovetail_bottom_w + 2*clearance;
    female_top = dovetail_top_w + 2*clearance;
    outer_w = 38;
    slider_h = 12;

    difference() {
        translate([0,0,slider_h/2]) rounded_box([slider_len,outer_w,slider_h],2.0);
        // female dovetail cavity, run full length; cavity is slightly larger than rail
        hull() {
            translate([0,0,mount_base_t+0.25-clearance])
                cube([slider_len+4,female_bottom,0.8],center=true);
            translate([0,0,mount_base_t+dovetail_h-0.25+clearance])
                cube([slider_len+4,female_top,0.8],center=true);
        }
        // clearance for rail base wings below dovetail
        translate([0,0,mount_base_t/2]) cube([slider_len+4,mount_rail_w+0.8,mount_base_t+0.6],center=true);

        // side M4 clamp screw tunnel
        translate([0,outer_w/2-1,7.5]) rotate([90,0,0]) cylinder(d=4.5,h=16,center=true);
        // captive M4 nut pocket accessed from outer side
        translate([0,outer_w/2-4.8,7.5]) rotate([90,0,0]) hex_nut_trap(7.2,3.6);
    }
}

module yoke_slider() {
    yoke_inner = cradle_w + 7;
    arm_t = 6;
    arm_h = 54;
    slider_h = 12;
    pivot_height = 39;
    difference() {
        union() {
            slider_body();
            // yoke arms
            for (sy=[-1,1])
                translate([0, sy*(yoke_inner/2+arm_t/2), slider_h+arm_h/2-1])
                    rounded_box([18,arm_t,arm_h],1.5);
            // cross bridge above slider for stiffness
            translate([0,0,slider_h+5]) rounded_box([18,yoke_inner+2*arm_t,8],1.5);
        }
        // M4 pivot holes through arms along Y axis
        translate([0,0,slider_h+pivot_height]) rotate([90,0,0]) cylinder(d=4.5,h=yoke_inner+2*arm_t+6,center=true);
        // broad clearance window for cradle tilt
        translate([0,0,slider_h+30]) cube([24,yoke_inner-2,42],center=true);
    }
}

module antenna_clip() {
    // Universal flat antenna/zip-tie clip: mount with M3 or wood screw
    difference() {
        translate([0,0,2]) rounded_box([35,14,4],1.5);
        // zip-tie slots
        for (x=[-10,10]) translate([x,0,0]) cube([3.5,10,8],center=true);
        // center screw
        translate([0,0,2]) cylinder(d=4.2,h=8,center=true);
    }
    // low edge rails to keep flat antenna centered
    for (y=[-1,1]) translate([0,y*6.0,4]) cube([31,2,4],center=true);
}


module fit_test() {
    // Small low-filament gauge to validate the board-stack edge clearance before printing the full cradle.
    test_h = 14;
    difference() {
        union() {
            translate([0,0,1.5]) cube([inner_w+2*side_t,rail_depth,3],center=true);
            for (sx=[-1,1]) {
                x0 = sx*(inner_w/2 + side_t/2);
                translate([x0,0,test_h/2]) cube([side_t,rail_depth,test_h],center=true);
                translate([sx*(inner_w/2 + side_t - 0.7), rail_depth/2-0.7, test_h/2])
                    cube([1.4,1.4,test_h],center=true);
            }
        }
        // center opening prevents components or FPC from touching the floor
        translate([0,0,1.5]) cube([9,rail_depth+1,5],center=true);
    }
}
module assembly() {
    // rail
    color("silver") rail();
    // yoke slider on rail center
    translate([0,0,mount_base_t+dovetail_h]) color("dimgray") yoke_slider();
    // cradle between yoke arms, rotated slightly forward for visual
    translate([0,0,mount_base_t+dovetail_h+12+39])
        rotate([8,0,0])
            color("orange") rotate([0,0,90]) cradle();
    // lens clip shown in front (visual only)
    translate([0,-18,mount_base_t+dovetail_h+12+25]) rotate([90,0,0]) color("red") lens_clip();
}

if (part=="cradle") cradle();
else if (part=="lens_clip") lens_clip();
else if (part=="yoke_slider") yoke_slider();
else if (part=="rail") rail();
else if (part=="antenna_clip") antenna_clip();
else if (part=="fit_test") fit_test();
else assembly();
