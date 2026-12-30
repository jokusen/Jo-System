# SPDX-License-Identifier: EUPL-1.2
"""Review-only verifier for the original V5.6 candidate, never a build approval."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parent
BASE=ROOT.parent/"v5.5-active-schematic-review"
NAMES=("PCB02_V56","PCB03_V56")
BASE_NAMES=("PCB02_V55","PCB03_V55")
COUNTS=((137,355,337,18),(59,146,144,2))
DELTAS=({"K2","K3","Q3","R72","R73","U4"},{"C8","D7","D8","K1","R25","R27","U2","U3"})
UUID=re.compile(rb'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
BASE_MANIFEST="e3944feabb2216fad76ab19a68002c4a148a806699962aa1c13c79f89494e340"
PINNED_EXECUTABLES={
    "build_candidate.py.txt":"a908c0cddaa85110eadfd4465add8ab2e235b0e275b91b12717f0f30e3c1c3e9",
    "check_candidate.py.txt":"2f18fb76d0438a38b3d251c3601b8eac1a3d34efe5f728ccd961f0d8899ce6a9",
    "dependencies/KiCad_V0_10_input/build.py.txt":"0e5b143daf01053feecc3ff711caddcf7285254fba62b7cb5a3e763f76d33635",
    "dependencies/V4_0_manual_prototype/convert_v6.py.txt":"0457ce0f2801a274c1ebee8e27dfe27f30803d23d7337eb3f35a0bfd9575df85",
}


def require(ok,msg):
    if not ok:raise ValueError(msg)


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def unique_pairs(items):
    result={}
    for key,value in items:
        require(key not in result,"duplicate JSON key")
        result[key]=value
    return result


def read(path):
    def invalid(_):raise ValueError("nonfinite JSON value")
    return json.loads(path.read_text(encoding="utf-8"),object_pairs_hook=unique_pairs,parse_constant=invalid)


def _safe_file(root,rel):
    path=root/rel
    require(not Path(rel).is_absolute() and ".." not in Path(rel).parts
            and path.resolve().is_relative_to(root.resolve()),"invalid original path")
    require(stat.S_ISREG(path.lstat().st_mode) and not path.is_symlink(),
            "original must be a regular file")
    return path


def _check_originals(root,entries):
    for rel,item in entries.items():
        p=_safe_file(root,rel)
        require(p.stat().st_size==item["bytes"] and sha(p)==item["sha256"],
                "original mismatch: "+rel)


def manifest(root=ROOT):
    data=read(root/"SOURCE_MANIFEST.json")
    require(data["status"]=="NO_GO" and len(data["originals"])==28,"archive manifest")
    for rel in data["originals"]:
        # Check all path shapes before accessing any entries.
        require(not Path(rel).is_absolute() and ".." not in Path(rel).parts,
                "invalid original path")
    _check_originals(root,data["originals"])
    actual={p.relative_to(root).as_posix() for sub in ("source","native","evidence")
            for p in (root/sub).rglob("*") if p.is_file()}
    actual|={p.name for p in root.glob("BOM*.csv")}
    actual|={"board_data.json","verification.json","build_candidate.py.txt","check_candidate.py.txt","verify_artifacts.py.txt"}
    require(actual==set(data["originals"]),"unlisted original")
    require(sha(root/"physical_netlists.json")==data["normalized_netlist_sha256"],"normalized netlist mismatch")
    require(data["base_manifest_sha256"]==BASE_MANIFEST,"base manifest pin")
    return data


def _base_manifest(base):
    require(sha(base/"SOURCE_MANIFEST.json")==BASE_MANIFEST,"V5.5 manifest pin")
    data=read(base/"SOURCE_MANIFEST.json")
    require(data["status"]=="NO_GO" and len(data["originals"])==30,"V5.5 historical manifest")
    _check_originals(base,data["originals"])
    return data


def netlist_from_xml(path):
    root=ET.parse(path).getroot()
    nodes=root.findall("./components/comp")
    components={c.attrib["ref"]:c.findtext("value") for c in nodes}
    require(len(nodes)==len(components),"duplicate components")
    pins=sorted([n.attrib["ref"],n.attrib["pin"],net.attrib["name"]]
                for net in root.findall("./nets/net") for n in net.findall("node"))
    require(len(pins)==len({tuple(p[:2]) for p in pins}),"duplicate pin")
    return {"components":components,"pins":pins}


def verify_netmap(board,master):
    require(master["components"]=={r:p["value"] for r,p in board.items()},"component values")
    pins={(r,p):n for r,p,n in master["pins"]}
    expected={(r,p):n for r,part in board.items() for p,n in part["pins"].items()}
    require(len(pins)==len(master["pins"]) and pins.keys()==expected.keys(),"pin keys")
    for key,net in expected.items():
        actual=pins[key]
        require(isinstance(actual,str) and (actual.startswith("unconnected-") if net is None
                else actual.lstrip("/")==net),"pin net mismatch")
    return len(expected),sum(n is not None for n in expected.values())


def erc_count(path):
    data=read(path)
    return dict(Counter(v["type"] for sheet in data["sheets"] for v in sheet["violations"]))


def _csv(path):
    with path.open(encoding="utf-8-sig",newline="") as src:
        return list(csv.DictReader(src,delimiter=";"))


def verify_bom(root,base,boards):
    lines=_csv(root/"BOM_GESAMT_POSITIONEN.csv")
    old=[r for r in _csv(base/"BOM_GESAMT_POSITIONEN.csv") if r["PCB"]=="PCB01"]
    desired=old+[dict(PCB=name,Ref=ref,Wert_MPN_Kandidat=comp["value"],Symbol=comp["symbol"],Status="HOLD")
                 for name,board in zip(("PCB02","PCB03"),boards) for ref,comp in board.items()]
    require(lines==desired,"BOM positions mismatch")
    require(len(lines)==len({(r["PCB"],r["Ref"]) for r in lines}),"duplicate BOM reference")
    groups=defaultdict(list)
    for row in lines:
        groups[(row["Wert_MPN_Kandidat"],row["Symbol"],row["Status"])].append(row["PCB"]+":"+row["Ref"])
    grouped=_csv(root/"BOM_GESAMT_GRUPPIERT.csv")
    expected=[dict(Wert_MPN_Kandidat=k[0],Symbol=k[1],Status=k[2],Menge=str(len(refs)),Positionen=" ".join(refs))
              for k,refs in groups.items()]
    require(grouped==expected,"BOM groups mismatch")
    dnp=sum("DNP" in r["Wert_MPN_Kandidat"].upper() for r in lines)
    require((len(lines),dnp)==(236,12),"BOM counts")
    return {"positions":len(lines),"active":len(lines)-dnp,"dnp":dnp}


def uv_corners():
    """Original limited static corner equation, not a physical UV threshold proof."""
    return [dict(V5=v5,R18=r18,R19=r19,R20=r20,R21=r21,offset=off,
                 trip_V=(v5*r21/(r20+r21)+off)*(r18+r19)/r19)
            for v5,r18,r19,r20,r21,off in itertools.product(
                [4.75,5.25],[99000,101000],[19800,20200],[14850,15150],[34650,35350],[-.0055,.0055])]


def _pinned(path,key):
    require(sha(path)==PINNED_EXECUTABLES[key],"executable source pin mismatch")
    return path


def _run_contracts(root,base):
    with tempfile.TemporaryDirectory(prefix="jomeasure-v56-analytic-") as raw:
        temp=Path(raw)
        script=temp/"check_candidate.py"
        shutil.copyfile(_pinned(root/"check_candidate.py.txt","check_candidate.py.txt"),script)
        # Run only the inspected, hash-pinned original analytical checker.
        # It reads board_data.json; all inputs are historical local copies.
        results=[]
        for source,label,code,count in ((base,"red",1,4),(root,"green",0,6)):
            target=temp/label
            target.mkdir()
            shutil.copyfile(source/"board_data.json",target/"board_data.json")
            env=dict(os.environ,HOME=str(temp),PYTHONDONTWRITEBYTECODE="1")
            run=subprocess.run([sys.executable,"-I","-B",str(script),str(target)],cwd=temp,env=env,
                               timeout=15,capture_output=True,text=True)
            require(run.returncode==code,"analytical contract exit mismatch")
            actual=json.loads(run.stdout,object_pairs_hook=unique_pairs)
            require(actual==read(root/"evidence"/f"contract_{label}.json")
                    and len(actual)==count and all(x["pass_check"] is (code==0) for x in actual),
                    "analytical contract mismatch")
            results.append(len(actual))
        return results


def verify(root=ROOT,base=BASE):
    data=manifest(root)
    _base_manifest(base)
    boards=read(root/"board_data.json")
    old=read(base/"board_data.json")
    masters=read(root/"physical_netlists.json")
    historic=read(root/"verification.json")
    require(len(boards)==len(old)==len(historic)==2 and set(masters)==set(NAMES),"board count")
    result={};changed=0
    for i,(name,board) in enumerate(zip(NAMES,boards)):
        require(read(root/"source"/name/"Netze.json")==board,"legacy source map")
        resolved=read(root/"native"/name/"legacy_resolved.json")
        require(resolved=={r:{"value":v["value"],"pins":v["pins"]} for r,v in board.items()},"resolved legacy map")
        master=masters[name]
        require(master["source_sha256"]==data["normalized_original_netlists"][name],"XML source pin")
        total,connected=verify_netmap(board,master)
        count=COUNTS[i]
        require((len(board),total,connected,total-connected)==count,"board count mismatch")
        erc=erc_count(root/"native"/name/"erc.json")
        require(erc=={"power_pin_not_driven":3},"unsuppressed ERC mismatch")
        require(historic[i]=={"board":name,"positions":count[0],"connected_pins":count[2],
                             "no_connect_pins":count[3],"net_mismatches":0,"extra_pins":0,"erc":erc},
                "historical verification mismatch")
        delta={r for r in old[i].keys()|board.keys() if old[i].get(r)!=board.get(r)}
        require(delta==DELTAS[i],"unexpected reference delta")
        changed+=len(delta)
        result[name]={"positions":count[0],"pins":total,"connected":connected,
                      "no_connect":total-connected,"erc":erc}
    m,a=boards
    # The original failure counterexample remains open: an externally held
    # START/ON contact parallels the released hold contact. This is a net
    # topology check only, not a relay behavior or timing simulation.
    require(a["J8"]["pins"]["2"]==a["K1"]["pins"]["6"]=="AFTER_STOP" and
            a["J8"]["pins"]["3"]==a["K1"]["pins"]["5"]=="HOLD" and
            m["J8"]["pins"]["2"]==m["K3"]["pins"]["3"]=="P48_AFTER_OFF" and
            m["J8"]["pins"]["3"]==m["K3"]["pins"]["4"]=="P48_ENABLE24",
            "held-start counterexample topology mismatch")
    with (root/"evidence/UV_CORNERS.csv").open(newline="",encoding="utf-8") as src:
        original=list(csv.DictReader(src))
    independent=uv_corners()
    require(original==[{k:str(v) for k,v in row.items()} for row in independent],"UV corner mismatch")
    red,green=_run_contracts(root,base)
    return {"originals":len(data["originals"]),"boards":result,"changed_references":changed,
            "bom":verify_bom(root,base,boards),
            "analytical_checks":{"baseline_failed":red,"candidate_passed":green,"uv_corners":len(independent)},
            "held_start_restart_risk":True,"release":"NO_GO","fabrication_approved":False}


def normalize_schematic(path):
    return UUID.sub(b"<UUID>",path.read_bytes())


def native(root=ROOT,base=BASE):
    """Regenerate the original review artifacts only in a new temporary tree."""
    verify(root,base)
    with tempfile.TemporaryDirectory(prefix="jomeasure-v56-review-") as raw:
        temp=Path(raw)
        jo=temp/"JoMeasure"
        rev=jo/"revisions"
        work=rev/"V5_6_protection_cost_review"
        source=rev/"V5_5_active_schematics"
        work.mkdir(parents=True)
        source.mkdir()
        (work/"evidence").mkdir()
        for name in ("board_data.json","BOM_GESAMT_POSITIONEN.csv"):
            shutil.copyfile(base/name,source/name)
        shutil.copytree(base/"source",source/"source")
        # No private original V5.5 archive or backup receipt is fabricated.
        # The original generator's immutable-input guard checks the selected
        # exact public dependency subset inside this temporary tree.
        pinned={p.relative_to(source).as_posix():sha(p) for p in source.rglob("*") if p.is_file()}
        (work/"evidence/source_manifest.json").write_text(json.dumps(pinned),encoding="utf-8")
        gen=rev/"KiCad_V0_10_input"
        gen.mkdir()
        for key,dst in (("dependencies/KiCad_V0_10_input/build.py.txt",gen/"build.py"),
                        ("dependencies/V4_0_manual_prototype/convert_v6.py.txt",jo/"convert_v6.py")):
            shutil.copyfile(_pinned(base/key,key),dst)
        shutil.copyfile(_pinned(root/"build_candidate.py.txt","build_candidate.py.txt"),work/"build_candidate.py")
        env=dict(os.environ,HOME=str(temp/"home"),XDG_CONFIG_HOME=str(temp/"config"),
                 XDG_CACHE_HOME=str(temp/"cache"),XDG_DATA_HOME=str(temp/"data"),PYTHONDONTWRITEBYTECODE="1")
        def run(*cmd):
            return subprocess.run(cmd,cwd=work,env=env,check=True,timeout=120,
                                  capture_output=True,text=True).stdout.strip()
        version=run("kicad-cli","version").splitlines()[-1]
        cfg=temp/"config/kicad"/".".join(version.split(".")[:2])
        cfg.mkdir(parents=True,exist_ok=True)
        for name in ("fp-lib-table","sym-lib-table"):
            shutil.copyfile(Path("/usr/share/kicad/template")/name,cfg/name)
        run(sys.executable,"-I","-B",str(work/"build_candidate.py"))
        require(pinned=={p.relative_to(source).as_posix():sha(p) for p in source.rglob("*") if p.is_file()},
                "temporary V5.5 source subset changed")
        same=["board_data.json","verification.json","BOM_GESAMT_POSITIONEN.csv","BOM_GESAMT_GRUPPIERT.csv"]
        original=read(root/"physical_netlists.json")
        for name in NAMES:
            for file in (f"JoMeasure_{name}.lib",f"{name}.sch","Netze.json"):
                same.append(f"source/{name}/{file}")
            for file in (f"JoMeasure_{name}.kicad_sym",f"{name}.kicad_pro","legacy_resolved.json","sym-lib-table"):
                same.append(f"native/{name}/{file}")
            path=f"native/{name}/{name}.kicad_sch"
            require(normalize_schematic(work/path)==normalize_schematic(root/path),"native schematic mismatch")
            xml=netlist_from_xml(work/f"native/{name}/netlist.xml")
            require(xml=={k:original[name][k] for k in ("components","pins")},"fresh native netlist mismatch")
            require(erc_count(work/f"native/{name}/erc.json")=={"power_pin_not_driven":3},"fresh ERC mismatch")
        for path in same:
            require(sha(work/path)==sha(root/path),"generated byte mismatch: "+path)
        return {"kicad":version,"byte_identical_generated_outputs":len(same),
                "schematic_uuid_normalized_matches":2,"netlists_match":2,
                "unsuppressed_erc":[3,3],"release":"NO_GO","fabrication_approved":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native",action="store_true",help="Reproduce in an isolated temporary directory with KiCad CLI")
    args=parser.parse_args()
    print(json.dumps(verify(),indent=2))
    if args.native:print(json.dumps(native(),indent=2))
