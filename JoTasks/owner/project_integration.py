"""Conservative opt-in integration of one new, ordinary JoDiag telemetry test.

All main-branch writes use the normal protected PR merge API with an expected
head. No settings changes, force push, deployment, direct main ref update,
model tools or automatic rollback merge. Work and existing draft grants are
not widened.
"""
import ast
import math
import re
from ops.runner import native_systemd as profile

DRAFT = "public-source-draft-and-hosted-ci-no-merge"
ACTION = "public-jodiag-telemetry-test-protected-merge-v1"
PROJECT = "jodiag"
DIAG_ACTION = "public-jodiag-offline-test-protected-merge-v2"
DATA_ACTION = "public-jodata-pagination-test-protected-merge-v1"
CODE_ACTION = "public-jodiag-numeric-fix-protected-merge-v1"
GUARD_ACTION = "public-jodiag-numeric-guard-protected-merge-v2"
DATA_GUARD_ACTION = "public-jodata-pagination-guard-protected-merge-v1"
SOURCE_ACTIONS = frozenset((CODE_ACTION, GUARD_ACTION, DATA_GUARD_ACTION))
REVIEW_ACTION = "public-exact-reviewed-pr-protected-merge-v1"
ACTIONS_APP = 15368
INSTRUCTION = ("\nIntegration scope: add exactly ONE new top-level tests/test_*.py "
               "ordinary unittest file for jodiag.telemetry. Import unittest "
               "and only needed Series, layout, segments, obd_series or lpg_series "
               "from jodiag.telemetry. Use simple local data and assertions, no "
               "external effects, setup hooks, other imports or changes to existing "
               "files. If this cannot accomplish the full goal, return unsupported.")
DOMAIN_FUNCTIONS = frozenset(("layout","segments","obd_series","lpg_series"))
IMPORTS = DOMAIN_FUNCTIONS | {"Series"}
BUILTINS = frozenset(("len","range","float","int","bool","str","tuple","list",
                      "dict","set","sorted","zip","enumerate","min","max","sum",
                      "all","any","abs","round"))
EXCEPTIONS = frozenset(("ValueError","TypeError"))
ASSERTIONS = frozenset(("assertEqual","assertNotEqual","assertTrue","assertFalse",
    "assertIsNone","assertIsNotNone","assertIs","assertIsNot","assertIn","assertNotIn",
    "assertAlmostEqual","assertGreater","assertGreaterEqual","assertLess",
    "assertLessEqual","assertRaises","assertRaisesRegex","assertSequenceEqual",
    "assertCountEqual","assertListEqual","assertTupleEqual","assertDictEqual"))
FIELDS = frozenset(("label","unit","axis","points"))
ALLOWED = (ast.Assign,ast.Expr,ast.For,ast.With,ast.withitem,ast.If,
    ast.Call,ast.keyword,ast.Name,ast.Load,ast.Store,ast.Constant,ast.Attribute,
    ast.Tuple,ast.List,ast.Dict,ast.Set,ast.Subscript,ast.Slice,ast.UnaryOp,
    ast.USub,ast.UAdd,ast.Not,ast.BinOp,ast.Add,ast.Sub,ast.Mult,ast.Div,
    ast.Mod,ast.Compare,ast.Eq,ast.NotEq,ast.Is,ast.IsNot,ast.In,ast.NotIn,
    ast.Lt,ast.LtE,ast.Gt,ast.GtE,ast.BoolOp,ast.And,ast.Or,
    ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp,ast.comprehension)


def need(ok,reason):
    if not ok:raise ValueError(reason)


# Versioned scope is selected by the authenticated owner, never the model.
# Keep the original action and instruction byte-identical for old requests.
SCOPES = {
    ACTION: {"project":"jodiag", "instruction":INSTRUCTION,
             "imports":{"jodiag.telemetry":IMPORTS},
             "functions":DOMAIN_FUNCTIONS,
             "required":("jodiag/telemetry.py",),
             "optional":("jodiag/lpg.py","tests/test_telemetry.py")},
    DIAG_ACTION: {"project":"jodiag",
        "instruction":("\nIntegration scope: add exactly ONE new top-level tests/test_*.py ordinary unittest file "
                       "for offline telemetry, measurement validation or manual time comparison. Import unittest "
                       "and only Series, layout, segments, obd_series, lpg_series from jodiag.telemetry; "
                       "validate, series, analyze from jodiag.measure_import; or prepare from jodiag.measure_compare. "
                       "Use simple local data and assertions. All existing files are read-only. No file load, devices, "
                       "external effects, setup hooks or other imports. If the full goal cannot be accomplished, return unsupported."),
        "imports":{"jodiag.telemetry":IMPORTS,
                   "jodiag.measure_import":frozenset(("validate","series","analyze")),
                   "jodiag.measure_compare":frozenset(("prepare",))},
        "functions":DOMAIN_FUNCTIONS|{"validate","series","analyze","prepare"},
        "required":("jodiag/telemetry.py","jodiag/measure_import.py","jodiag/measure_compare.py"),
        "optional":("jodiag/lpg.py","tests/test_telemetry.py","tests/test_measure_import.py","tests/test_measure_compare.py")},
    DATA_ACTION: {"project":"jodata",
        "instruction":("\nIntegration scope: add exactly ONE new top-level tests/test_*.py ordinary unittest file "
                       "for the pure duplicate review pagination function duplicate_next_page in jodata.duplicate_pages. "
                       "Import unittest and duplicate_next_page directly. Use synthetic rows and cursors, no database, "
                       "filesystem, deletion, external effects, setup hooks or other imports. Existing source and tests "
                       "are read-only. If the full goal cannot be accomplished, return unsupported."),
        "imports":{"jodata.duplicate_pages":frozenset(("duplicate_next_page",))},
        "functions":frozenset(("duplicate_next_page",)),
        "required":("jodata/duplicate_pages.py",),
        "optional":("tests/test_duplicate_pages.py",)},
}
# Separate opt-in: only numeric literals and comparison/arithmetic operators
# inside existing reviewed pure functions. No general source-merge grant.
CODE_FUNCTIONS={"jodiag/telemetry.py":frozenset(("layout","segments","obd_series","lpg_series","finite_number")),
                "jodiag/measure_import.py":frozenset(("validate","series","analyze")),
                "jodiag/measure_compare.py":frozenset(("prepare",))}
SCOPES[CODE_ACTION]=dict(SCOPES[DIAG_ACTION],instruction=(
    "\nProtected numeric-fix scope: only change existing numeric literals or comparison/arithmetic operators "
    "with a numeric literal operand inside the existing pure functions in jodiag/telemetry.py, measure_import.py, measure_compare.py. "
    "No new functions, imports, calls, statements, signatures or other source files. Add exactly one NEW "
    "top-level tests/test_*.py file using ordinary unittest, direct imports of the allowed offline functions "
    "and simple local data/assertions. Existing tests are read-only. At least one permitted source change is required. "
    "If the full goal cannot be accomplished, return unsupported. No hardware, "
    "file access, network, CI changes or installation."))
SCOPES[GUARD_ACTION]=dict(SCOPES[CODE_ACTION],instruction=(
    "\nProtected numeric correction v2: numeric literals/operators with numeric literal operands in existing "
    "offline functions of telemetry.py, measure_import.py, measure_compare.py, or add pure numeric ValueError "
    "guards before the final return of telemetry.layout or before the metadata assignment in measure_compare.prepare. "
    "For guards preserve ALL existing statements; use only simple comparisons/arithmetic, math.isfinite, and "
    "in prepare any/all over combined Series.points (for s in combined for x,y in s.points). No assignments, "
    "new functions, imports, other calls or other source files. Add exactly one NEW tests/test_*.py with "
    "ordinary unittest, allowed direct offline function imports and local synthetic data/assertions. Existing "
    "tests read-only. Real source change required. If not possible return unsupported. No hardware, file, network or CI changes."))
DATA_SOURCE_PATH="jodata/duplicate_pages.py"
SCOPES[DATA_GUARD_ACTION]=dict(SCOPES[DATA_ACTION],instruction=(
    "\nProtected JoData offline pagination validation: only strengthen the input guard in duplicate_next_page "
    "by adding `type(processed) is not int or` to the existing progress condition (same error), or insert guards "
    "at entry: `if phase not in (\"priority\", \"sweep\"):` raise ValueError(\"DUPLICATE_PAGE_PHASE\"); "
    "`if type(limit) is not int or not 1 <= limit <= 240:` raise ValueError(\"DUPLICATE_PAGE_LIMIT\"). "
    "Keep valid behavior, bounds, cursor and completion logic unchanged. "
    "No database, filesystem, deletion, runtime, installation, imports or unrelated edits. Add exactly one NEW "
    "tests/test_*.py with plain unittest classes and test_*(self) methods directly calling duplicate_next_page; "
    "synthetic rows/cursors, local fixtures and assertions only, no class attributes or setup. Existing tests read-only. "
    "If the complete objective cannot be covered return unsupported."))
NEW_ACTIONS={"jodiag":DIAG_ACTION,"jodata":DATA_ACTION}


# This is a separate operator approval of an already reviewed immutable
# revision, never an extension of a generated-code or draft-only grant.
REVIEW_REFERENCE = re.compile(r"(JoData|JoDiag): PR #?([1-9][0-9]{0,6}) übernehmen",re.I)
REVIEW_PIN = re.compile(r"(JoData|JoDiag): PR #([1-9][0-9]{0,6}) übernehmen; Basis ([0-9a-f]{40}); Kopf ([0-9a-f]{40}); Baum ([0-9a-f]{40})")


def reviewed_pin(goal):
    m=REVIEW_PIN.fullmatch(goal) if type(goal) is str else None
    if not m:return None
    return {"project":m[1].lower(),"pr":int(m[2]),"base":m[3],"head":m[4],"tree":m[5]}


def reviewed_goal(pin):
    name={"jodata":"JoData","jodiag":"JoDiag"}[pin["project"]]
    return f'{name}: PR #{pin["pr"]} übernehmen; Basis {pin["base"]}; Kopf {pin["head"]}; Baum {pin["tree"]}'


def enabled(grant):
    return grant.get("action") in SCOPES or grant.get("action")==REVIEW_ACTION


def valid_action(grant):
    if grant.get("action")==REVIEW_ACTION:
        pin=reviewed_pin(grant.get("goal"))
        return (pin is not None and pin["project"]==grant.get("project")
                and grant.get("provider")=="reviewed" and "routing" not in grant
                and "automatic_fallback" not in grant and "decompose" not in grant)
    return grant.get("action")==DRAFT or (enabled(grant) and
        grant.get("project")==SCOPES[grant["action"]]["project"]
        and type(grant.get("routing")) is dict and grant["routing"].get("version") in (3,4)
        and (grant.get("action") not in SOURCE_ACTIONS or grant.get("provider") in ("gemini","codex")))


def goal_for(grant,goal):
    return goal+SCOPES[grant["action"]]["instruction"] if grant["action"] in SCOPES else goal


def test_path(path):
    return type(path) is str and re.fullmatch(r"tests/test_[A-Za-z0-9_]+[.]py",path) is not None


REFERENCE = "jodiag/telemetry.py"
OPTIONAL_REFERENCES = ("jodiag/lpg.py", "tests/test_telemetry.py")


def complete_paths(paths,catalog,action=ACTION):
    """The owner supplies reference source, not additional edit permission."""
    existing=set(catalog)
    new=set(paths)-existing
    need(len(new)==1 and all(test_path(path) for path in new),
         "PROJECT_INTEGRATION_SCOPE")
    scope=SCOPES[action]
    required=set(scope["required"])
    if action in SOURCE_ACTIONS:
        need((set(paths)&existing)<=(required|set(scope["optional"])),"PROJECT_INTEGRATION_SCOPE")
    need(required<=existing,"PROJECT_INTEGRATION_CONTEXT")
    # Reference inputs never expand the independently checked write scope.
    result=sorted(set(paths)|required|(set(scope["optional"])&existing))
    need(len(result)<=12,"PROJECT_INTEGRATION_CONTEXT")
    return result


def require_context(context,action=ACTION):
    need(type(context) is dict and all(type(context.get(p)) is str and bool(context[p].strip())
         for p in SCOPES[action]["required"]),"PROJECT_INTEGRATION_CONTEXT")


def plain_doc(n):
    return isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant) and type(n.value.value) is str


def local_name(name):
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*",name)) and not name.startswith("_")


# Fixed diagnostic categories, never rejected model text or raw source.
CORRECTION_HINTS = {
    "historical_scope": "The previous complete proposal was rejected by the offline test scope validator; exact subcategory was not recorded.",
    "edit_target": "Only the single selected NEW tests/test_*.py file may be edited. All reference files are read-only.",
    "syntax": "Use valid, small, plain Python unittest source.",
    "imports": "Use only direct imports of the allowed domain functions and unittest or from unittest import TestCase. No aliases, other imports or module-qualified domain calls.",
    "top_level": "Only an optional module docstring, permitted imports and ordinary unittest classes are allowed at module level. No runner guard or helper functions.",
    "class": "Use plain unittest.TestCase classes without decorators or extra bases.",
    "method": "Each class contains only test_* methods accepting exactly self, without annotations, defaults, decorators, setup hooks or helper methods.",
    "structure": "Use simple assignments to local names, literals, loops, comparisons, indexing, direct calls and self.assert* or self.subTest. No f-strings, lambdas, starred arguments, mutations of indexed or attribute values or other Python constructs.",
    "local": "Use simple local variable names without shadowing imported names, builtins, exceptions or self.",
    "attribute": "Use only permitted result fields and self assertions; use dictionary indexing, not dict.get or other object methods.",
    "call": "Call domain functions directly, supported simple builtins, or self assertions and self.subTest. No arbitrary methods or dynamic calls.",
    "assertion": "Every test method must directly call a permitted domain function and contain an actual assertion about its behavior.",
}


class ScopeRejection(ValueError):
    def __init__(self, detail):
        assert detail in CORRECTION_HINTS
        super().__init__("PROJECT_INTEGRATION_SCOPE")
        self.detail=detail


# These errors are emitted only by local validation of a returned proposal,
# never by a transport or a remote write. Do not retry an uncertain operation.
SOURCE_EDIT_ERRORS={
    "PROJECT_EDIT_FORMAT":"edit_format", "PROJECT_EDIT_COUNT":"edit_format",
    "PROJECT_MODEL_FORMAT":"edit_format",
    "PROJECT_EDIT_CONTEXT":"edit_context", "PROJECT_EMPTY_EDIT":"edit_context",
    "PROJECT_SYNTAX":"syntax", "PROJECT_NEW_TEST_REQUIRED":"missing_test",
    "PROJECT_EXISTING_TEST_CHANGED":"existing_test", "PROJECT_PATH_SCOPE":"source_paths",
    "PROJECT_CODE_SCOPE":"source_scope", "PROJECT_EDIT_SIZE":"edit_format",
}
SOURCE_CORRECTION_HINTS={**CORRECTION_HINTS,
    "edit_format":"Return valid bounded edit objects with path, old and new; no extra fields.",
    "edit_context":"Match each old snippet exactly once in the supplied original context; avoid overlapping edits.",
    "missing_test":"Supply a real source correction plus a new test method in the selected new test file.",
    "existing_test":"All existing tests are read-only; only the selected new test file may be added.",
    "source_paths":"Edit only authorized source files in the supplied context and the selected new test file.",
    "source_scope":"Use only authorized numeric substitutions or pure numeric guards; preserve every other source statement.",
}
SOURCE_CORRECTION_DETAILS=frozenset(SOURCE_CORRECTION_HINTS)-{"historical_scope","edit_target"}


def source_correction_instruction(detail):
    # Only the rejected new test grammar, not the source-code permission,
    # changes in the retry prompt. Keep the complete original objective.
    need(detail in SOURCE_CORRECTION_DETAILS,"PROJECT_SCOPE_CORRECTION")
    return ("\nConfirmed pre-publication test rejection: "+SOURCE_CORRECTION_HINTS[detail]+
            " Return the complete permitted source correction AND exactly one new selected test file (old empty). "
            "Use plain unittest classes; every method test_*(self) directly calls the allowed function and asserts. "
            "No helpers, setUp, aliases, annotations, decorators, main guard, arbitrary calls or existing test edits. "
            "Repeat literal fixtures inside test methods; use indexing, self.assertRaises/Equal, subTest. "
            "No dict.get, **unpacking, indexed assignments or mutations. If impossible return unsupported.")


def source_retry_goal(grant,detail):
    """Never truncate the operator objective. Compact redundant prompt prose
    only when necessary to stay within the fixed native request size."""
    if grant["action"]==DATA_GUARD_ACTION and detail=="source_scope":
        full=goal_for(grant,grant["goal"])+"\nRejected: preserve every original statement except the exact progress type guard or new phase/limit entry rejection. Return full source change AND one new plain unittest file; no class fixtures, setup or existing test edits."
    else:full=goal_for(grant,grant["goal"])+source_correction_instruction(detail)
    if len(full.encode())<=profile.PLAN_LIMIT:return full
    scope=("\nSame scope: only numeric literals or comparison/arithmetic operators with numeric literal operand "
           "in approved existing pure functions of telemetry.py, measure_import.py, measure_compare.py. ")
    if grant["action"]==DATA_GUARD_ACTION:
        scope=("\nSame scope: duplicate_next_page in jodata/duplicate_pages.py only. Strengthen processed exact int validation "
               "or add phase/limit rejection guards at entry. Preserve all valid behavior and cursor/completion logic. ")
    if grant["action"]==GUARD_ACTION:
        scope+=("Or pure numeric ValueError guards at layout return or prepare metadata; preserve all statements; "
                "math.isfinite, any/all over combined Series.points. ")
    scope+=("No other changes, calls, imports or effects. Real source fix AND one selected NEW tests/test_*.py. "
            "Existing tests read-only. Plain unittest, direct imports, test_*(self), domain call and assertion. "
            "No helpers, annotations, aliases, setup, mutations, hardware, I/O, network, CI/install. Unsupported if impossible. ")
    short={"structure":"Use literal data, local assignments, loops, comparisons and indexing; no starred args.",
           "imports":"Use only direct allowed domain imports and unittest.",
           "attribute":"Use indexing, allowed Series fields and self assertions.",
           "call":"Only direct domain calls, simple builtins, self assertions/subTest.",
           "method":"Only test_*(self) methods, no helpers, defaults, annotations or decorators.",
           "source_scope":"Preserve all original source except the authorized numeric edit/guard."}
    return grant["goal"]+scope+"Fix: "+("Only strengthen the exact pagination input validation; preserve other statements." if grant["action"]==DATA_GUARD_ACTION and detail=="source_scope" else short.get(detail,SOURCE_CORRECTION_HINTS[detail]))


def source_ci_repair_goal(grant,diagnostics):
    """Repair the existing candidate, never rewrite its acceptance tests."""
    scope=("\nConfirmed failed PR tests. Change only previously changed source files, relative to original main: "
           "numeric literals or comparison/arithmetic operators with numeric literal operand in approved pure functions. ")
    if grant["action"]==DATA_GUARD_ACTION:
        scope=("\nConfirmed failed PR tests. Change only previously changed duplicate_next_page input guards for exact int processed, "
               "valid phase and limit. Keep cursor/completion logic and all valid behavior unchanged. ")
    if grant["action"]==GUARD_ACTION:
        scope+=("Or pure numeric ValueError guards at layout return or prepare metadata, preserving all other statements; "
                "math.isfinite, any/all over combined Series.points. ")
    scope+=("Keep ALL tests, including the new regression file, byte-identical. No other paths, functions, imports, calls, "
            "effects, hardware, I/O, network, CI/install. Return unsupported if this cannot fix the full goal. "
            "Failed test identifiers (data): ")
    result=grant["goal"]+scope
    for item in diagnostics:
        addition=(", " if not result.endswith(": ") else "")+item
        if len((result+addition).encode())<=profile.PLAN_LIMIT:result+=addition
    return result.rstrip()


def correction_instruction(detail):
    need(detail in CORRECTION_HINTS,"PROJECT_SCOPE_CORRECTION")
    return ("\nConfirmed pre-publication rejection. Correct the entire original goal within the SAME scope. "
            + CORRECTION_HINTS[detail] +
            " Return exactly one edit for the selected null-context test file, old empty, new complete source. "
            "Use plain unittest.TestCase test methods, each directly calling an allowed function and asserting "
            "its result or expected exception. No type annotations, aliases, setup, main guard, f-strings, "
            "dict.get, arbitrary methods, helper functions, external effects or edits to reference files. "
            "Use literal data, indexing and ordinary self.assertEqual/assertRaises etc. If impossible, return unsupported.")


# Versioned prompt only: no expansion of the existing AST allowlist.
# Examples must themselves pass test_source and the planned-function gate.
CONTRACT_EXAMPLES={
    "validate": """import unittest
from jodiag.measure_import import validate
class ValidationTests(unittest.TestCase):
    def test_bad_time(self):
        base = {"schema": "jodiag.measure.v1", "kind": "simulation", "source": "synthetic", "calibration_status": "not_applicable", "channels": {"a": "V"}}
        for t in (True, "1", -1, float("nan"), float("inf")):
            with self.subTest(t=t):
                with self.assertRaises(ValueError):
                    validate(dict(base, samples=[{"time_s": t, "a": 0}]))
""",
    "series": """import unittest
from jodiag.measure_import import series
class SeriesTests(unittest.TestCase):
    def test_missing(self):
        data = {"schema": "jodiag.measure.v1", "kind": "simulation", "source": "synthetic", "calibration_status": "not_applicable", "channels": {"a": "V"}, "samples": [{"time_s": 0}]}
        self.assertEqual(series(data)[0].points, ((0, None),))
""",
    "analyze": """import unittest
from jodiag.measure_import import analyze
class AnalysisTests(unittest.TestCase):
    def test_missing(self):
        data = {"schema": "jodiag.measure.v1", "kind": "simulation", "source": "synthetic", "calibration_status": "not_applicable", "channels": {"a": "V"}, "samples": [{"time_s": 0}]}
        self.assertIsNone(analyze(data)["channels"]["a"]["min"])
""",
}


def planned_contract(grant):
    task=grant["order"]["plan"]["tasks"][grant["order"]["index"]]
    action=grant["action"];function=task["function"]
    policy=SCOPES[action]
    module=next(m for m,names in policy["imports"].items() if function in names)
    imports=function
    if module=="jodiag.telemetry":imports+=", Series"
    example=CONTRACT_EXAMPLES.get(function)
    # Keep the complete goal below the existing native request text bound.
    # This is a grammar example, not acceptance criteria or a supplied solution.
    hint=("\nOne NEW file only; all existing files read-only. Import unittest; from "+module+" import "+imports+". "
          "Each test_* method takes only self and directly calls "+function+" with an assertion. "
          "Only imports/classes at module level; no helpers, constants, setup or main guard. "
          "In methods use local assignments, literal containers, for/if/with, comprehensions, indexing, direct calls. "
          "Build variants with dict(base, key=value), NOT **unpacking, dict methods, indexed assignments or del. "
          "Use self.assertRaises(ValueError) as a with block, self.assertEqual and self.subTest. "
          "No aliases, annotations, f-strings, ternary, try, lambda, starred args, arbitrary methods, I/O or devices. "
          "Read dict keys by indexing; Series fields label/unit/axis/points. No other attributes. "
          "Use simple expressions and float('nan')/float('inf'). Cover the ENTIRE objective or unsupported.")
    if example is not None:
        # Compact a validated example into the available goal budget while
        # retaining literal fixture fields and the exact supported syntax.
        hint+="\nSyntax example ONLY (not the whole task):\n"+example.strip()
    if len((grant["goal"]+hint).encode("utf-8"))>profile.PLAN_LIMIT-180:
        # Full fixture still appears in the source context. Never truncate goal.
        hint=hint.split("\nSyntax example ONLY",1)[0]
    return hint


def test_source(raw,action=ACTION):
    """Syntactic restriction, not a proof of semantic correctness.

    No executable module/class setup, dynamic dispatch, arbitrary imports,
    file/network/process calls, or changes to existing tests. The real CI
    remains mandatory. Only a narrow set of already reviewed pure functions.
    """
    detail="syntax"
    def need(ok,reason):
        if not ok:raise ScopeRejection(detail)
    need(type(raw) is str and 0<len(raw.encode())<=32768,"PROJECT_INTEGRATION_SCOPE")
    try:tree=ast.parse(raw)
    except SyntaxError:raise ScopeRejection("syntax") from None
    scope="PROJECT_INTEGRATION_SCOPE"
    policy=SCOPES[action]
    allowed_imports=policy["imports"]
    symbols=frozenset().union(*allowed_imports.values())
    nodes=list(tree.body)
    if nodes and plain_doc(nodes[0]):nodes.pop(0)
    imported=set(); classes=[]
    for n in nodes:
        detail="imports"
        if isinstance(n,ast.Import):
            need(not classes and len(n.names)==1 and n.names[0].name=="unittest"
                 and n.names[0].asname is None and "unittest" not in imported,scope)
            imported.add("unittest")
        elif isinstance(n,ast.ImportFrom):
            need(not classes and n.level==0 and n.module in ({"unittest"}|set(allowed_imports)),scope)
            allow={"TestCase"} if n.module=="unittest" else allowed_imports[n.module]
            for a in n.names:
                need(a.name in allow and a.asname is None and a.name not in imported,scope)
                imported.add(a.name)
        elif isinstance(n,ast.ClassDef):
            classes.append(n)
        else:raise ScopeRejection("top_level")
    detail="class"
    need(bool(classes) and len({c.name for c in classes})==len(classes),scope)
    protected=imported|BUILTINS|EXCEPTIONS|{"self"}|{c.name for c in classes}
    for c in classes:
        detail="class"
        need(local_name(c.name) and c.name not in imported|BUILTINS|EXCEPTIONS
             and not c.decorator_list and not c.keywords and len(c.bases)==1
             and (("unittest" in imported and ast.unparse(c.bases[0])=="unittest.TestCase")
                  or ("TestCase" in imported and ast.unparse(c.bases[0])=="TestCase")),scope)
        detail="method"
        methods=list(c.body)
        if methods and plain_doc(methods[0]):methods.pop(0)
        need(bool(methods) and all(isinstance(m,ast.FunctionDef) for m in methods)
             and len({m.name for m in methods})==len(methods),scope)
        for m in methods:
            detail="method"
            a=m.args
            need(m.name.startswith("test_") and local_name(m.name) and not m.decorator_list
                 and m.returns is None and not a.posonlyargs and not a.kwonlyargs
                 and not a.vararg and not a.kwarg and not a.defaults
                 and len(a.args)==1 and a.args[0].arg=="self" and a.args[0].annotation is None,scope)
            body=list(m.body)
            if body and plain_doc(body[0]):body.pop(0)
            walked=[x for stmt in body for x in ast.walk(stmt)]
            detail="structure"
            need(bool(walked) and all(isinstance(x,ALLOWED) for x in walked),scope)
            detail="local"
            locals_={n.id for n in walked if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
            need(all(local_name(n) for n in locals_) and not locals_&protected,scope)
            domain=False;assertion=False
            for n in walked:
                if isinstance(n,ast.Name):
                    detail="local"
                    need(n.id in locals_|imported|BUILTINS|EXCEPTIONS|{"self"},scope)
                elif isinstance(n,ast.Attribute):
                    detail="attribute"
                    is_self=isinstance(n.value,ast.Name) and n.value.id=="self"
                    need(isinstance(n.ctx,ast.Load) and
                         (n.attr in ASSERTIONS|{"subTest"} if is_self else n.attr in FIELDS),scope)
                elif isinstance(n,ast.Call):
                    detail="call"
                    if isinstance(n.func,ast.Name):
                        name=n.func.id
                        need(name in (imported&symbols)|BUILTINS,scope)
                        domain|=name in policy["functions"]
                    else:
                        need(isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name)
                             and n.func.value.id=="self" and n.func.attr in ASSERTIONS|{"subTest"},scope)
                        assertion|=n.func.attr in ASSERTIONS
                    need(all(k.arg is not None for k in n.keywords),scope)
                elif isinstance(n,ast.comprehension):
                    detail="structure"
                    need(n.is_async==0,scope)
                elif isinstance(n,ast.Subscript):
                    detail="structure"
                    need(isinstance(n.ctx,ast.Load),scope)
                elif isinstance(n,ast.Dict):
                    detail="structure"
                    need(all(k is not None for k in n.keys),scope)
            detail="assertion"
            need(domain and assertion,scope)
    return True


def planned_test_scope(grant,files):
    """AI decomposition cannot expand the exact file or function selected."""
    order=grant.get("order") or {}
    if order.get("version")!=2:return
    task=order["plan"]["tasks"][order["index"]]
    if set(files)!={task["test_file"]}:
        raise ScopeRejection("edit_target")
    # The existing AST safety gate is still mandatory. Additionally each
    # test must exercise the concrete approved-plan function, not a different
    # allowed domain function (which would silently drift from the plan).
    raw=files[task["test_file"]]
    test_source(raw,grant["action"])
    tree=ast.parse(raw)
    for cls in (n for n in tree.body if isinstance(n,ast.ClassDef)):
        for method in (n for n in cls.body if isinstance(n,ast.FunctionDef)):
            if not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                       and n.func.id==task["function"] for n in ast.walk(method)):
                raise ScopeRejection("assertion")


class NumericShape(ast.NodeTransformer):
    """Normalize only bounded numeric literals and ordinary operator choices.

    Everything else, including control flow, names, imports, calls and string
    constants, must remain structurally identical to the approved base.
    """
    def visit_Constant(self,node):
        if type(node.value) in (int,float):
            need(abs(node.value)<=10**12 and math.isfinite(node.value),"PROJECT_CODE_SCOPE")
            return ast.Constant(value=0)
        return node

    @staticmethod
    def number(node):
        return (isinstance(node,ast.Constant) and type(node.value) in (int,float)
                or isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub))
                and isinstance(node.operand,ast.Constant) and type(node.operand.value) in (int,float))

    def visit_Compare(self,node):
        operands=[node.left]+node.comparators
        for i,op in enumerate(node.ops):
            if isinstance(op,(ast.Lt,ast.LtE,ast.Gt,ast.GtE,ast.Eq,ast.NotEq)) and (
                    self.number(operands[i]) or self.number(operands[i+1])):
                node.ops[i]=ast.Eq()
        return self.generic_visit(node)

    def visit_BinOp(self,node):
        if isinstance(node.op,(ast.Add,ast.Sub,ast.Mult,ast.Div)) and (
                self.number(node.left) or self.number(node.right)):
            node.op=ast.Add()
        return self.generic_visit(node)


def numeric_source_change(path,before,after):
    need(path in CODE_FUNCTIONS and type(before) is str and type(after) is str,
         "PROJECT_CODE_SCOPE")
    try:
        original=ast.parse(before.encode("utf-8"));updated=ast.parse(after.encode("utf-8"))
    except (SyntaxError,UnicodeError):
        raise ValueError("PROJECT_CODE_SCOPE") from None
    need(ast.dump(original)!=ast.dump(updated),"PROJECT_CODE_SCOPE")
    def shape(tree):
        for n in tree.body:
            if isinstance(n,ast.FunctionDef) and n.name in CODE_FUNCTIONS[path]:
                n.body=[NumericShape().visit(stmt) for stmt in n.body]
        return ast.dump(tree,include_attributes=False)
    need(shape(original)==shape(updated),"PROJECT_CODE_SCOPE")
    return True


def _dump(node):
    return ast.dump(node,include_attributes=False)


def _expr(raw):
    return _dump(ast.parse(raw,mode="eval").body)


# The new scope adds rejection checks only, at existing final calculation
# boundaries. It never allows replacing logic or mutating input data.
_GUARD_LOCALS={"jodiag/telemetry.py":("layout",frozenset(("lo","hi"))),
               "jodiag/measure_compare.py":("prepare",frozenset(("lo","hi","shift","scale")))}


def _guard_expr(node,names,*,comparison):
    if isinstance(node,ast.Name):
        need(node.id in names and isinstance(node.ctx,ast.Load),"PROJECT_CODE_SCOPE")
    elif isinstance(node,ast.Constant):
        need(type(node.value) in (int,float) and abs(node.value)<=10**12 and math.isfinite(node.value),"PROJECT_CODE_SCOPE")
    elif isinstance(node,ast.UnaryOp):
        need(isinstance(node.op,(ast.Not,ast.UAdd,ast.USub)),"PROJECT_CODE_SCOPE")
        _guard_expr(node.operand,names,comparison=comparison)
    elif isinstance(node,ast.BoolOp):
        need(isinstance(node.op,(ast.And,ast.Or)),"PROJECT_CODE_SCOPE")
        for item in node.values:_guard_expr(item,names,comparison=comparison)
    elif isinstance(node,ast.Compare):
        need(all(isinstance(op,(ast.Lt,ast.LtE,ast.Gt,ast.GtE,ast.Eq,ast.NotEq)) for op in node.ops),"PROJECT_CODE_SCOPE")
        for item in (node.left,*node.comparators):_guard_expr(item,names,comparison=comparison)
    elif isinstance(node,ast.BinOp):
        # No division (zero), power or arbitrary expression evaluation.
        need(isinstance(node.op,(ast.Add,ast.Sub,ast.Mult)),"PROJECT_CODE_SCOPE")
        for item in (node.left,node.right):_guard_expr(item,names,comparison=comparison)
    elif isinstance(node,ast.Call):
        need(not node.keywords and len(node.args)==1,"PROJECT_CODE_SCOPE")
        if _dump(node.func)==_expr("math.isfinite"):
            _guard_expr(node.args[0],names,comparison=comparison)
        else:
            need(comparison and isinstance(node.func,ast.Name) and node.func.id in ("any","all")
                 and isinstance(node.args[0],ast.GeneratorExp),"PROJECT_CODE_SCOPE")
            gen=node.args[0]
            # Exact finite traversal over the already produced local series.
            shape=ast.parse("(x for s in combined for x,y in s.points)",mode="eval").body
            need([_dump(g) for g in gen.generators]==[_dump(g) for g in shape.generators],"PROJECT_CODE_SCOPE")
            _guard_expr(gen.elt,names|{"x"},comparison=False)
    else:raise ValueError("PROJECT_CODE_SCOPE")


def guard_source_change(path,before,after):
    need(path in _GUARD_LOCALS and type(before) is str and type(after) is str,"PROJECT_CODE_SCOPE")
    try:
        old=ast.parse(before.encode("utf-8"));new=ast.parse(after.encode("utf-8"))
    except (SyntaxError,UnicodeError):raise ValueError("PROJECT_CODE_SCOPE") from None
    function,names=_GUARD_LOCALS[path]
    def find(tree):
        hits=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==function]
        need(len(hits)==1,"PROJECT_CODE_SCOPE")
        return hits[0]
    a,b=find(old),find(new)
    if function=="layout":
        need(len(a.body)>=2 and isinstance(a.body[-1],ast.Return)
             and _dump(a.body[-2])==_dump(ast.parse("lo,hi=min(xs),max(xs)").body[0]),"PROJECT_CODE_SCOPE")
        at=len(a.body)-1
    else:
        hits=[i for i,n in enumerate(a.body) if isinstance(n,ast.Assign) and len(n.targets)==1
              and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="metadata"]
        need(len(hits)==1 and hits[0]>0,"PROJECT_CODE_SCOPE")
        at=hits[0];prev=a.body[at-1]
        need(isinstance(prev,ast.Assign) and len(prev.targets)==1 and isinstance(prev.targets[0],ast.Name)
             and prev.targets[0].id=="combined","PROJECT_CODE_SCOPE")
    count=len(b.body)-len(a.body)
    need(1<=count<=4,"PROJECT_CODE_SCOPE")
    inserted=b.body[at:at+count]
    for stmt in inserted:
        need(isinstance(stmt,ast.If) and not stmt.orelse and len(stmt.body)==1
             and len(list(ast.walk(stmt.test)))<=100,"PROJECT_CODE_SCOPE")
        failure=stmt.body[0]
        need(isinstance(failure,ast.Raise) and failure.cause is None and isinstance(failure.exc,ast.Call)
             and _dump(failure.exc.func)==_expr("ValueError") and not failure.exc.keywords
             and len(failure.exc.args)==1 and isinstance(failure.exc.args[0],ast.Constant)
             and type(failure.exc.args[0].value) is str and 0<len(failure.exc.args[0].value)<=200,"PROJECT_CODE_SCOPE")
        _guard_expr(stmt.test,names,comparison=function=="prepare")
        need(any(isinstance(n,ast.Name) and n.id in (names|{"combined"}) for n in ast.walk(stmt.test)),"PROJECT_CODE_SCOPE")
    del b.body[at:at+count]
    need(_dump(old)==_dump(new),"PROJECT_CODE_SCOPE")
    return True


def source_paths(action):
    return {DATA_SOURCE_PATH} if action==DATA_GUARD_ACTION else set(CODE_FUNCTIONS)


def data_guard_source_change(before,after):
    """Only exact input-validation edits to the pure pagination function.

    Compare complete AST against original source; no new calls except type(),
    no cursor advancement or completion changes, no database/deletion paths.
    Existing invalid-value error codes stay stable. Phase/limit guards are
    optional and may only reject invalid values at function entry.
    """
    need(type(before) is str and type(after) is str,"PROJECT_CODE_SCOPE")
    try:old=ast.parse(before.encode("utf-8"));new=ast.parse(after.encode("utf-8"))
    except (SyntaxError,UnicodeError):raise ValueError("PROJECT_CODE_SCOPE") from None
    need(_dump(old)!=_dump(new),"PROJECT_CODE_SCOPE")
    def find(tree):
        hits=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="duplicate_next_page"]
        need(len(hits)==1,"PROJECT_CODE_SCOPE");return hits[0]
    a,b=find(old),find(new)
    original=_dump(ast.parse('if not 0 <= processed <= len(rows):\n    raise ValueError("DUPLICATE_PAGE_PROGRESS")').body[0])
    def statement(code):return _dump(ast.parse(code).body[0])
    phase=statement('if phase not in ("priority", "sweep"):\n    raise ValueError("DUPLICATE_PAGE_PHASE")')
    limit=statement('if type(limit) is not int or not 1 <= limit <= 240:\n    raise ValueError("DUPLICATE_PAGE_LIMIT")')
    accepted_progress={statement('if type(processed) is not int or not 0 <= processed <= len(rows):\n    raise ValueError("DUPLICATE_PAGE_PROGRESS")'),
                       statement('if type(processed) != int or not 0 <= processed <= len(rows):\n    raise ValueError("DUPLICATE_PAGE_PROGRESS")')}
    separate=statement('if type(processed) is not int:\n    raise ValueError("DUPLICATE_PAGE_PROGRESS")')
    def normalize(fn):
        at=1 if fn.body and plain_doc(fn.body[0]) else 0
        seen=[]
        while at<len(fn.body) and _dump(fn.body[at]) in {phase,limit,separate}:
            shape=_dump(fn.body[at]);label="phase" if shape==phase else "limit" if shape==limit else "progress"
            need(label not in seen,"PROJECT_CODE_SCOPE");seen.append(label);del fn.body[at]
        need(at<len(fn.body),"PROJECT_CODE_SCOPE")
        shape=_dump(fn.body[at]);need(shape==original or shape in accepted_progress,"PROJECT_CODE_SCOPE")
        if shape in accepted_progress:
            need("progress" not in seen,"PROJECT_CODE_SCOPE");seen.append("progress")
            fn.body[at]=ast.parse('if not 0 <= processed <= len(rows):\n    raise ValueError("DUPLICATE_PAGE_PROGRESS")').body[0]
        return seen
    old_checks,new_checks=normalize(a),normalize(b)
    need(set(old_checks)<set(new_checks) and [x for x in new_checks if x in old_checks]==old_checks
         and _dump(old)==_dump(new),"PROJECT_CODE_SCOPE")
    return True


def code_candidate_scope(state,files,context):
    action=state["grant"]["action"]
    selected={p for p,v in context.items() if v is None}
    need(len(selected)==1 and selected<=set(files) and all(test_path(p) for p in selected)
         and bool(set(files)-selected)
         and set(files)-selected<=source_paths(action)&set(context),"PROJECT_CODE_SCOPE")
    for path in set(files)-selected:
        if action==DATA_GUARD_ACTION:data_guard_source_change(context[path],files[path])
        elif action==GUARD_ACTION:
            try:numeric_source_change(path,context[path],files[path])
            except ValueError:guard_source_change(path,context[path],files[path])
        else:numeric_source_change(path,context[path],files[path])
    raw=files[next(iter(selected))]
    test_source(raw,DATA_GUARD_ACTION if action==DATA_GUARD_ACTION else CODE_ACTION)
    # The syntax gate must inspect the same program Python would load from
    # its actual UTF-8 blob, including any proposed coding declaration.
    try:
        need(ast.dump(ast.parse(raw.encode("utf-8")))==ast.dump(ast.parse(raw)),"PROJECT_CODE_SCOPE")
    except (SyntaxError,UnicodeError):
        raise ValueError("PROJECT_CODE_SCOPE") from None


def candidate_scope(state,files,context):
    """Pure check of the candidate, separate from remote custody checks."""
    if state["grant"]["action"] in SOURCE_ACTIONS:
        return code_candidate_scope(state,files,context)
    selected={p for p,v in context.items() if v is None}
    if len(selected)!=1 or set(files)!=selected or not all(test_path(p) for p in selected):
        raise ScopeRejection("edit_target")
    test_source(next(iter(files.values())),state["grant"]["action"])
    planned_test_scope(state["grant"],files)


def source_repair_scope(state,files,baseline,current):
    """The complete revised delta must satisfy the original source scope.

    No test changes, new targets or dropping the original source change.
    Compare against original main, not merely the already changed PR.
    """
    changed=set(state["changed_paths"])
    need(state["grant"]["action"] in SOURCE_ACTIONS and bool(files)
         and set(baseline)==set(current) and set(files)<=changed&source_paths(state["grant"]["action"])
         and {p for p in current if current[p]!=baseline[p]}==changed,
         "PROJECT_CODE_SCOPE")
    old_delta={p:current[p] for p in changed}
    code_candidate_scope(state,old_delta,baseline)
    revised=current|files
    new_delta={p:revised[p] for p in revised if revised[p]!=baseline[p]}
    need(set(new_delta)==changed and all(current[p]==revised[p] for p in changed if test_path(p)),
         "PROJECT_CODE_SCOPE")
    return code_candidate_scope(state,new_delta,baseline)


def check_edits(remote,state,files):
    g=state["grant"]
    need(valid_action(g) and enabled(g) and remote.project==SCOPES[g["action"]]["project"],
         "PROJECT_INTEGRATION_SCOPE")
    if g["action"] in SOURCE_ACTIONS:
        root,entries=remote.tree(state["base"])
        need(root==state["tree"],"PROJECT_CODE_SCOPE")
        baseline=remote.source(entries,state["paths"])
        if "delivery" in state:
            history=state.get("repair_history",[]);d=state["delivery"]
            need(state["phase"] in ("repairing","publishing") and len(history)==1
                 and history[0]["head"]==d["head"] and history[0]["proof"]==state["proof"]
                 and state["proof"]["passed"] is False and remote.ci(state)==state["proof"],"PROJECT_REPAIR_EVIDENCE")
            head,old=remote.tree(d["head"])
            need(head==d["tree"],"PROJECT_TREE_CHANGED")
            return source_repair_scope(state,files,baseline,remote.source(old,state["paths"]))
        need(set(state.get("changed_paths",[]))<=set(files),"PROJECT_CODE_SCOPE")
        return code_candidate_scope(state,files,baseline)
    need(len(files)==1 and all(test_path(p) for p in files),"PROJECT_INTEGRATION_SCOPE")
    root,entries=remote.tree(state["base"])
    need(root==state["tree"] and not set(files)&{x["path"] for x in entries},
         "PROJECT_INTEGRATION_SCOPE")
    need(set(state.get("changed_paths",[]))<=set(files),"PROJECT_INTEGRATION_SCOPE")
    test_source(next(iter(files.values())),g["action"])
    planned_test_scope(g,files)


def protected(remote,base):
    """Read-only confirmation; the server enforces strict up-to-date checks
    even for administrators. Do not configure or bypass branch protection."""
    p=remote.policy
    need(remote.project in NEW_ACTIONS and p["branch"]=="main","PROJECT_INTEGRATION_SCOPE")
    remote.verify(base)
    repo=remote.api("")
    need(repo.get("allow_merge_commit") is True,"PROJECT_INTEGRATION_PROTECTION")
    branch=remote.api("branches/main")
    need(branch.get("protected") is True and branch["commit"]["sha"]==base,
         "PROJECT_INTEGRATION_PROTECTION")
    rule=remote.api("branches/main/protection",absent=True)
    need(type(rule) is dict,"PROJECT_INTEGRATION_PROTECTION")
    checks=rule.get("required_status_checks") or {}
    reviews=rule.get("required_pull_request_reviews") or {}
    required=checks.get("checks",[])
    bypass=reviews.get("bypass_pull_request_allowances") or {}
    need(checks.get("strict") is True and type(required) is list
         and len(required)==len(p["ci_jobs"])
         and {x["context"] for x in required}==set(p["ci_jobs"])
         and all(x.get("app_id")==ACTIONS_APP for x in required)
         and set(checks.get("contexts",[]))==set(p["ci_jobs"])
         and rule.get("enforce_admins",{}).get("enabled") is True
         and rule.get("allow_force_pushes",{}).get("enabled") is False
         and rule.get("allow_deletions",{}).get("enabled") is False
         and rule.get("required_linear_history",{}).get("enabled") is False
         and reviews.get("required_approving_review_count")==0
         and reviews.get("require_code_owner_reviews") is False
         and reviews.get("require_last_push_approval") is False
         and all(not bypass.get(k) for k in ("users","teams","apps")),
         "PROJECT_INTEGRATION_PROTECTION")
    return True


def exact_jobs(remote,run,head,attempt):
    data=remote.api(f"actions/runs/{run}/attempts/{attempt}/jobs?per_page=100")
    jobs=data["jobs"];expected=set(remote.policy["ci_jobs"])
    need(data["total_count"]==len(jobs)==len(expected)
         and {j["name"] for j in jobs}==expected
         and all(j["run_id"]==run and j["run_attempt"]==attempt and j["head_sha"]==head
                 and type(j["id"]) is int and j["id"]>0 for j in jobs)
         and len({j["id"] for j in jobs})==len(jobs),"PROJECT_INTEGRATION_CI")
    need(all(j["status"]=="completed" and j["conclusion"] in ("success","failure")
             for j in jobs),"PROJECT_INTEGRATION_CI")
    return all(j["conclusion"]=="success" for j in jobs)


class MergeReadinessPending(ValueError):
    """Only a transient, read-only PR readiness observation, before intent."""
    def __init__(self):
        super().__init__("PROJECT_INTEGRATION_PENDING")


def review_snapshot(remote,number,expected=None):
    """Only exact, current, same-repository, operator-reviewed PR contents.

    No rebase, replacement PR, source execution or model dispatch. CI/rules,
    file modes, deletions and non-project paths remain outside the scope.
    A bounded linear ancestry proof supports multi-commit reviewed packages.
    """
    need(remote.project in NEW_ACTIONS and type(number) is int and 0<number<=9999999,"PROJECT_REVIEW_SCOPE")
    base=remote.verify();protected(remote,base)
    pr=remote.api("pulls/"+str(number));repo=remote.policy["repository"]
    head=pr["head"]["sha"];branch=pr["head"]["ref"]
    need(pr["number"]==number and pr["state"]=="open" and pr.get("merged") is False
         and type(pr["draft"]) is bool and pr["head"]["repo"]["full_name"]==repo
         and pr["base"]["repo"]["full_name"]==repo and pr["base"]["sha"]==base and pr["base"]["ref"]=="main"
         and type(head) is str and profile.PROJECT_SHA.fullmatch(head) and head!=base
         and type(branch) is str and 0<len(branch)<=180 and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*",branch)
         and all(part not in ("", ".", "..") and not part.startswith(".") for part in branch.split("/"))
         and branch!="main" and remote.api("git/ref/heads/"+branch)["object"]["sha"]==head,
         "PROJECT_REVIEW_CHANGED")
    if expected is not None:
        need((remote.project,number,base,head)==(expected["project"],expected["pr"],expected["base"],expected["head"]),"PROJECT_REVIEW_CHANGED")
    cursor=head;seen=set()
    while cursor!=base:
        need(cursor not in seen and len(seen)<32,"PROJECT_REVIEW_BASE")
        seen.add(cursor);c=remote.api("git/commits/"+cursor)
        need(c["sha"]==cursor and len(c["parents"])==1,"PROJECT_REVIEW_BASE")
        cursor=c["parents"][0]["sha"]
        need(type(cursor) is str and profile.PROJECT_SHA.fullmatch(cursor),"PROJECT_REVIEW_BASE")
    root,before=remote.tree(base);candidate,after=remote.tree(head)
    pin={"project":remote.project,"pr":number,"base":base,"head":head,"tree":candidate}
    need(expected is None or pin==expected,"PROJECT_REVIEW_CHANGED")
    old={x["path"]:x for x in before};new={x["path"]:x for x in after}
    changed=sorted(k for k in new if new[k]!=old.get(k))
    need(set(old)<=set(new) and 0<len(changed)<=80 and all(new[k]["mode"]==old.get(k,{"mode":"100644"})["mode"]=="100644" for k in changed),"PROJECT_REVIEW_SCOPE")
    # The only exceptional CI-support edit is the existing independently
    # pinned test-count guard, increasing exactly with added runtime tests.
    from antigravity_project import COUNT_DRIVER, runtime_test_increment, count_driver_update, test_methods
    need(all(profile.project_path(remote.project,k) or (remote.project=="jodata" and k==COUNT_DRIVER) for k in changed),"PROJECT_REVIEW_SCOPE")
    need(not any(k.startswith("runtime/systemd/") or k.startswith("runtime/ops/") for k in changed),"PROJECT_REVIEW_SCOPE")
    existing_tests=[k for k in changed if k in old and k.endswith(".py") and (k.startswith("tests/") or "/tests/" in k)]
    try:
        if existing_tests:
            previous=remote.source(before,existing_tests);proposed=remote.source(after,existing_tests)
            for path in existing_tests:
                prior=test_methods(previous[path]);current=test_methods(proposed[path])
                need(all(current.get(k)==v for k,v in prior.items()),"PROJECT_EXISTING_TEST_CHANGED")
        if COUNT_DRIVER in changed:
            paths=[k for k in changed if k.startswith("runtime/tests/")]
            baseline=remote.source(before,paths);updated=remote.source(after,paths)
            original=remote.count_driver(before)
            need(remote.count_driver(after)==count_driver_update(original,original,runtime_test_increment(baseline,updated)),"PROJECT_TEST_COUNT_UNCERTAIN")
    except SyntaxError:
        raise ValueError("PROJECT_REVIEW_TEST_SYNTAX") from None
    # Re-observe the identity after the tree/ancestry reads. Only the exact
    # signed pin may advance; a later protection check precedes the merge.
    remote.verify(base);latest=remote.api("pulls/"+str(number))
    need(latest["state"]=="open" and latest.get("merged") is False and latest["head"]["sha"]==head
         and latest["head"]["ref"]==branch and latest["base"]["sha"]==base
         and latest["head"]["repo"]["full_name"]==repo and latest["base"]["repo"]["full_name"]==repo
         and latest["base"]["ref"]=="main" and latest["draft"] is pr["draft"],"PROJECT_REVIEW_CHANGED")
    return {"pin":pin,"base_tree":root,"paths":changed,"branch":branch,"draft":pr["draft"]}


def verify_review_delivery(remote,state):
    g=state["grant"];d=state["delivery"];pin=reviewed_pin(g["goal"])
    need(valid_action(g) and pin is not None and remote.project==pin["project"]
         and state["base"]==pin["base"] and d["head"]==pin["head"] and d["tree"]==pin["tree"] and d["pr"]==pin["pr"],"PROJECT_REVIEW_CHANGED")
    # Immutable tree and full scope were inspected at adoption and again at
    # merge preflight. Polls only need to re-observe exact custody and base.
    remote.verify(pin["base"])
    pr=remote.api("pulls/"+str(pin["pr"]));repo=remote.policy["repository"]
    need(pr["number"]==pin["pr"] and pr["state"]=="open" and pr.get("merged") is False
         and type(pr["draft"]) is bool and pr["head"]["sha"]==pin["head"]
         and pr["head"]["ref"]==d["branch"] and pr["base"]["sha"]==pin["base"] and pr["base"]["ref"]=="main"
         and pr["head"]["repo"]["full_name"]==repo and pr["base"]["repo"]["full_name"]==repo
         and remote.api("git/ref/heads/"+d["branch"])["object"]["sha"]==pin["head"],"PROJECT_REVIEW_CHANGED")
    c=remote.api("git/commits/"+pin["head"])
    need(c["sha"]==pin["head"] and c["tree"]["sha"]==pin["tree"],"PROJECT_REVIEW_CHANGED")
    if state["phase"] in ("await_ci","merge_ready"):
        need(pr["draft"] is False,"PROJECT_REVIEW_CHANGED")
    return {"draft":pr["draft"]}


def merge_preflight(remote,state):
    g=state["grant"]
    need(valid_action(g) and enabled(g) and remote.project==g["project"]
         and state["phase"]=="merge_ready","PROJECT_INTEGRATION_SCOPE")
    d=state["delivery"];base=state["base"];proof=state["proof"]
    protected(remote,base)
    remote.verify_delivery(state)
    root,before=remote.tree(base);candidate,after=remote.tree(d["head"])
    old={x["path"]:x for x in before};new={x["path"]:x for x in after}
    additions=set(new)-set(old)
    if g["action"]==REVIEW_ACTION:
        need(root==state["tree"] and candidate==d["tree"],"PROJECT_REVIEW_CHANGED")
        snapshot=review_snapshot(remote,d["pr"],reviewed_pin(g["goal"]))
        need(snapshot["base_tree"]==state["tree"] and snapshot["paths"]==state["changed_paths"]
             and snapshot["branch"]==d["branch"] and snapshot["draft"] is False,"PROJECT_REVIEW_CHANGED")
    elif g["action"] in SOURCE_ACTIONS:
        changed={k for k in new if new[k]!=old.get(k)}
        need(root==state["tree"] and candidate==d["tree"] and set(old)<=set(new)
             and len(additions)==1 and all(test_path(p) and new[p]["mode"]=="100644" for p in additions)
             and changed==set(state["changed_paths"]) and all(new[k]["mode"]==old[k]["mode"]=="100644" for k in changed-additions),
             "PROJECT_CODE_SCOPE")
        candidate=remote.source(after,sorted(changed))
        # GitHub.source automatically adds the project's read-only AGENTS.md.
        # Only actual changed paths are candidate edits; the full reference
        # context still contains AGENTS.md and is checked separately above.
        code_candidate_scope(state,{path:candidate[path] for path in changed},remote.source(before,state["paths"]))
    else:
        need(root==state["tree"] and candidate==d["tree"] and len(additions)==1
             and all(new.get(k)==v for k,v in old.items())
             and additions==set(state["changed_paths"])
             and all(test_path(p) and new[p]["mode"]=="100644" for p in additions),
             "PROJECT_INTEGRATION_SCOPE")
        source=remote.source(after,sorted(additions))
        test_source(source[next(iter(additions))],g["action"])
        planned_test_scope(g,{p:source[p] for p in additions})
    need(proof["passed"] is True and remote.ci(state)==proof
         and exact_jobs(remote,proof["run"],d["head"],proof["attempt"]),
         "PROJECT_INTEGRATION_CI")
    pr=remote.api("pulls/"+str(d["pr"]))
    # Identity, scope, exact CI and branch protection are mandatory even
    # when GitHub is still calculating mergeability or updating checks.
    repo=remote.policy["repository"]
    need(pr["number"]==d["pr"] and pr["state"]=="open"
         and pr.get("merged") is False and pr["draft"] is False
         and pr["head"]["sha"]==d["head"] and pr["head"]["ref"]==d["branch"]
         and pr["base"]["sha"]==base and pr["base"]["ref"]=="main"
         and pr["head"]["repo"]["full_name"]==repo and pr["base"]["repo"]["full_name"]==repo
         and remote.api("git/ref/heads/"+d["branch"])["object"]["sha"]==d["head"],
         "PROJECT_INTEGRATION_CONFLICT")
    protected(remote,base)
    remote.verify_delivery(state)
    mergeable=pr.get("mergeable");status=pr.get("mergeable_state")
    if ((mergeable is None and status in ("unknown","blocked","unstable","clean"))
            or (mergeable is True and status in ("unknown","blocked","unstable"))):
        # A blocked state may be permanent. Only observe again within the
        # existing owner deadline; never treat it as merge permission.
        raise MergeReadinessPending()
    need(mergeable is True and status=="clean","PROJECT_INTEGRATION_CONFLICT")
    return {"base":base,"head":d["head"],"tree":d["tree"],"pr":d["pr"]}


def observe_merge(remote,state):
    """Never performs the merge. Verify two exact parents and exact tree."""
    d=state["delivery"];intent=state["merge_intent"]
    need({k:intent[k] for k in ("base","head","tree","pr")}==
         {"base":state["base"],"head":d["head"],"tree":d["tree"],"pr":d["pr"]},
         "PROJECT_MERGE_UNCERTAIN")
    pr=remote.api("pulls/"+str(d["pr"]))
    repo=remote.policy["repository"]
    need(pr["number"]==d["pr"] and pr["head"]["sha"]==d["head"]
         and pr["head"]["ref"]==d["branch"] and pr["base"]["ref"]=="main"
         and pr["head"]["repo"]["full_name"]==repo and pr["base"]["repo"]["full_name"]==repo,
         "PROJECT_MERGE_UNCERTAIN")
    if pr.get("merged") is False:
        need(pr["state"]=="open" and remote.verify()==state["base"],"PROJECT_MERGE_UNCERTAIN")
        return None
    sha=pr.get("merge_commit_sha")
    need(pr.get("merged") is True and pr["state"]=="closed" and
         type(sha) is str and profile.PROJECT_SHA.fullmatch(sha),"PROJECT_MERGE_UNCERTAIN")
    need(state.get("merge_reply",sha)==sha,"PROJECT_MERGE_UNCERTAIN")
    commit=remote.api("git/commits/"+sha)
    need(commit["sha"]==sha and commit["tree"]["sha"]==d["tree"]
         and [p["sha"] for p in commit["parents"]]==[state["base"],d["head"]],
         "PROJECT_MERGE_UNCERTAIN")
    remote.verify(sha)
    return sha


def main_ci(remote,state):
    sha=state["merged_sha"];p=remote.policy
    need(observe_merge(remote,state)==sha,"PROJECT_MERGE_UNCERTAIN")
    endpoint=f"actions/workflows/{p['workflow_id']}/runs?event=push&head_sha={sha}&branch=main&per_page=100"
    def latest():
        response=remote.api(endpoint);rows=response["workflow_runs"]
        need(response["total_count"]==len(rows)<=100,"PROJECT_MAIN_CI_UNCERTAIN")
        for r in rows:
            need(r["event"]=="push" and r["head_sha"]==sha and r["head_branch"]=="main"
                 and r["workflow_id"]==p["workflow_id"] and r["repository"]["id"]==p["repository_id"]
                 and r["head_repository"]["id"]==p["repository_id"]
                 and type(r["id"]) is int and r["id"]>0
                 and type(r["run_attempt"]) is int and r["run_attempt"]>0,
                 "PROJECT_MAIN_CI_UNCERTAIN")
        need(len({r["id"] for r in rows})==len(rows),"PROJECT_MAIN_CI_UNCERTAIN")
        return max(rows,key=lambda r:r["id"]) if rows else None
    run=latest()
    if run is None or run["status"]!="completed":return None
    need(run["conclusion"] in ("success","failure"),"PROJECT_MAIN_CI_UNCERTAIN")
    passed=exact_jobs(remote,run["id"],sha,run["run_attempt"])
    need(passed==(run["conclusion"]=="success"),"PROJECT_MAIN_CI_UNCERTAIN")
    need(latest()==run and observe_merge(remote,state)==sha,"PROJECT_MAIN_CI_UNCERTAIN")
    return {"run":run["id"],"attempt":run["run_attempt"],
            "passed":run["conclusion"]=="success" and passed}


def pr_setup_failure(remote,state,proof):
    """Only an exact JoDiag PR run with sole Windows setup failure.

    Confirm the existing proof again and require all expected jobs, no test
    execution, and a single failed Set up job step. Never use raw logs.
    """
    if (remote.project!="jodiag" or state["grant"]["action"] not in SOURCE_ACTIONS
            or proof.get("passed") is not False):return False
    failed=proof.get("failed_jobs")
    if type(failed) is not list or len(failed)!=1 or failed[0].get("name")!="windows":return False
    head=state["delivery"]["head"];run=proof["run"];attempt=proof["attempt"]
    need(remote.ci(state)==proof and exact_jobs(remote,run,head,attempt) is False,"PROJECT_INTEGRATION_CI")
    data=remote.api(f"actions/runs/{run}/attempts/{attempt}/jobs?per_page=100")
    jobs=data["jobs"];expected=set(remote.policy["ci_jobs"])
    need(data["total_count"]==len(jobs)==len(expected) and {j["name"] for j in jobs}==expected
         and len({j["id"] for j in jobs})==len(jobs)
         and all(j["run_id"]==run and j["run_attempt"]==attempt and j["head_sha"]==head
                 and type(j["id"]) is int and j["id"]>0 and j["status"]=="completed"
                 and j["conclusion"] in ("success","failure") for j in jobs),"PROJECT_INTEGRATION_CI")
    bad=[j for j in jobs if j["conclusion"]=="failure"]
    need([{"id":j["id"],"name":j["name"]} for j in bad]==failed,"PROJECT_INTEGRATION_CI")
    steps=bad[0].get("steps")
    if type(steps) is not list or len(steps)!=1 or type(steps[0]) is not dict:return False
    step=steps[0]
    return (step.get("name")=="Set up job" and step.get("number")==1
            and step.get("status")=="completed" and step.get("conclusion")=="failure")


def main_setup_failure(remote,state,proof,*,historical=False):
    """Narrow evidence: JoDiag's hosted Windows job never reached checkout.
    No test failure, arbitrary log text, or missing job can authorize a rerun.
    """
    if remote.project!="jodiag" or proof.get("passed") is not False:return False
    sha=state["merged_sha"];run=proof["run"];attempt=proof["attempt"]
    if not historical:
        need(main_ci(remote,state)==proof,"PROJECT_MAIN_CI_UNCERTAIN")
    need(exact_jobs(remote,run,sha,attempt) is False,"PROJECT_MAIN_CI_UNCERTAIN")
    data=remote.api(f"actions/runs/{run}/attempts/{attempt}/jobs?per_page=100")
    jobs=data["jobs"];expected=set(remote.policy["ci_jobs"])
    need(data["total_count"]==len(jobs)==len(expected)
         and {j["name"] for j in jobs}==expected
         and len({j["id"] for j in jobs})==len(jobs)
         and all(j["run_id"]==run and j["run_attempt"]==attempt and j["head_sha"]==sha
                 and type(j["id"]) is int and j["id"]>0 and j["status"]=="completed"
                 and j["conclusion"] in ("success","failure") for j in jobs),
         "PROJECT_MAIN_CI_UNCERTAIN")
    failed=[j for j in jobs if j["conclusion"]=="failure"]
    if len(failed)!=1 or failed[0]["name"]!="windows":return False
    steps=failed[0].get("steps")
    if type(steps) is not list or len(steps)!=1 or type(steps[0]) is not dict:return False
    step=steps[0]
    return (step.get("name")=="Set up job" and step.get("number")==1
            and step.get("status")=="completed" and step.get("conclusion")=="failure")


def closed_rollback_draft(remote,state):
    """Historical recovery needs an observed closed, unmerged exact inverse."""
    d=state["rollback_delivery"];sha=state["merged_sha"]
    need(d["step"]=="draft" and d["base"]==sha and d["tree"]==state["tree"]
         and d["branch"]=="jotasks/revert-"+state["grant"]["nonce"],
         "PROJECT_ROLLBACK_UNCERTAIN")
    repo=remote.policy["repository"];pr=remote.api("pulls/"+str(d["pr"]))
    need(pr["number"]==d["pr"] and pr["state"]=="closed" and pr.get("merged") is False
         and pr["head"]["sha"]==d["head"] and pr["head"]["ref"]==d["branch"]
         and pr["base"]["sha"]==sha and pr["base"]["ref"]=="main"
         and pr["head"]["repo"]["full_name"]==repo and pr["base"]["repo"]["full_name"]==repo,
         "PROJECT_ROLLBACK_UNCERTAIN")
    commit=remote.api("git/commits/"+d["head"])
    need(commit["sha"]==d["head"] and commit["tree"]["sha"]==state["tree"]
         and [p["sha"] for p in commit["parents"]]==[sha],"PROJECT_ROLLBACK_UNCERTAIN")


def rollback_draft(remote,state,checkpoint):
    """Confirmed main failure only; prepare a normal revert PR, never merge it.
    Exact inverse tree, no rewriting history or touching subsequent commits."""
    proof=state["main_proof"];sha=state["merged_sha"]
    need(proof["passed"] is False and main_ci(remote,state)==proof,
         "PROJECT_ROLLBACK_UNCERTAIN")
    root,_=remote.tree(state["base"])
    need(root==state["tree"],"PROJECT_ROLLBACK_UNCERTAIN")
    protected(remote,sha)
    branch="jotasks/revert-"+state["grant"]["nonce"]
    need(remote.api("git/ref/heads/"+branch,absent=True) is None,"PROJECT_ROLLBACK_UNCERTAIN")
    d={"branch":branch,"base":sha,"tree":root,"step":"commit_intent"}
    checkpoint(d)
    c=remote.api("git/commits",{"message":"JoTasks: Rückbau geprüfter Änderung" if state["grant"]["action"] in SOURCE_ACTIONS or state["grant"]["action"]==REVIEW_ACTION else "JoTasks: Rückbau geprüfter Testergänzung","tree":root,"parents":[sha]})
    head=c["sha"]
    need(profile.PROJECT_SHA.fullmatch(head) and c["tree"]["sha"]==root
         and [p["sha"] for p in c["parents"]]==[sha],"PROJECT_ROLLBACK_UNCERTAIN")
    protected(remote,sha)
    d|={"head":head,"step":"branch_intent"};checkpoint(d)
    ref=remote.api("git/refs",{"ref":"refs/heads/"+branch,"sha":head})
    need(ref["object"]["sha"]==head,"PROJECT_ROLLBACK_UNCERTAIN")
    d|={"step":"pr_intent"};checkpoint(d)
    protected(remote,sha)
    pr=remote.api("pulls",{"title":"JoTasks: Rückbau nach fehlgeschlagener Hauptbranch-Prüfung",
        "body":"Exakter Rückbau des letzten JoTasks-Merges. Nur Entwurf; separat prüfen.",
        "head":branch,"base":"main","draft":True})
    need(type(pr["number"]) is int and pr["number"]>0,"PROJECT_ROLLBACK_UNCERTAIN")
    d|={"pr":pr["number"],"step":"pr_observe"};checkpoint(d)
    pr=remote.api("pulls/"+str(d["pr"]))
    repo=remote.policy["repository"]
    need(pr["state"]=="open" and pr["draft"] is True and pr["head"]["sha"]==head
         and pr["head"]["ref"]==branch and pr["base"]["sha"]==sha and pr["base"]["ref"]=="main"
         and pr["head"]["repo"]["full_name"]==repo and pr["base"]["repo"]["full_name"]==repo,
         "PROJECT_ROLLBACK_UNCERTAIN")
    d|={"step":"draft"};checkpoint(d)
    return d
