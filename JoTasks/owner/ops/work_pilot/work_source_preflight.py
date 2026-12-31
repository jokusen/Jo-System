#!/usr/bin/env python3
"""Verify a complete pinned JoTasks source capsule and run an offline baseline.

No provider, GitHub or production-state operations. No code executes until
the full source tree and archive have been verified and isolation is active.
"""
import argparse
import ast
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import zipfile

SCHEMA = "jotasks-work-source-capsule-v1"
PROJECT_SCHEMA = "jotasks-project-source-capsule-v2"
LEGACY_REPO = "jo-reference-owner/JoTasks"
JODATA_REPO = "jo-reference-owner/JoData"
JODATA_REPO_ID = 990000000010
JODATA_BASE = "d3e4adc27c2f079fbc9d2b942c2d7a666fbd348d"
JODATA_TREE = "488957f624d8caaac07479bd62873a0665dfa2fd"
JODATA_TEST = "tests/test_duplicate_pages.py"
JODATA_COUNT = 6
JODATA_FILES = {"AGENTS.md", ".github/workflows/ci.yml", "jodata/__init__.py",
                "jodata/duplicate_pages.py", JODATA_TEST}
LIMIT = 16 * 1024 * 1024
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
PATH = re.compile(r"[A-Za-z0-9._/-]+\Z")

CORE_BASELINES = ("tests/test_jocontrol_owner_approval_b1c.py",
                  "tests/test_work_issue_preview.py")
EXTRA_BASELINES = ("tests/test_handoff_ci_observation.py",
                   "tests/test_development_forms.py",
                   "tests/test_work_source_capsule.py",
                   "tests/test_work_handoff_plan.py")
SUPPORTED_TEST_FILES = CORE_BASELINES + EXTRA_BASELINES


def baseline_paths(allowed_test_file, repository=LEGACY_REPO):
    if repository == JODATA_REPO:
        need(allowed_test_file == JODATA_TEST, "BASELINE_PROFILE_NOT_SUPPORTED")
        return (JODATA_TEST,)
    need(repository == LEGACY_REPO, "REPOSITORY_NOT_SUPPORTED")
    need(type(allowed_test_file) is str and allowed_test_file in SUPPORTED_TEST_FILES,
         "BASELINE_PROFILE_NOT_SUPPORTED")
    return CORE_BASELINES + (() if allowed_test_file in CORE_BASELINES
                             else (allowed_test_file,))


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git_hash(kind, raw):
    return hashlib.sha1(kind.encode() + b" " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def valid_path(name):
    return (type(name) is str and PATH.fullmatch(name) is not None
            and not name.startswith("/") and not name.endswith("/")
            and all(part not in ("", ".", "..", ".git") for part in name.split("/")))


def tree_hash(entries):
    root = {}
    for item in entries:
        parts = item["path"].split("/")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            need(type(node) is dict, "TREE_PATH_CONFLICT")
        need(parts[-1] not in node, "TREE_DUPLICATE")
        node[parts[-1]] = (item["mode"], item["blob"])
    def digest(node):
        raw = b""
        for name, value in sorted(node.items(), key=lambda pair:
                (pair[0] + ("/" if type(pair[1]) is dict else "")).encode()):
            if type(value) is dict:
                mode, blob = "40000", digest(value)
            else:
                mode, blob = value
            raw += mode.encode() + b" " + name.encode() + b"\0" + bytes.fromhex(blob)
        return git_hash("tree", raw)
    return digest(root)


def repository_fields(repository, issue=None):
    """Fixed reviewed profiles only. No path-pattern admission."""
    need(repository in (LEGACY_REPO, JODATA_REPO), "REPOSITORY_NOT_SUPPORTED")
    if repository == LEGACY_REPO:
        need(issue is None, "LEGACY_ISSUE_UNSUPPORTED")
        return {"schema": SCHEMA, "repository": LEGACY_REPO}
    need(issue is None or type(issue) is int and 1 <= issue <= 9999999,
         "PROJECT_ISSUE_INVALID")
    return {"schema": PROJECT_SCHEMA, "repository": JODATA_REPO,
            "repository_id": JODATA_REPO_ID, "issue": issue}


def validate_project_tree(repository, issue, head, tree, entries):
    if repository == LEGACY_REPO:
        need({"jotasks.py", *CORE_BASELINES} <= {x["path"] for x in entries},
             "BASELINE_FILES")
        return
    need(JODATA_FILES <= {x["path"] for x in entries}, "BASELINE_FILES")
    if issue is None:
        need(head == JODATA_BASE and tree == JODATA_TREE, "PROJECT_BASE_NOT_REVIEWED")
    else:
        marker = "docs/work-pilot/issue-" + str(issue) + ".md"
        selected = [x for x in entries if x["path"] == marker]
        need(head != JODATA_BASE and len(selected) == 1
             and selected[0]["mode"] == "100644" and 0 < selected[0]["size"] <= 4096,
             "PROJECT_MARKER_MISMATCH")
        need(tree_hash([x for x in entries if x["path"] != marker]) == JODATA_TREE,
             "PROJECT_BASE_TREE_CHANGED")


def verify(capsule, expected_sha, head, tree, out=None, *, repository=LEGACY_REPO, issue=None):
    fields = repository_fields(repository, issue)
    need(HEX64.fullmatch(expected_sha) and HEX40.fullmatch(head)
         and HEX40.fullmatch(tree), "PIN_FORMAT")
    need(capsule.is_file() and not capsule.is_symlink() and capsule.stat().st_size <= LIMIT,
         "ARCHIVE_SIZE_OR_TYPE")
    # Verify and parse the same bounded byte snapshot, not two path reads.
    with capsule.open("rb") as f:
        archive = f.read(LIMIT + 1)
    need(len(archive) <= LIMIT and sha(archive) == expected_sha,
         "ARCHIVE_DIGEST_MISMATCH")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        infos = z.infolist()
        names = [x.filename for x in infos]
        need(len(names) <= 1500 and len(names) == len(set(names))
             and all(valid_path(n) for n in names)
             and sum(x.file_size for x in infos) <= LIMIT, "ARCHIVE_MEMBERS")
        need(all(not x.flag_bits & 1 and not x.is_dir()
                 and stat.S_ISREG(x.external_attr >> 16)
                 and x.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                 for x in infos), "ARCHIVE_MEMBER_TYPE")
        def unique(pairs):
            obj = dict(pairs)
            need(len(obj) == len(pairs), "DUPLICATE_MANIFEST_KEY")
            return obj
        m = json.loads(z.read("manifest.json"), object_pairs_hook=unique)
        need(type(m) is dict and set(m) == set(fields) | {"head","tree","files"}
             and all(type(m[k]) is type(v) and m[k] == v for k,v in fields.items())
             and m["head"] == head and m["tree"] == tree
             and type(m["files"]) is list and 0 < len(m["files"]) <= 1498,
             "MANIFEST_BINDING")
        paths = []
        for item in m["files"]:
            need(type(item) is dict and set(item) == {"path","mode","size","sha256","blob"}
                 and valid_path(item["path"])
                 and item["mode"] in ("100644","100755")
                 and type(item["size"]) is int and 0 <= item["size"] <= LIMIT
                 and type(item["sha256"]) is str and HEX64.fullmatch(item["sha256"])
                 and type(item["blob"]) is str and HEX40.fullmatch(item["blob"]),
                 "MANIFEST_ENTRY")
            paths.append(item["path"])
        need(paths == sorted(set(paths)) and
             set(names) == {"manifest.json","work_source_preflight.py"} |
                          {"source/"+p for p in paths}, "MANIFEST_COMPLETENESS")
        need(tree_hash(m["files"]) == tree, "GIT_TREE_MISMATCH")
        validate_project_tree(repository, issue, head, tree, m["files"])
        for item in m["files"]:
            name = "source/" + item["path"]
            raw = z.read(name)
            need(len(raw) == item["size"] and sha(raw) == item["sha256"]
                 and git_hash("blob", raw) == item["blob"], "SOURCE_BYTE_MISMATCH:"+item["path"])
        if out is not None:
            need(out.is_dir() and not out.is_symlink() and not any(out.iterdir()),
                 "EMPTY_PRIVATE_EXTRACTION_DIRECTORY_REQUIRED")
            for item in m["files"]:
                dest = out / item["path"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as f:
                    f.write(z.read("source/" + item["path"]))
                dest.chmod(0o555 if item["mode"] == "100755" else 0o444)
    result = {"head": head, "tree":tree, "files":len(paths),
              "source_bytes":sum(x["size"] for x in m["files"]),
              "archive_sha256":expected_sha}
    return result if repository == LEGACY_REPO else result | fields


def candidate_policy(original, candidate, expected_count, *, baseline_count=JODATA_COUNT):
    """Only add direct test methods to the exact reviewed test file.

    This is a conservative static scope check, not an isolation attestation.
    Existing method bodies, setup, imports and module statements must remain
    unchanged. Runtime execution still requires the mandatory sandbox.
    """
    need(type(original) is bytes and type(candidate) is bytes
         and 0 < len(original) < len(candidate) <= 1024*1024
         and type(baseline_count) is int and baseline_count >= 1
         and type(expected_count) is int and expected_count > baseline_count,
         "CANDIDATE_SIZE_OR_COUNT")
    try:
        old=ast.parse(original)
        new=ast.parse(candidate)
    except (SyntaxError,ValueError,TypeError):
        raise ValueError("CANDIDATE_SYNTAX_INVALID") from None
    def tests(module):
        classes={}
        for node in module.body:
            if isinstance(node,ast.ClassDef):
                need(node.name not in classes,"CANDIDATE_DUPLICATE_CLASS")
                need(not node.decorator_list and not node.keywords
                     and len(node.bases)==1 and ast.unparse(node.bases[0])=="unittest.TestCase",
                     "CANDIDATE_CLASS_INVALID")
                members=[n for n in node.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]
                need(len({n.name for n in members})==len(members),"CANDIDATE_DUPLICATE_METHOD")
                classes[node.name]=(node,{n.name:n for n in members if n.name.startswith("test_")})
        return classes
    before,after=tests(old),tests(new)
    need(set(before)==set(after) and sum(len(v[1]) for v in before.values())==baseline_count,
         "CANDIDATE_BASELINE_CHANGED")
    names=[]
    for name,(node,methods) in after.items():
        existing=before[name][1]
        need(set(existing)<=set(methods),"CANDIDATE_BASELINE_CHANGED")
        extras=set(methods)-set(existing)
        for extra in sorted(extras):
            fn=methods[extra]
            need(isinstance(fn,ast.FunctionDef) and not fn.decorator_list
                 and not getattr(fn,"type_params",[]) and fn.returns is None
                 and not fn.args.posonlyargs and len(fn.args.args)==1
                 and fn.args.args[0].arg=="self" and fn.args.args[0].annotation is None
                 and not fn.args.defaults and not fn.args.kwonlyargs
                 and fn.args.vararg is None and fn.args.kwarg is None,
                 "CANDIDATE_METHOD_INVALID")
            names.append(name+"."+extra)
        node.body=[n for n in node.body if not (isinstance(n,ast.FunctionDef) and n.name in extras)]
    need(ast.dump(old)==ast.dump(new),"CANDIDATE_BASELINE_CHANGED")
    # Also preserve exact original lines, including comments and indentation.
    lines=original.splitlines(keepends=True)
    cursor=0
    for line in candidate.splitlines(keepends=True):
        if cursor<len(lines) and line==lines[cursor]:
            cursor+=1
    need(cursor==len(lines),"CANDIDATE_NOT_ADDITIONS_ONLY")
    need(len(names)==expected_count-baseline_count,"CANDIDATE_COUNT_MISMATCH")
    return {"candidate_sha256":sha(candidate),"candidate_tests":expected_count,
            "added_tests":names,"original_sha256":sha(original)}


def read_candidate(path,digest):
    need(type(digest) is str and HEX64.fullmatch(digest),"CANDIDATE_DIGEST_INVALID")
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        info=os.fstat(stream.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid()
             and not info.st_mode&0o022 and 0<info.st_size<=1024*1024,
             "CANDIDATE_FILE_INVALID")
        data=stream.read(1024*1024+1)
    need(len(data)<=1024*1024 and sha(data)==digest,"CANDIDATE_DIGEST_MISMATCH")
    return data


DRIVER = r"""
import errno, importlib, json, os, pathlib, socket, subprocess, sys, unittest
def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)
outer = sys.argv[1]
baseline_files = json.loads(sys.argv[2])
expected_count = int(sys.argv[3])
check(os.readlink('/proc/self/ns/net') != outer, 'NETWORK_NAMESPACE_NOT_ISOLATED')
check(int(next(s.split()[1] for s in open('/proc/self/status')
               if s.startswith('CapEff:')), 16)==0, 'CAPABILITIES_PRESENT')
check(all(not pathlib.Path(p).exists() for p in
          ('/workspace','/home/jo-operator','/root','/run','/src/.git')), 'HOST_PATH_VISIBLE')
check(os.environ.get('HOME')=='/tmp/home' and os.environ.get('JOTASKS_DATA')=='/tmp/data',
      'TEMP_HOME_REQUIRED')
os.makedirs('/tmp/home', exist_ok=True)
try:
    with open('/src/.preflight-write-probe','xb') as f: f.write(b'x')
except OSError as e:
    check(e.errno in (errno.EROFS,errno.EACCES,errno.EPERM),'SOURCE_WRITE_UNCLEAR')
else:
    raise RuntimeError('SOURCE_WRITABLE')
network_probe = '''
import errno, socket, json
results=[]
for family, addr in ((socket.AF_INET,('192.0.2.1',443)),
                     (socket.AF_INET,('127.0.0.1',443)),
                     (socket.AF_INET6,('2001:db8::1',443,0,0))):
    try:
        with socket.socket(family,socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(addr)
    except OSError as e:
        if e.errno not in (errno.ENETUNREACH,errno.EHOSTUNREACH,errno.EPERM,
                          errno.EACCES,errno.EADDRNOTAVAIL,errno.EAFNOSUPPORT,
                          errno.ECONNREFUSED):
            raise RuntimeError("NETWORK_DENIAL_UNPROVEN") from e
        results.append(e.errno)
    else:
        raise RuntimeError("UNEXPECTED_CONNECTION")
print(json.dumps(results))
'''
exec(network_probe, {})
subprocess.run(['/usr/bin/python3','-ISB','-c',network_probe],check=True)
print('ISOLATION_PASS',flush=True)
os.umask(0o022)
sys.path[:0]=['/src','/src/tests']
repository = sys.argv[4] if len(sys.argv) >= 5 else 'jo-reference-owner/JoTasks'
phase = sys.argv[5] if len(sys.argv) == 6 else 'baseline'
check(phase in ('baseline','candidate'), 'TEST_PHASE_INVALID')
if repository == 'jo-reference-owner/JoData':
    check(baseline_files == ['tests/test_duplicate_pages.py'] and
          (expected_count == 6 if phase == 'baseline' else expected_count > 6),
          'BASELINE_PROFILE_NOT_SUPPORTED')
    import jodata
    from jodata import duplicate_pages
    check(pathlib.Path(jodata.__file__).resolve()==pathlib.Path('/src/jodata/__init__.py')
          and pathlib.Path(duplicate_pages.__file__).resolve()==pathlib.Path('/src/jodata/duplicate_pages.py'),
          'SOURCE_IMPORT_MISMATCH')
else:
    check(repository == 'jo-reference-owner/JoTasks','REPOSITORY_NOT_SUPPORTED')
    import jotasks
    check(pathlib.Path(jotasks.__file__).resolve()==pathlib.Path('/src/jotasks.py'),
          'SOURCE_IMPORT_MISMATCH')
    check(callable(jotasks._github_sync_create_schema),'SCHEMA_FUNCTION_MISSING')
    core = ['tests/test_jocontrol_owner_approval_b1c.py', 'tests/test_work_issue_preview.py']
    extras = ['tests/test_handoff_ci_observation.py', 'tests/test_development_forms.py',
              'tests/test_work_source_capsule.py', 'tests/test_work_handoff_plan.py']
    check(type(baseline_files) is list and baseline_files[:2] == core
          and (len(baseline_files) == 2 or
               (len(baseline_files) == 3 and baseline_files[2] in extras)),
          'BASELINE_PROFILE_NOT_SUPPORTED')
suite = unittest.TestSuite()
for file in baseline_files:
    name = pathlib.Path(file).stem
    module = importlib.import_module(name)
    check(pathlib.Path(module.__file__).resolve() == pathlib.Path('/src')/file,
          'BASELINE_IMPORT_MISMATCH')
    selected = unittest.defaultTestLoader.loadTestsFromModule(module)
    check(selected.countTestCases() > 0, 'BASELINE_MODULE_EMPTY')
    def assert_module(tests):
        for test in tests:
            if isinstance(test, unittest.TestSuite):
                assert_module(test)
            else:
                check(test.id().startswith(name + '.'), 'FOREIGN_TEST_DISCOVERED')
    assert_module(selected)
    suite.addTests(selected)
check(suite.countTestCases()==expected_count,'BASELINE_TEST_COUNT_MISMATCH')
r=unittest.TextTestRunner(verbosity=1).run(suite)
print(json.dumps({'tests':r.testsRun,'failures':len(r.failures),'errors':len(r.errors),
                  'skipped':len(r.skipped),'successful':r.wasSuccessful()}),flush=True)
sys.exit(0 if r.wasSuccessful() and r.testsRun==expected_count and not r.skipped else 1)
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive",type=Path)
    parser.add_argument("--sha256",required=True)
    parser.add_argument("--head",required=True)
    parser.add_argument("--tree",required=True)
    parser.add_argument("--verify-only",action="store_true")
    parser.add_argument("--expected-tests",type=int)
    parser.add_argument("--test-file",choices=SUPPORTED_TEST_FILES+(JODATA_TEST,))
    parser.add_argument("--repository",choices=(LEGACY_REPO,JODATA_REPO),default=LEGACY_REPO)
    parser.add_argument("--issue",type=int)

    parser.add_argument("--candidate-file",type=Path)
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--candidate-tests",type=int)
    args = parser.parse_args()
    repository_fields(args.repository,args.issue)
    candidate_mode=any(v is not None for v in (args.candidate_file,args.candidate_sha256,args.candidate_tests))
    if candidate_mode:
        need((args.repository==JODATA_REPO and args.issue is not None
              or args.repository==LEGACY_REPO and args.test_file in (
                  "tests/test_work_source_capsule.py", "tests/test_handoff_ci_observation.py"))
             and not args.verify_only
             and args.candidate_file is not None and args.candidate_sha256 is not None
             and args.candidate_tests is not None, "CANDIDATE_PROFILE_INVALID")
    selected = args.test_file or (JODATA_TEST if args.repository == JODATA_REPO else CORE_BASELINES[0])
    paths = baseline_paths(selected,args.repository)
    if args.repository == JODATA_REPO and not args.verify_only:
        need(args.expected_tests == JODATA_COUNT, "PROJECT_BASELINE_COUNT_MISMATCH")
    if not args.verify_only and (args.expected_tests is None or args.expected_tests < 1):
        parser.error("--expected-tests must pin the exact unchanged baseline count")
    with tempfile.TemporaryDirectory(prefix="jotasks-source-preflight-") as directory:
        root = Path(directory)/"source"
        root.mkdir()
        result = verify(args.archive,args.sha256,args.head,args.tree,
                        None if args.verify_only else root, repository=args.repository, issue=args.issue)
        print("SOURCE_BYTES_VERIFIED",json.dumps(result,sort_keys=True),flush=True)
        if args.verify_only:
            return
        need(all((root/file).is_file() for file in paths), "BASELINE_FILE_MISSING")
        candidate_info=None
        if candidate_mode:
            candidate_raw=read_candidate(args.candidate_file,args.candidate_sha256)
            # Existing JoData profile is unchanged. For JoTasks, independently
            # count the selected direct test methods; the isolated driver also
            # verifies total suite discovery and execution before and after.
            original=(root/selected).read_bytes()
            count=JODATA_COUNT
            if args.repository==LEGACY_REPO:
                module=ast.parse(original)
                count=sum(1 for cls in module.body if isinstance(cls,ast.ClassDef)
                    for fn in cls.body if isinstance(fn,ast.FunctionDef)
                    and fn.name.startswith("test_"))
            extra=args.candidate_tests-args.expected_tests
            need(1<=extra<=8,"CANDIDATE_COUNT_MISMATCH")
            candidate_info=candidate_policy(original,candidate_raw,count+extra,
                                            baseline_count=count)
            candidate_path=Path(directory)/"candidate.py"
            with candidate_path.open("xb") as f:
                f.write(candidate_raw)
            candidate_path.chmod(0o444)
            print("PROJECT_CANDIDATE_SCOPE_VERIFIED",json.dumps(candidate_info,sort_keys=True),flush=True)
        outer = os.readlink("/proc/self/ns/net")
        # Use the distro's confined bwrap entry point (also used by the
        # existing intervals functional verifier), not an outer unshare.
        # All namespaces are isolated and nested user namespaces forbidden.
        cmd = ["/usr/bin/env","-i","PATH=/usr/bin:/bin",
               "/usr/bin/bwrap","--unshare-all","--unshare-user","--unshare-pid",
               "--disable-userns","--die-with-parent","--new-session",
               "--ro-bind","/usr","/usr","--symlink","usr/lib","/lib",
               "--symlink","usr/lib64","/lib64","--symlink","usr/bin","/bin",
               "--proc","/proc","--dev","/dev",
               "--tmpfs","/tmp","--ro-bind",str(root),"/src","--chdir","/tmp",
               "--remount-ro","/",
               "--cap-drop","ALL","--clearenv","--setenv","PATH","/usr/bin:/bin",
               "--setenv","HOME","/tmp/home","--setenv","JOTASKS_DATA","/tmp/data",
               "--setenv","TMPDIR","/tmp","--setenv","LC_ALL","C.UTF-8",
               "/usr/bin/python3","-ISB","-c",DRIVER,outer,json.dumps(paths),str(args.expected_tests)]
        if args.repository != LEGACY_REPO:
            cmd.append(args.repository)
        subprocess.run(cmd,check=True,timeout=120)
        verify(args.archive,args.sha256,args.head,args.tree,repository=args.repository,issue=args.issue)
        print("BASELINE_PREFLIGHT_PASS_NO_CLAIM_NO_DISPATCH",flush=True)
        if candidate_mode:
            need(sha(candidate_path.read_bytes())==args.candidate_sha256,
                 "CANDIDATE_DIGEST_MISMATCH")
            # Same isolation and source mount; only the one verified regular
            # test-file snapshot is overlaid, read-only, before Python starts.
            candidate_cmd=list(cmd)
            idx=candidate_cmd.index("--chdir")
            candidate_cmd[idx:idx]=["--ro-bind",str(candidate_path),"/src/"+selected]
            if args.repository==LEGACY_REPO:
                candidate_cmd[-1]=str(args.candidate_tests)
                candidate_cmd.append(LEGACY_REPO)
            else:
                candidate_cmd[-2]=str(args.candidate_tests)
            candidate_cmd.append("candidate")
            subprocess.run(candidate_cmd,check=True,timeout=120)
            verify(args.archive,args.sha256,args.head,args.tree,repository=args.repository,issue=args.issue)
            need(sha(candidate_path.read_bytes())==args.candidate_sha256,
                 "CANDIDATE_DIGEST_MISMATCH")
            print("PROJECT_CANDIDATE_PREFLIGHT_PASS_NO_CLAIM_NO_DISPATCH",
                  json.dumps(candidate_info,sort_keys=True),flush=True)


if __name__=="__main__":
    main()
