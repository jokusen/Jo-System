# SPDX-License-Identifier: EUPL-1.2
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / "v4.3-review-archive"
SPEC = importlib.util.spec_from_file_location("jomeasure_v43_review", BASE / "verify_archive.py")
V43 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(V43)
LOCAL = "PCB04_wandler_local"
CHOSEN = "PCB04_pgnd_parallel"
REJECTED = "PCB04_wandler_return_width"
NAMES = (LOCAL, CHOSEN, REJECTED)
require = V43.require
sha = V43.sha
read_json = V43.read_json
children = V43.children


def manifest(root=ROOT):
    data = read_json(root / "SOURCE_MANIFEST.json")
    originals = data["originals"]
    require(data["status"] == "NO_GO" and len(originals) == 18, "invalid manifest")
    for rel, item in originals.items():
        p = root / rel
        require(not Path(rel).is_absolute() and p.resolve().is_relative_to(root.resolve()),
                f"invalid original path: {rel}")
        require(p.is_file() and p.stat().st_size == item["bytes"] and sha(p) == item["sha256"],
                f"original mismatch: {rel}")
    exact = {p.relative_to(root).as_posix() for sub in ("boards", "historical")
             for p in (root / sub).rglob("*") if p.is_file()}
    require(exact == set(originals), "unlisted original")
    return data


def parsed(path):
    return V43.sexpr(path.read_text(encoding="utf-8"))


def one(node, name):
    value = children(node, name)
    require(len(value) == 1, f"invalid {name}")
    return value[0][1:]


def copper(board):
    items = [t for name in ("segment", "via", "arc") for t in children(board, name)]
    result = {one(t, "uuid")[0]: t for t in items}
    require(len(result) == len(items), "duplicate copper UUID")
    return result


def footprints(board):
    items = children(board, "footprint")
    result = {x[2]: fp for fp in items for x in children(fp, "property") if x[1] == "Reference"}
    require(len(result) == len(items), "duplicate footprint")
    return result


def clipped_length(start, end, bounds):
    """Centerline length inside an open rectangle; no copper-width model."""
    low_t, high_t = 0., 1.
    for a, b, low, high in zip(start, end, bounds[:2], bounds[2:]):
        delta = b-a
        if not delta:
            if not low < a < high:
                return 0.
        else:
            enter, leave = sorted(((low-a)/delta, (high-a)/delta))
            low_t, high_t = max(low_t, enter), min(high_t, leave)
    return max(0., high_t-low_t) * math.dist(start, end)


def underbody(board, bounds):
    lengths = [clipped_length(tuple(map(float, one(t,"start"))),
                              tuple(map(float, one(t,"end"))), bounds)
               for t in children(board,"segment")]
    return sum(x > 0 for x in lengths), sum(lengths)


def geometry(board):
    """Coordinate-based track/via multiset, independent of KiCad9/10 net syntax and UUID."""
    names = {x[1]: x[2] for x in children(board, "net") if len(x) == 3}
    result = Counter()
    for t in copper(board).values():
        n = one(t, "net")[0]
        net = names.get(n, n)
        if t[0] == "segment":
            ends = tuple(sorted(tuple(map(float, one(t,k))) for k in ("start","end")))
            key = ("segment", net, one(t,"layer")[0], ends, float(one(t,"width")[0]))
        elif t[0] == "via":
            key = ("via", net, tuple(map(float, one(t,"at"))), tuple(one(t,"layers")),
                   float(one(t,"size")[0]), float(one(t,"drill")[0]))
        else:
            raise ValueError("unexpected arc")
        result[key] += 1
    return result


def verify(root=ROOT, base=BASE):
    data = manifest(root)
    V43.verify(base)
    ref = base / "review_package/PCB04.kicad_pcb"
    require(sha(ref) == data["base_board04_sha256"], "base board mismatch")
    expected = read_json(base / "review_package/board_data.json")[3]
    src = root / "boards"
    before = parsed(ref)
    boards = {n: parsed(src / (n+".kicad_pcb")) for n in NAMES}
    for n in NAMES:
        require(footprints(boards[n]) == footprints(before), f"footprints differ: {n}")
        require(V43.board_pins(src / (n+".kicad_pcb"), expected)[:2] == (38,93), f"pin count: {n}")
    a, b, c, rejected = map(copper, (before, boards[LOCAL], boards[CHOSEN], boards[REJECTED]))
    require(len(a) == 384 and len(b) == 411 and len(c) == 457, "copper counts")
    require(len(a.keys()-b.keys()) == 4 and len(b.keys()-a.keys()) == 31 and
            all(a[k] == b[k] for k in a.keys() & b.keys()), "local routing delta")
    require(b.keys() <= c.keys() and all(b[k] == c[k] for k in b) and
            len(c.keys()-b.keys()) == 46, "parallel routing delta")
    netmap = {n[1]: n[2] for n in children(boards[CHOSEN],"net")}
    added = [c[k] for k in c.keys()-b.keys()]
    require(all(t[0] == "segment" and netmap[one(t,"net")[0]] == "/PGND" and
                float(one(t,"width")[0]) == .65 for t in added), "parallel path mismatch")
    require(rejected.keys() == b.keys(), "rejected variant copper identity")
    changed = {k for k in b if b[k] != rejected[k]}
    require(changed == set(read_json(root/"historical/pgnd_width_paths.json")) and len(changed)==8,
            "rejected variant delta")
    bounds = read_json(base/"historical/layout_preflight.json")["THL_underbody"]["body_mm"]
    lengths = [underbody(board,bounds) for board in (before,boards[LOCAL],boards[CHOSEN])]
    expected_lengths = (37.44279130645217,15.417791306452171,17.93529130645217)
    require([n for n,_ in lengths] == [16,12,14] and
            all(abs(l-e)<.01 for (_,l),e in zip(lengths,expected_lengths)), "underbody length")
    report = root / "historical/reports"
    old = [read_json(report/f) for f in ("local_drc.json","pgnd_parallel_drc.json","return_width_drc.json")]
    require([len(x["violations"]) for x in old]==[0,0,12] and
            all(not x["unconnected_items"] for x in old), "historic DRC")
    return {"originals":18,"technical_positions":38,"pins":93,"footprints":42,
            "copper_items":[384,411,457],"removed_local":4,"added_local":31,"added_parallel":46,
            "underbody_mm":[round(l,6) for _,l in lengths],"historical_drc":[0,0,12],
            "release":"NO_GO"}


def native(root=ROOT, base=BASE):
    # All source execution is explicit and confined to a temporary copy.
    verify(root,base)
    with tempfile.TemporaryDirectory(prefix="jomeasure-v44-review-") as raw:
        temp = Path(raw)
        core = temp / "V4_1_manual_layout"
        work = temp / "V4_4_wandler_review"
        rp = work / "review_package"
        rp.mkdir(parents=True)
        core.mkdir()
        (work/"reports").mkdir()
        hist = root/"historical"
        shutil.copyfile(hist/"route_core.cpp.txt",core/"route_core.cpp")
        for script in ("route_wandler.py","pgnd_parallel.py"):
            shutil.copyfile(hist/(script+".txt"),work/script)
        for file in ("PCB04.kicad_pcb","PCB04.kicad_pro"):
            shutil.copyfile(base/"review_package"/file,rp/file)
        env = dict(os.environ, HOME=str(temp/"home"), XDG_CONFIG_HOME=str(temp/"config"),
                   XDG_CACHE_HOME=str(temp/"cache"),XDG_DATA_HOME=str(temp/"data"))
        def run(*args):
            return subprocess.run(args,cwd=work,env=env,check=True,timeout=120,
                                  capture_output=True,text=True).stdout.strip()
        version=run("kicad-cli","version").splitlines()[-1]
        cfg=temp/"config/kicad"/".".join(version.split(".")[:2])
        cfg.mkdir(parents=True,exist_ok=True)
        for name in ("fp-lib-table","sym-lib-table"):
            shutil.copyfile(Path("/usr/share/kicad/template")/name,cfg/name)
        run("g++","-std=c++17","-O2","-shared","-fPIC",str(core/"route_core.cpp"),
            "-o",str(core/"route_core.so"))
        for script, name in (("route_wandler.py",LOCAL),("pgnd_parallel.py",CHOSEN)):
            run(sys.executable,"-B",str(work/script))
            require(geometry(parsed(work/(name+".kicad_pcb"))) ==
                    geometry(parsed(root/"boards"/(name+".kicad_pcb"))), f"native route differs: {name}")
        # DRC only on original boards, independent of generated UUID/version.
        drc = temp/"drc"
        drc.mkdir()
        shutil.copytree(base/"review_package/JoMeasure.pretty",drc/"JoMeasure.pretty")
        shutil.copyfile(base/"review_package/fp-lib-table",drc/"fp-lib-table")
        counts=[]
        for name in NAMES:
            source=root/"boards"/(name+".kicad_pcb")
            target=drc/source.name
            shutil.copyfile(source,target)
            shutil.copyfile(root/"boards"/(CHOSEN+".kicad_pro"),target.with_suffix(".kicad_pro"))
            out=drc/(name+".json")
            run("kicad-cli","pcb","drc","--format","json","-o",str(out),str(target))
            data=read_json(out)
            require(not data["unconnected_items"],f"unconnected {name}")
            counts.append(len(data["violations"]))
        require(counts[:2]==[0,0] and counts[2]>0, "native DRC outcome")
        return {"kicad":version,"route_geometry_identical":[True,True],"native_drc":counts,"release":"NO_GO"}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Review-only original PCB04 V4.4 routing archive")
    parser.add_argument("--native",action="store_true")
    args=parser.parse_args()
    print(json.dumps(verify(),indent=2))
    if args.native:
        print(json.dumps(native(),indent=2))
