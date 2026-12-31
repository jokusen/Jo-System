"""Task-specific regression witnesses for the two scoped native pilot tasks.

Mutations are temporary, isolated test fixtures, never delivery candidates.
Only newly added tests run against each independently selected defect.
"""
import ast
import json
import os
from pathlib import Path
import subprocess
import tempfile

from ops.work_pilot import work_source_preflight as check

PROFILES = {
    "tests/test_work_source_capsule.py": ("ops/work_pilot/work_source_preflight.py", (
        ("duplicate_member", "len(names) == len(set(names))", "True"),
        ("nonregular_member", "stat.S_ISREG(x.external_attr >> 16)", "True"),
        ("unlisted_member", 'set(names) == {"manifest.json","work_source_preflight.py"}',
         'set(names) >= {"manifest.json","work_source_preflight.py"}'),
    )),
    "tests/test_handoff_ci_observation.py": ("jocontrol_handoff.py", ()),
}
SAFE_NAMES = frozenset(("self", "dict", "list", "tuple", "set", "len", "range",
    "enumerate", "zip", "sorted", "bytes", "str", "int", "bool", "isinstance",
    "any", "all", "min", "max", "ValueError", "OSError", "TypeError", "RuntimeError",
    "copy", "zipfile", "stat", "io", "json", "check", "handoff"))
SAFE_CALLS = frozenset(("dict", "list", "tuple", "set", "len", "range", "enumerate",
    "zip", "sorted", "bytes", "str", "int", "bool", "isinstance", "any", "all",
    "min", "max"))
SAFE_METHODS = frozenset(("assertEqual","assertNotEqual","assertTrue","assertFalse",
    "assertIs","assertIsNot","assertIsNone","assertIsNotNone","assertIn","assertNotIn",
    "assertRaises","assertRaisesRegex","assertGreater","assertGreaterEqual","subTest",
    "verify","variant","evidence","auto_evidence","sha","copy","deepcopy","ZipFile",
    "ZipInfo","BytesIO","read","read_bytes","infolist","namelist","getinfo","writestr",
    "mkdir","iterdir","exists","get","pop","update","append","extend","clear",
    "items","values","keys","encode","decode","dumps","loads","split","splitlines",
    "replace","startswith","endswith","format","join","count","index","strip"))


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def replace_once(text, old, new):
    need(text.count(old) == 1, "NATIVE_MUTATION_SOURCE_CHANGED")
    return text.replace(old, new, 1)


def mutations(path, text):
    need(path in PROFILES, "NATIVE_REVIEW_PROFILE")
    if path == "tests/test_work_source_capsule.py":
        return [(name, replace_once(text, old, new)) for name, old, new in PROFILES[path][1]]
    # Deliberately recreate the early-success defect separately in the
    # CI detail reader and in the listing reader.
    weak = replace_once(text, "def _run_matches(run, pr, head):",
                        "def _run_matches(run, pr, head, *, early=False):")
    line = '        matched = matched or (item["number"] == pr and item["head"]["sha"] == head)'
    weak = replace_once(weak, line, line+"\n        if early and matched: return True")
    detail = replace_once(weak, "if not _run_matches(run, pr, head) or",
                          "if not _run_matches(run, pr, head, early=True) or")
    listing = replace_once(weak, "matched = _run_matches(run, pr, head)",
                           "matched = _run_matches(run, pr, head, early=True)")
    valid = replace_once(text, "    if not associations:\n",
                         "    if len(associations) > 1: return False\n    if not associations:\n")
    return [("malformed_detail", detail), ("malformed_listing", listing),
            ("valid_multiple_associations", valid)]


def fixture_endpoint_assertion(path, node, parents):
    """Allow one existing synthetic API trace assertion, never a file path.

    The CI fixture records fake GitHub endpoints in self.calls. Only this
    exact literal as the first argument of self.assertNotIn(literal,
    self.calls) is exempt. No arbitrary endpoint, variable, nested argument,
    filesystem call, or other test profile is admitted.
    """
    if (path!="tests/test_handoff_ci_observation.py" or
            node.value!="/actions/runs/123"):return False
    call=parents.get(node)
    if (not isinstance(call,ast.Call) or len(call.args)!=2 or
            call.args[0] is not node or call.keywords):return False
    def self_attr(n,name):
        return (isinstance(n,ast.Attribute) and n.attr==name and
                isinstance(n.value,ast.Name) and n.value.id=="self" and
                isinstance(n.ctx,ast.Load))
    return self_attr(call.func,"assertNotIn") and self_attr(call.args[1],"calls")


def review_methods(request, candidate):
    """Narrow test-only syntax for this pilot, not a general Python sandbox."""
    path = candidate["path"]
    need(path in PROFILES, "NATIVE_REVIEW_PROFILE")
    tree = ast.parse(candidate["content"])
    cls = next(x for x in tree.body if isinstance(x, ast.ClassDef)
               and x.name == request["class"])
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef)
               and n.name in candidate["methods"]]
    need(len(methods) == len(candidate["methods"]) and methods, "NATIVE_REVIEW_METHODS")
    for method in methods:
        nodes = list(ast.walk(method))
        parents = {child:parent for parent in nodes for child in ast.iter_child_nodes(parent)}
        local = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        local |= {n.arg for n in nodes if isinstance(n, ast.arg)}
        need(not any(isinstance(n, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal,
                                   ast.ClassDef, ast.AsyncFunctionDef, ast.Delete))
                     or isinstance(n, ast.FunctionDef) and n is not method
                     for n in nodes), "NATIVE_REVIEW_SYNTAX")
        for n in nodes:
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                need(n.id in local or n.id in SAFE_NAMES, "NATIVE_REVIEW_NAME")
            if isinstance(n, ast.Attribute):
                need(not n.attr.startswith("_"), "NATIVE_REVIEW_ATTRIBUTE")
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                need((not n.value.startswith("/") and ".." not in n.value.split("/"))
                     or fixture_endpoint_assertion(path,n,parents),"NATIVE_REVIEW_PATH")
            if isinstance(n, ast.Call):
                f = n.func
                need(isinstance(f, ast.Name) and f.id in SAFE_CALLS
                     or isinstance(f, ast.Attribute) and f.attr in SAFE_METHODS,
                     "NATIVE_REVIEW_CALL")
    return [request["class"]+"."+m for m in candidate["methods"]]


def driver_for(ids):
    d = replace_once(check.DRIVER, "for file in baseline_files:", "for file in [baseline_files[-1]]:")
    return replace_once(d, "    suite.addTests(selected)", """    def leaves(s):
        for t in s:
            if isinstance(t, unittest.TestSuite): yield from leaves(t)
            else: yield t
    suite.addTests(t for t in leaves(selected) if t.id() in """+repr(ids)+")")


def observe(root, candidate_path, selected, target, mutated, driver, count):
    paths = check.baseline_paths(selected)
    cmd = ["/usr/bin/env","-i","PATH=/usr/bin:/bin",
           "/usr/bin/bwrap","--unshare-all","--unshare-user","--unshare-pid",
           "--disable-userns","--die-with-parent","--new-session",
           "--ro-bind","/usr","/usr","--symlink","usr/lib","/lib",
           "--symlink","usr/lib64","/lib64","--symlink","usr/bin","/bin",
           "--proc","/proc","--dev","/dev","--tmpfs","/tmp",
           "--ro-bind",str(root),"/src",
           "--ro-bind",str(candidate_path),"/src/"+selected]
    if mutated is not None:
        cmd.extend(["--ro-bind",str(mutated),"/src/"+target])
    cmd.extend(["--chdir","/tmp","--remount-ro","/","--cap-drop","ALL","--clearenv",
        "--setenv","PATH","/usr/bin:/bin","--setenv","HOME","/tmp/home",
        "--setenv","JOTASKS_DATA","/tmp/data","--setenv","TMPDIR","/tmp",
        "--setenv","LC_ALL","C.UTF-8","/usr/bin/python3","-ISB","-c",driver,
        os.readlink("/proc/self/ns/net"),json.dumps(paths),str(count),check.LEGACY_REPO,"candidate"])
    r = subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,timeout=120,check=False)
    need(r.returncode in (0,1) and len(r.stdout) <= 256*1024 and len(r.stderr) <= 256*1024,
         "NATIVE_MUTATION_EXECUTION")
    lines = r.stdout.decode("utf-8").splitlines()
    need("ISOLATION_PASS" in lines and lines, "NATIVE_MUTATION_ISOLATION")
    proof = json.loads(lines[-1])
    need(proof["tests"] == count and proof["skipped"] == 0
         and (proof["successful"] is True) == (r.returncode == 0),
         "NATIVE_MUTATION_COUNTS")
    return {"passed":r.returncode == 0,"tests":count,
            "failures":proof["failures"],"errors":proof["errors"],
            "stdout_sha256":check.sha(r.stdout),"stderr_sha256":check.sha(r.stderr)}


def verify(request, archive, candidate):
    ids = review_methods(request,candidate)
    selected = candidate["path"]; target = PROFILES[selected][0]
    names = [Path(selected).stem+"."+n for n in ids]
    driver = driver_for(names)
    p = request["preparation"]
    with tempfile.TemporaryDirectory(prefix="native-regression-witness-") as directory:
        work = Path(directory); root = work/"source"; root.mkdir()
        check.verify(Path(archive),request["archive_sha256"],p["expected_head_sha"],request["tree"],root)
        candidate_path = work/"candidate.py"
        candidate_path.write_bytes(candidate["content"].encode()); candidate_path.chmod(0o444)
        need(check.sha(candidate_path.read_bytes()) == candidate["source_sha256"],"NATIVE_REVIEW_BYTES")
        normal = observe(root,candidate_path,selected,target,None,driver,len(names))
        need(normal["passed"] and normal["failures"] == normal["errors"] == 0,
             "NATIVE_NEW_TESTS_NOT_GREEN")
        witnesses = []
        for name, text in mutations(selected,(root/target).read_text()):
            path = work/(name+".py"); path.write_text(text); path.chmod(0o444)
            result = observe(root,candidate_path,selected,target,path,driver,len(names))
            need(not result["passed"] and result["failures"]+result["errors"] > 0,
                 "NATIVE_REGRESSION_NOT_DETECTED_"+name.upper())
            witnesses.append({"defect":name,**result})
        need(check.sha(candidate_path.read_bytes()) == candidate["source_sha256"],"NATIVE_REVIEW_BYTES")
    return {"normal":normal,"witnesses":witnesses,"source_sha256":candidate["source_sha256"]}
