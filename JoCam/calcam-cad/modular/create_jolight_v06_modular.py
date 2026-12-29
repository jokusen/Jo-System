#!/usr/bin/env python3
"""JoLight modular camera mount v0.6 (JCI-1 interface).

CC0 / public domain.  The rail and yoke remain compatible with v0.4.
The physically validated FIRM 0.55 mm board pocket is reused as geometry.
v0.6 corrects the camera-module orientation, adds a positive guard latch,
and increases manufacturing clearance inside the proven v0.4 yoke.
"""

from __future__ import annotations

import json
import math
import shutil
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent

import cadquery as cq
from cadquery import exporters
import numpy as np
import trimesh


V04 = ROOT / "jolight_mount_v04"
OUT = None

# v0.4/JCI-1 pivot datum. Do not change without changing the yoke.
PIVOT_Y = -5.8
PIVOT_Z = 11.5
PIVOT_OUTER_W = 36.6
JCI_PLATFORM_W = 35.0
JCI_OUTER_D = 34.8
JCI_CENTER_Y = -1.25
JCI_T = 3.0
# The M4 pivot envelope stays at the proven 36.6 mm. The flat platform is
# narrowed to 35.0 mm, leaving 1.25 mm clearance per side in the 37.5 mm yoke.
PIVOT_BOSS_LENGTH = 4.8
PIVOT_CENTER_X = PIVOT_OUTER_W / 2 - PIVOT_BOSS_LENGTH / 2
PIVOT_BOSS_DIAMETER = 10.0
PIVOT_BORE = 4.5

# Three-point, keyed JCI-1 adapter pattern (M3). The two front holes leave the
# USB-C opening free; all captive nut pockets remain closed by at least 0.35 mm.
JCI_HOLES = [(-9.5, 12.5), (9.5, 12.5), (0.0, -15.0)]
M3_CLEARANCE = 3.4
M3_NUT_AF = 5.7

# Official Seeed STEP datum after mapping the model into JoLight coordinates.
LENS_CENTER_Y = 6.95
CAMERA_PCB_TOP_Z = 11.5


def cq_box(x, y, z, cx=0.0, cy=0.0, cz=None):
    if cz is None:
        cz = z / 2
    return cq.Workplane("XY").box(x, y, z).translate((cx, cy, cz))


def axis_x_cylinder(diameter, length, cx, cy, cz):
    return (
        cq.Workplane("YZ")
        .circle(diameter / 2)
        .extrude(length / 2, both=True)
        .translate((cx, cy, cz))
    )


def vertical_cylinder(diameter, height, cx, cy, z0=0.0):
    return cq.Workplane("XY").center(cx, cy).circle(diameter / 2).extrude(height).translate((0, 0, z0))


def hex_prism(flat, height, cx, cy, z0=0.0):
    radius = flat / math.sqrt(3)
    return (
        cq.Workplane("XY")
        .center(cx, cy)
        .polygon(6, 2 * radius)
        .extrude(height)
        .translate((0, 0, z0))
    )


def jci_base():
    # Perimeter platform; the camera insert drops into the opening so the
    # v0.4 optical height is retained instead of being raised by the adapter.
    base = cq_box(JCI_PLATFORM_W, JCI_OUTER_D, JCI_T, cy=JCI_CENTER_Y)
    opening = cq_box(26.2, 19.9, JCI_T + 2, cy=JCI_CENTER_Y, cz=JCI_T / 2)
    part = base.cut(opening)

    # Pivot pillars connect the thin interface frame to the proven M4 bosses.
    for sx in (-1, 1):
        x = sx * PIVOT_CENTER_X
        pillar = cq_box(PIVOT_BOSS_LENGTH, 10.0, PIVOT_Z, cx=x, cy=PIVOT_Y)
        boss = axis_x_cylinder(PIVOT_BOSS_DIAMETER, PIVOT_BOSS_LENGTH, x, PIVOT_Y, PIVOT_Z)
        part = part.union(pillar).union(boss)

    bore = axis_x_cylinder(PIVOT_BORE, 48.0, 0.0, PIVOT_Y, PIVOT_Z)
    part = part.cut(bore)

    # M3 through holes plus captive nut pockets open at the print-bed side.
    for x, y in JCI_HOLES:
        part = part.cut(vertical_cylinder(M3_CLEARANCE, JCI_T + 4, x, y, -1.0))
        part = part.cut(hex_prism(M3_NUT_AF, 2.55, x, y, -0.01))
    return part.clean()


def universal_camera_plate():
    # Editable fallback for future cameras: JCI-1 screws plus strap/clamp slots.
    part = cq_box(JCI_PLATFORM_W, JCI_OUTER_D, 3.0, cy=JCI_CENTER_Y)
    for x, y in JCI_HOLES:
        part = part.cut(vertical_cylinder(M3_CLEARANCE, 5.0, x, y, -1.0))

    # Two longitudinal and two transverse 4 mm slots for adjustable pads,
    # cable ties or later printed clamp blocks.
    for x in (-9.5, 9.5):
        slot = cq.Workplane("XY").center(x, -2.0).slot2D(14.0, 4.0, 90).extrude(5.0).translate((0, 0, -1.0))
        part = part.cut(slot)
    for y in (-9.0, 8.0):
        slot = cq.Workplane("XY").center(0.0, y).slot2D(12.0, 4.0, 0).extrude(5.0).translate((0, 0, -1.0))
        part = part.cut(slot)
    return part.clean()


def guard_cap(pad_bottom_z: float):
    """Skeletal OV3660 guard with a positive snap into the insert grooves.

    pad_bottom_z is the installed Z height of the four non-loading stop pads.
    Official STEP geometry places the camera PCB top near Z=11.5 after the
    main board is seated on the 3 mm v0.4 pads.
    """
    top_z0 = 20.0
    top_t = 2.0
    # A small lens ring and two side beams replace v0.5's airflow-blocking plate.
    ring = cq_box(17.0, 17.0, top_t, cy=LENS_CENTER_Y, cz=top_z0 + top_t / 2)
    optic = cq_box(12.0, 12.0, top_t + 3, cy=LENS_CENTER_Y, cz=top_z0 + top_t / 2)
    part = ring.cut(optic)
    for sx in (-1, 1):
        part = part.union(cq_box(5.0, 3.5, top_t, cx=sx * 10.8, cy=LENS_CENTER_Y,
                                 cz=top_z0 + top_t / 2))

    # Side arms enter with 0.4 mm clearance and snap into shallow exterior
    # grooves. The FIRM pocket's validated inner faces remain untouched.
    arm_inner = 13.1
    arm_t = 1.5
    arm_h = 6.2
    arm_d = 8.0
    arm_y = 4.0
    arm_cz = top_z0 - arm_h / 2
    for sx in (-1, 1):
        arm_x = sx * (arm_inner + arm_t / 2)
        part = part.union(cq_box(arm_t, arm_d, arm_h, cx=arm_x, cy=arm_y, cz=arm_cz))
        nub_x = sx * (arm_inner - 0.35)
        part = part.union(cq_box(0.70, 7.0, 1.0, cx=nub_x, cy=arm_y, cz=17.8))

    # Four slim, deliberately non-preloaded stop pads. Their positions are
    # derived from the official Seeed STEP model relative to the lens centre.
    # They only touch the camera PCB if it starts to lift away from its seat.
    pad_xy = [
        (-4.8, LENS_CENTER_Y - 7.0),
        (4.8, LENS_CENTER_Y - 7.0),
        (-4.8, LENS_CENTER_Y + 5.0),
        (4.8, LENS_CENTER_Y + 5.0),
    ]
    pad_size = 1.35
    pad_h = top_z0 - pad_bottom_z
    for x, y in pad_xy:
        part = part.union(cq_box(pad_size, pad_size, pad_h, cx=x, cy=y, cz=pad_bottom_z + pad_h / 2))

    # The two front stops sit inside the large optical cutout. Short corner
    # bridges fuse them to the ring while remaining outside the useful cone.
    for sx in (-1, 1):
        part = part.union(cq_box(2.2, pad_size, 1.2, cx=sx * 5.55,
                                 cy=LENS_CENTER_Y + 5.0, cz=19.7))

    # Short guide fences outside the module outline limit lateral travel while
    # preserving a centre opening for the optical housing and FPC path.
    fence_bottom = pad_bottom_z - 0.7
    fence_h = top_z0 - fence_bottom
    for sx in (-1, 1):
        part = part.union(cq_box(1.0, 10.5, fence_h, cx=sx * 6.8,
                                 cy=LENS_CENTER_Y - 1.0, cz=fence_bottom + fence_h / 2))
    # The official model shows the flex running rearward (-Y), so that side is
    # deliberately open. A front fence limits motion without touching the FPC.
    part = part.union(cq_box(11.8, 1.0, fence_h, cy=LENS_CENTER_Y + 7.6,
                             cz=fence_bottom + fence_h / 2))
    return part.clean()


def cq_to_trimesh(shape: cq.Workplane, stl_path: Path, step_path: Path | None = None):
    exporters.export(shape, str(stl_path), tolerance=0.045, angularTolerance=0.12)
    if step_path is not None:
        exporters.export(shape, str(step_path))
    return trimesh.load_mesh(stl_path, process=True)


def tm_box(extents, center):
    m = trimesh.creation.box(extents=extents)
    m.apply_translation(center)
    return m


def tm_cylinder(radius, height, center):
    m = trimesh.creation.cylinder(radius=radius, height=height, sections=48)
    m.apply_translation(center)
    return m


def xiao_insert_from_validated_cradle():
    """Reuse the tested FIRM pocket, then add ears and external latch grooves."""
    cradle = trimesh.load_mesh(V04 / "JoLight_cradle_v0.4_FIRM_0.55.stl", process=True)

    # Keep the entire board pocket and rear bridge but remove old pivot bosses.
    clip = tm_box((26.0, 44.0, 44.0), (0.0, 0.0, 20.0))
    insert = trimesh.boolean.intersection([cradle, clip], engine="manifold")

    # Two separated front tabs keep a 14 mm clear USB-C corridor. Their inner
    # edges overlap only the outside of the validated side walls.
    left_ear = tm_box((5.8, 8.0, 2.0), (-9.9, 11.2, 4.0))
    right_ear = tm_box((5.8, 8.0, 2.0), (9.9, 11.2, 4.0))
    # Keyed rear tongue prevents a 180-degree installation mistake.
    # It overlaps the low rear cross-member between Y=-8.3 and -5.3.
    rear_ear = tm_box((10.0, 10.4, 2.0), (0.0, -13.0, 4.0))
    insert = trimesh.boolean.union([insert, left_ear, right_ear, rear_ear], engine="manifold")

    # Positive guard latch: 0.475 mm-deep grooves only on the outer surfaces.
    # The board-facing FIRM geometry starts at X=+/-9.3 mm and is unchanged.
    grooves = [
        tm_box((0.55, 7.5, 1.3), (-12.5, 4.0, 17.8)),
        tm_box((0.55, 7.5, 1.3), (12.5, 4.0, 17.8)),
    ]
    groove_union = trimesh.boolean.union(grooves, engine="manifold")
    insert = trimesh.boolean.difference([insert, groove_union], engine="manifold")

    holes = []
    for x, y in JCI_HOLES:
        holes.append(tm_cylinder(M3_CLEARANCE / 2, 8.0, (x, y, 4.0)))
    hole_union = trimesh.boolean.union(holes, engine="manifold")
    insert = trimesh.boolean.difference([insert, hole_union], engine="manifold")
    insert.remove_unreferenced_vertices()
    return insert


def mesh_report(path: Path):
    mesh = trimesh.load_mesh(path, process=True)
    return {
        "file": path.name,
        "watertight": bool(mesh.is_watertight),
        "body_count": int(len(mesh.split(only_watertight=False))),
        "volume_mm3": round(float(mesh.volume), 3),
        "extents_mm": [round(float(v), 3) for v in mesh.extents],
        "bounds_mm": [[round(float(v), 3) for v in row] for row in mesh.bounds],
        "faces": int(len(mesh.faces)),
    }


def intersection_volume(a: trimesh.Trimesh, b: trimesh.Trimesh) -> float:
    result = trimesh.boolean.intersection([a, b], engine="manifold")
    return 0.0 if result is None else round(float(result.volume), 6)


def build(out):
    global OUT
    OUT = Path(out)
    OUT.mkdir(parents=False, exist_ok=False)
    produced = []
    guard_paths = []

    base_stl = OUT / "JoLight_JCI1_tilt_base_v0.6.stl"
    base_step = OUT / "JoLight_JCI1_tilt_base_v0.6.step"
    cq_to_trimesh(jci_base(), base_stl, base_step)
    produced.append(base_stl)

    plate_stl = OUT / "JoLight_JCI1_universal_camera_plate_v0.6.stl"
    plate_step = OUT / "JoLight_JCI1_universal_camera_plate_v0.6.step"
    cq_to_trimesh(universal_camera_plate(), plate_stl, plate_step)
    produced.append(plate_stl)

    insert_stl = OUT / "JoLight_XIAO_insert_v0.6_FIRM_0.55.stl"
    insert = xiao_insert_from_validated_cradle()
    insert.export(insert_stl)
    produced.append(insert_stl)

    guard_variants = [
        ("SAFE_1.0", 12.5),
        ("NOMINAL_0.5", 12.0),
    ]
    for label, z in guard_variants:
        stl = OUT / f"JoLight_OV3660_module_guard_v0.6_{label}.stl"
        step = OUT / f"JoLight_OV3660_module_guard_v0.6_{label}.step"
        cq_to_trimesh(guard_cap(z), stl, step)
        produced.append(stl)
        guard_paths.append((label, stl))

    # Reuse validated/non-camera components without geometrical changes.
    reuse = {
        "JoLight_rail_v0.4.stl": "JoLight_rail_v0.6_COMPATIBLE.stl",
        "JoLight_yoke_slider_v0.4.stl": "JoLight_yoke_slider_v0.6_COMPATIBLE.stl",
        "JoLight_antenna_clip_v0.4.stl": "JoLight_antenna_clip_v0.6_COMPATIBLE.stl",
        "JoLight_retention_test_v0.4_FIRM_0.55.stl": "JoLight_retention_test_v0.6_FIRM_0.55.stl",
    }
    for source, destination in reuse.items():
        shutil.copy2(V04 / source, OUT / destination)
        produced.append(OUT / destination)

    base_mesh = trimesh.load_mesh(base_stl, process=True)
    insert_mesh = trimesh.load_mesh(insert_stl, process=True)
    yoke_mesh = trimesh.load_mesh(OUT / "JoLight_yoke_slider_v0.6_COMPATIBLE.stl", process=True)
    tilt_checks = []
    for angle in (-10.0, 0.0, 22.1):
        moved_base = base_mesh.copy()
        moved_insert = insert_mesh.copy()
        for mesh in (moved_base, moved_insert):
            mesh.apply_translation((0.0, 0.0, 39.5))
            if angle:
                mesh.apply_transform(
                    trimesh.transformations.rotation_matrix(
                        math.radians(angle), (1, 0, 0), point=(0.0, PIVOT_Y, 51.0)
                    )
                )
        tilt_checks.append(
            {
                "angle_deg": angle,
                "yoke_base_overlap_mm3": intersection_volume(yoke_mesh, moved_base),
                "yoke_insert_overlap_mm3": intersection_volume(yoke_mesh, moved_insert),
            }
        )

    # Conservative installed envelopes derived from the official Seeed STEP.
    # Using the PCB bounding box is stricter than testing only its outline.
    camera_pcb_proxy = tm_box((11.18, 15.06, 1.65), (-0.1767, 6.06, 10.675))
    lens_proxy = tm_box((8.0, 8.0, 5.76), (0.0, LENS_CENTER_Y, 14.08))
    guard_checks = []
    for label, path in guard_paths:
        guard_mesh = trimesh.load_mesh(path, process=True)
        guard_checks.append(
            {
                "variant": label,
                "insert_guard_overlap_mm3": intersection_volume(insert_mesh, guard_mesh),
                "camera_pcb_envelope_overlap_mm3": intersection_volume(camera_pcb_proxy, guard_mesh),
                "lens_envelope_overlap_mm3": intersection_volume(lens_proxy, guard_mesh),
            }
        )

    report = {
        "version": "0.6-PROTOTYPE",
        "interface": "JCI-1",
        "status": "CAD checked; revised JCI and positive-latch guard require real print validation",
        "meshes": [mesh_report(p) for p in produced],
        "interface_checks": {
            "base_insert_overlap_mm3": intersection_volume(base_mesh, insert_mesh),
            "yoke_side_clearance_each_mm": 1.25,
            "usb_clear_corridor_mm": 14.0,
            "tilt_checks": tilt_checks,
            "guard_checks": guard_checks,
        },
        "official_step_reference": {
            "camera_pcb_mm": [11.18, 15.06, 1.65],
            "camera_pcb_top_installed_z_mm": CAMERA_PCB_TOP_Z,
            "lens_center_holder_y_mm": LENS_CENTER_Y,
            "lens_envelope_mm": [8.0, 8.0, 5.76],
            "guard_optical_opening_mm": [12.0, 12.0],
            "minimum_nut_pocket_wall_mm": 0.359,
            "open_flex_direction": "rear / negative Y",
            "guard_stop_clearances_mm": {
                "SAFE_1.0": 1.0,
                "NOMINAL_0.5": 0.5,
            },
            "optional_soft_pad_thickness_mm": 0.5,
        },
    }
    (OUT / "mesh_audit_v0.6.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate archived CAD into a new directory")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = build(args.out)
    print(json.dumps(result, indent=2))
