# SPDX-License-Identifier: EUPL-1.2
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parent
BASE=ROOT.parent/"v4.3-review-archive"
NAMES=("PCB02_V55","PCB03_V55")
COUNTS=((137,355,337,3),(57,142,140,2))
UUID=re.compile(rb'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def require(ok,msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def manifest(root=ROOT):
    data=read(root/"SOURCE_MANIFEST.json")
    require(data["status"]=="NO_GO" and len(data["originals"])==30,"archive manifest")
    for rel,item in data["originals"].items():
        p=root/rel
        require(not Path(rel).is_absolute() and p.resolve().is_relative_to(root.resolve()),
                f"invalid original path: {rel}")
        require(p.is_file() and p.stat().st_size==item["bytes"] and sha(p)==item["sha256"],
                f"original mismatch: {rel}")
    exact={p.relative_to(root).as_posix() for sub in ("source","native","dependencies")
           for p in (root/sub).rglob("*") if p.is_file()}
    exact|={p.name for p in root.glob("BOM*.csv")}
    exact|={"build.py.txt","board_data.json","verification.json"}
    require(exact==set(data["originals"]),"unlisted original")
    return data


def netlist_from_xml(path):
    root=ET.parse(path).getroot()
    components={c.attrib["ref"]:c.findtext("value") for c in root.findall("./components/comp")}
    pins=sorted([n.attrib["ref"],n.attrib["pin"],net.attrib["name"]]
                for net in root.findall("./nets/net") for n in net.findall("node"))
    require(len(pins)==len({tuple(p[:2]) for p in pins}),"duplicate pin")
    return {"components":components,"pins":pins}


def verify_netmap(board, master, name):
    require(master["components"]=={r:p["value"] for r,p in board.items()},f"component values: {name}")
    pins={(r,p):n for r,p,n in master["pins"]}
    expected={(r,p):n for r,part in board.items() for p,n in part["pins"].items()}
    require(len(pins)==len(master["pins"]) and pins.keys()==expected.keys(),f"pin keys: {name}")
    for key,net in expected.items():
        actual=pins[key]
        require(actual.startswith("unconnected-") if net is None else actual.lstrip("/")==net,
                f"pin net mismatch: {name} {key}")
    return len(expected),sum(n is not None for n in expected.values())


def erc_count(path):
    report=read(path)
    return dict(Counter(x["type"] for s in report["sheets"] for x in s["violations"]))


def verify(root=ROOT,base=BASE):
    data=manifest(root)
    reused=base/"review_package/board_data.json"
    require(sha(reused)==data["omitted_or_reused"]["V4_0_manual_prototype/board_data.json"],
            "reused V4.0 board data mismatch")
    boards=read(root/"board_data.json")
    masters=read(root/"physical_netlists.json")
    historical=read(root/"verification.json")
    results={}
    for i,(name,board) in enumerate(zip(NAMES,boards)):
        require(read(root/"source"/name/"Netze.json")==board,f"source map: {name}")
        resolved=read(root/"native"/name/"legacy_resolved.json")
        require(resolved=={r:{"value":v["value"],"pins":v["pins"]} for r,v in board.items()},
                f"legacy map: {name}")
        master=masters[name]
        require(master["source_sha256"]==data["omitted_or_reused"][f"V5_5_active_schematics/native/{name}/netlist.xml"],
                f"netlist source pin: {name}")
        total,connected=verify_netmap(board,master,name)
        count=COUNTS[i]
        require((len(board),total,connected)==count[:3],f"count: {name}")
        erc=erc_count(root/"native"/name/"erc.json")
        require(erc=={"power_pin_not_driven":count[3]},f"historic ERC: {name}")
        require(historical[i]=={"board":name,"positions":count[0],"connected_pins":count[2],
                                  "net_mismatches":0,"erc":erc},f"historic verification: {name}")
        results[name]={"positions":count[0],"pins":total,"connected":connected,"erc":erc}
    require(len(boards)==len(masters)==len(historical)==2,"board count")
    return {"originals":30,"boards":results,"release":"NO_GO"}


def normalize_schematic(path):
    return UUID.sub(b"<UUID>",path.read_bytes())


def native(root=ROOT,base=BASE):
    verify(root,base)
    with tempfile.TemporaryDirectory(prefix="jomeasure-v55-review-") as raw:
        temp=Path(raw)
        j=temp/"JoMeasure"
        rev=j/"revisions"
        work=rev/"V5_5_active_schematics"
        work.mkdir(parents=True)
        for version in ("V4_0_manual_prototype","V5_2_reference_amp","KiCad_V0_10_input"):
            shutil.copytree(root/"dependencies"/version,rev/version)
        (rev/"KiCad_V0_10_input/build.py.txt").rename(rev/"KiCad_V0_10_input/build.py")
        shutil.copyfile(rev/"V4_0_manual_prototype/convert_v6.py.txt",j/"convert_v6.py")
        shutil.copyfile(base/"review_package/board_data.json",rev/"V4_0_manual_prototype/board_data.json")
        shutil.copyfile(root/"build.py.txt",work/"build.py")
        env=dict(os.environ,HOME=str(temp/"home"),XDG_CONFIG_HOME=str(temp/"config"),
                 XDG_CACHE_HOME=str(temp/"cache"),XDG_DATA_HOME=str(temp/"data"))
        def run(*cmd):
            return subprocess.run(cmd,cwd=work,env=env,check=True,timeout=120,
                                  capture_output=True,text=True).stdout.strip()
        version=run("kicad-cli","version").splitlines()[-1]
        cfg=temp/"config/kicad"/".".join(version.split(".")[:2])
        cfg.mkdir(parents=True,exist_ok=True)
        for name in ("fp-lib-table","sym-lib-table"):
            shutil.copyfile(Path("/usr/share/kicad/template")/name,cfg/name)
        run(sys.executable,"-B",str(work/"build.py"))
        # Generated values, legacy outputs, symbols and project settings
        # are byte-identical; only schematic UUIDs and report metadata vary.
        same=["board_data.json","verification.json","BOM_ENTWURF.csv"]
        original=read(root/"physical_netlists.json")
        for i,name in enumerate(NAMES):
            for file in (f"JoMeasure_{name}.lib",f"{name}.sch","Netze.json"):
                same.append(f"source/{name}/{file}")
            for file in (f"JoMeasure_{name}.kicad_sym",f"{name}.kicad_pro","legacy_resolved.json","sym-lib-table"):
                same.append(f"native/{name}/{file}")
            path=f"native/{name}/{name}.kicad_sch"
            require(normalize_schematic(work/path)==normalize_schematic(root/path),f"schematic mismatch: {name}")
            xml=netlist_from_xml(work/f"native/{name}/netlist.xml")
            require(xml=={k:original[name][k] for k in ("components","pins")},f"native netlist: {name}")
            require(erc_count(work/f"native/{name}/erc.json")=={"power_pin_not_driven":COUNTS[i][3]},
                    f"native ERC count: {name}")
        for path in same:
            require(sha(work/path)==sha(root/path),f"generated byte mismatch: {path}")
        return {"kicad":version,"byte_identical_generated_outputs":len(same),
                "schematic_uuid_normalized_matches":2,"netlists_match":2,
                "unsuppressed_erc":[3,2],"release":"NO_GO"}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Review-only original V5.5 schematic archive")
    parser.add_argument("--native",action="store_true")
    args=parser.parse_args()
    print(json.dumps(verify(),indent=2))
    if args.native:
        print(json.dumps(native(),indent=2))
