# SPDX-License-Identifier: EUPL-1.2
"""Read-only E7 audit, adapted from the original audit_e7.py.

No PCB editing, manufacturing output, or physical safety qualification.
"""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
STEM = "JoLamp_Control_V0_5"

# S-expression lexer from the project's JoMeasure v4.3 archive verifier.
TOKEN = re.compile(r'\s+|[()]|"(?:\\.|[^"\\])*"|[^\s()"]+')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sexpr(text):
    stack, result = [], []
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


def schematic_map(root):
    expected = {}
    for component in root.findall("./components/comp"):
        ref = component.attrib["ref"]
        require(ref not in expected, f"duplicate component: {ref}")
        expected[ref] = {"value": component.findtext("value"),
                         "footprint": component.findtext("footprint"), "pads": {}}
    for net in root.findall("./nets/net"):
        name = net.attrib["name"].removeprefix("/")
        nodes = net.findall("node")
        if name.startswith("unconnected-"):
            require(len(nodes) == 1 and nodes[0].attrib.get("pintype", "").endswith("+no_connect"),
                    "ambiguous no-connect marking")
            name = None
        for node in nodes:
            pads = expected[node.attrib["ref"]]["pads"]
            pin = node.attrib["pin"]
            require(pin not in pads, f"duplicate pin: {node.attrib['ref']}:{pin}")
            pads[pin] = name
    return expected


def compare_parsed(board, expected):
    require(board[0] == "kicad_pcb", "not a board")
    actual, mounts, seen = {}, set(), set()
    for fp in children(board, "footprint"):
        props = {p[1]: p[2] for p in children(fp, "property") if len(p) >= 3}
        ref = props.get("Reference")
        require(ref and ref not in seen, f"duplicate or missing footprint reference: {ref}")
        seen.add(ref)
        pads = {}
        for pad in children(fp, "pad"):
            net = children(pad, "net")
            require(len(net) <= 1, f"duplicate pad net: {ref}:{pad[1]}")
            name = (net[0][-1].removeprefix("/") or None) if net else None
            pin = pad[1]
            require(pin not in pads, f"duplicate pad: {ref}:{pin}")
            pads[pin] = name
        if ref in {"H1", "H2", "H3", "H4"}:
            require(all(n is None for n in pads.values()) and
                    all(p[2] == "np_thru_hole" for p in children(fp, "pad")),
                    f"mounting hole has electrical pads: {ref}")
            mounts.add(ref)
            continue
        actual[ref] = {"value": props.get("Value"), "footprint": fp[1], "pads": pads}
    require(set(actual) == set(expected), "components differ between board and schematic")
    require(mounts == {"H1", "H2", "H3", "H4"}, "mounting holes differ")
    for ref, part in actual.items():
        require(part["footprint"] == expected[ref]["footprint"], f"footprint mismatch: {ref}")
        require(part["pads"] == expected[ref]["pads"], f"pad map mismatch: {ref}")
        require(part["value"] == expected[ref]["value"], f"value mismatch: {ref}")
    values = [v for part in actual.values() for v in part["pads"].values()]
    return {"components": len(actual), "assigned_pads": sum(v is not None for v in values),
            "no_connect_pads": sum(v is None for v in values), "mounting_holes": len(mounts),
            "track_segments": len(children(board, "segment")) + len(children(board, "via")) +
                              len(children(board, "arc"))}


def compare(board_text, expected):
    return compare_parsed(sexpr(board_text), expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", default="kicad-cli")
    args = parser.parse_args()
    # Export into a temporary directory, never overwrite a project file.
    hw = ROOT / "hardware"
    with tempfile.TemporaryDirectory(prefix="jolamp-e7-") as tmp:
        project = Path(tmp) / "hardware"
        shutil.copytree(hw, project)
        netlist = Path(tmp) / "fresh.xml"
        subprocess.run([args.kicad_cli, "sch", "export", "netlist", "--format", "kicadxml",
                        "-o", str(netlist), str(project / (STEM + ".kicad_sch"))], check=True)
        reference = schematic_map(ET.parse(netlist).getroot())
    result = compare((hw / (STEM + ".kicad_pcb")).read_text(encoding="utf-8"), reference)
    print(json.dumps({"status": "NO_GO_NOT_FOR_MANUFACTURE", **result}, indent=2))


if __name__ == "__main__":
    main()
