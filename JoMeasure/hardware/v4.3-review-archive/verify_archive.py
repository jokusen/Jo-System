# SPDX-License-Identifier: EUPL-1.2
from __future__ import annotations

import argparse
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

ROOT = Path(__file__).resolve().parent
IGNORED = {
    "footprint_filters_mismatch", "footprint_type_mismatch",
    "missing_courtyard", "npth_inside_courtyard", "pth_inside_courtyard",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def manifest(root):
    data = read_json(root / "SOURCE_MANIFEST.json")
    require(data["status"] == "NO_GO", "unsafe archive status")
    known = data["originals"]
    require(len(known) == 54, "unexpected original count")
    for rel, item in known.items():
        p = root / rel
        require(not Path(rel).is_absolute() and p.resolve().is_relative_to(root.resolve()),
                f"invalid original path: {rel}")
        require(p.is_file() and p.stat().st_size == item["bytes"] and sha(p) == item["sha256"],
                f"original mismatch: {rel}")
    exact = {p.relative_to(root).as_posix() for sub in ("review_package", "historical")
             for p in (root / sub).rglob("*") if p.is_file()}
    require(exact == set(known), "unlisted original")
    return data


# KiCad S-expressions consist of parenthesized lists, atoms, and escaped
# quoted strings. Only the top-level footprint records are used below.
TOKEN = re.compile(r'\s+|[()]|"(?:\\.|[^"\\])*"|[^\s()"]+')


def sexpr(text):
    stack = []
    result = []
    end = 0
    for m in TOKEN.finditer(text):
        require(m.start() == end, "invalid expression character")
        end = m.end()
        token = m.group()
        if token.isspace():
            continue
        if token == "(":
            part = []
            (stack[-1] if stack else result).append(part)
            stack.append(part)
        elif token == ")":
            require(bool(stack), "unexpected close")
            stack.pop()
        else:
            require(bool(stack), "atom outside expression")
            stack[-1].append(json.loads(token) if token.startswith('"') else token)
    require(end == len(text) and not stack and len(result) == 1, "incomplete expression")
    return result[0]


def children(node, name):
    return [v for v in node if isinstance(v, list) and v and v[0] == name]


def board_pins(path, expected):
    board = sexpr(path.read_text(encoding="utf-8"))
    require(board[0] == "kicad_pcb", "not a board")
    seen = {}
    pads = 0
    refs = set()
    for fp in children(board, "footprint"):
        props = {p[1]: p[2] for p in children(fp, "property") if len(p) >= 3}
        ref = props.get("Reference")
        if ref not in expected:
            continue
        require(ref not in refs and props.get("Value") == expected[ref]["value"],
                f"duplicate/value mismatch: {ref}")
        refs.add(ref)
        for pad in children(fp, "pad"):
            net = children(pad, "net")
            value = (net[0][-1].lstrip("/") or None) if net else None
            key = (ref, pad[1])
            require(key not in seen or seen[key] == value, f"conflicting duplicate pad: {key}")
            seen[key] = value
            pads += 1
    desired = {(r, p): n for r, v in expected.items() for p, n in v["pins"].items()}
    require(refs == set(expected) and seen == desired, f"pad map mismatch: {path.name}")
    return len(refs), len(seen), pads


def master_from_xml(path):
    root = ET.parse(path).getroot()
    components = {c.attrib["ref"]: c.findtext("value") for c in root.findall("./components/comp")}
    pins = sorted([node.attrib["ref"], node.attrib["pin"], net.attrib["name"]]
                  for net in root.findall("./nets/net") for node in net.findall("node"))
    require(len(pins) == len({tuple(p[:2]) for p in pins}), "duplicate master pin")
    return {"components": components, "pins": pins}


def verify(root=ROOT):
    data = manifest(root)
    review = root / "review_package"
    hist = root / "historical"
    boards = read_json(review / "board_data.json")
    hierarchy = read_json(review / "hierarchy_map.json")
    old = read_json(hist / "V4_2_manual_finish/verification_V42.json")
    master = read_json(root / "physical_master_netlist.json")
    require(master["original_xml_sha256"] == data["omitted_v43_sources"]["reports/JoMeasure.xml"],
            "master source pin mismatch")
    groups = {tuple(pair): n for n, pairs in hierarchy["net_groups"].items() for pair in pairs}
    mp = {(r, p): n for r, p, n in master["pins"]}
    require(len(mp) == len(master["pins"]) == 733, "master pin count")
    desired_values, desired_pins = {}, set()
    counts = [0, 0, 0]
    for i, board in enumerate(boards, 1):
        stem = f"PCB{i:02}"
        path = review / (stem + ".kicad_pcb")
        require(sha(path) == old[stem]["sha256"], f"V4.2 mismatch: {stem}")
        counts = [a + b for a, b in zip(counts, board_pins(path, board))]
        for ref, part in board.items():
            r = hierarchy["refs"][stem][ref]
            require(r not in desired_values, "duplicate master ref")
            desired_values[r] = part["value"]
            for pin, net in part["pins"].items():
                key = (r, pin)
                desired_pins.add(key)
                actual = mp.get(key)
                expected = groups.get((stem, net), f"/{stem}/{net}") if net else None
                if expected is None:
                    require(actual is not None and actual.startswith("unconnected-"), f"master NC: {key}")
                else:
                    require(actual == expected, f"master net mismatch: {key}")
    require(desired_values == master["components"] and desired_pins == set(mp), "master mismatch")
    require(counts == [286, 733, 743], f"unexpected physical counts: {counts}")
    hist_check = read_json(hist / "layout_preflight.json")
    patterns = [p for i in range(1, 6) for p in hist_check[f"PCB{i:02}"]["pattern_checks"]]
    require(len(patterns) == 8 and all(p["pad_centers_match"] for p in patterns), "pad patterns")
    thl = hist_check["THL_underbody"]
    require(thl["segment_count"] == len(thl["segments"]) == 16, "THL blocker count")
    require({s["net"] for s in thl["segments"]} ==
            {"/AGND", "/BUS24", "/PGND", "/VN15", "/VP15"}, "THL blocker nets")
    require(old["release"] == "NO_GO", "historic status")
    return {"originals": len(data["originals"]), "boards": len(boards),
            "components": counts[0], "logical_pins": counts[1], "physical_pad_rows": counts[2],
            "relative_pad_checks": len(patterns), "THL_underbody_segments": 16, "release": "NO_GO"}


def native(root=ROOT):
    with tempfile.TemporaryDirectory(prefix="jomeasure-review-") as raw:
        temp = Path(raw)
        work = temp / "V4_3_preflight"
        rp = work / "review_package"
        shutil.copytree(root / "review_package", rp)
        hist = root / "historical"
        shutil.copyfile(hist / "check_layouts.py.txt", work / "check_layouts.py")
        shutil.copytree(hist / "V4_2_manual_finish", temp / "V4_2_manual_finish")
        env = dict(os.environ, HOME=str(temp / "home"), XDG_CONFIG_HOME=str(temp / "config"),
                   XDG_CACHE_HOME=str(temp / "cache"), XDG_DATA_HOME=str(temp / "data"))
        def run(*cmd):
            result = subprocess.run(cmd, check=True, env=env, text=True, capture_output=True)
            return result.stdout.strip()
        version = run("kicad-cli", "version").splitlines()[-1]
        family = ".".join(version.split(".")[:2])
        config = temp / "config" / "kicad" / family
        config.mkdir(parents=True, exist_ok=True)
        for name in ("fp-lib-table", "sym-lib-table"):
            shutil.copyfile(Path("/usr/share/kicad/template") / name, config / name)
        run(sys.executable, "-B", str(work / "check_layouts.py"))
        require(sha(work / "layout_preflight.json") == sha(hist / "layout_preflight.json"),
                "native original layout report mismatch")
        schematic = rp / "Schematic/JoMeasure.kicad_sch"
        netlist, erc = temp / "master.xml", temp / "erc.json"
        run("kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", str(netlist), str(schematic))
        expected = read_json(root / "physical_master_netlist.json")
        require(master_from_xml(netlist) == {k: expected[k] for k in ("components", "pins")},
                "native schematic netlist mismatch")
        run("kicad-cli", "sch", "erc", "--format", "json", "-o", str(erc), str(schematic))
        require(all(not s["violations"] for s in read_json(erc)["sheets"]), "native ERC findings")
        for strict in (False, True):
            for i in range(1, 6):
                stem = f"PCB{i:02}"
                proj = rp / (stem + ".kicad_pro")
                if strict:
                    config_data = read_json(proj)
                    rules = config_data["board"]["design_settings"]["rule_severities"]
                    require({k for k, v in rules.items() if v == "ignore"} == IGNORED,
                            "unexpected ignored DRC rules")
                    for key in IGNORED:
                        rules[key] = "warning"
                    proj.write_text(json.dumps(config_data))
                drc = temp / f"{stem}-{strict}.json"
                run("kicad-cli", "pcb", "drc", "--format", "json", "-o", str(drc), str(rp / (stem+".kicad_pcb")))
                report = read_json(drc)
                require(not report["violations"] and not report["unconnected_items"],
                        f"native DRC findings: {stem}, strict={strict}")
        return {"kicad": version, "ERC": 0, "DRC": [0]*5, "strict_DRC": [0]*5,
                "master_matches": True, "layout_report_matches": True, "release": "NO_GO"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Review-only offline JoMeasure archive verification")
    parser.add_argument("--native", action="store_true", help="repeat checks with local KiCad and pcbnew")
    args = parser.parse_args()
    print(json.dumps(verify(), indent=2))
    if args.native:
        print(json.dumps(native(), indent=2))
