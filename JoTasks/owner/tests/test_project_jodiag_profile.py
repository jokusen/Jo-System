import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project_jodiag_profile as j
import project_regression as legacy
import project_prelaunch_contract as prelaunch

class JoDiagProfileTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        (self.root/"sample.py").write_text("sample")
        h=hashlib.sha256(b"sample").hexdigest()
        self.addCleanup(patch.stopall)
        patch.multiple(j, FILE_COUNT=1, SOURCE_DIGEST=j.digest({"sample.py":h})).start()
        self.snapshot=j.Snapshot.inspect(self.root)
        self.policy=self.snapshot.policy()
        self.request="a"*32
        self.plan={"schema":j.SCHEMA,"profile":j.PROFILE,"request":self.request,
                   "revision":j.SOURCE_FINGERPRINT,"state":"b"*64,"seeds":[128,129]}
        rows=[]
        for seed in self.plan["seeds"]:
            c=j.expected_case(seed)
            rows.append({"scenario":f"explore_seed_{seed:08d}","kind":"simulation","hardware_access":False,
                         "passed":True,"configuration":c,"configuration_sha256":j.digest(c),
                         "checks":dict.fromkeys(j.CHECKS,True)})
        self.reply={"schema":j.SCHEMA,"plan_sha256":j.digest(self.plan),"request":self.request,
                    "revision":j.SOURCE_FINGERPRINT,"rows":rows,"kind":"simulation","hardware_access":False}

    def review(self,reply=None):
        return j.review_reply(self.snapshot,j.encode(self.plan),j.encode(self.reply if reply is None else reply),self.request,self.policy)

    def test_fixed_profile_and_no_grant(self):
        argv=j.fixture_argv(self.snapshot,j.encode(self.plan),self.request)
        self.assertEqual(argv,("/usr/bin/python3","-I","-B","-c",j.EXECUTOR))
        r=self.review()
        self.assertEqual((r["executed"],r["passed"]),(2,2))
        self.assertFalse(r["authorizes_execution"])
        self.assertFalse(r["import_performed"])
        self.assertNotEqual(j.PROFILE,legacy.PROFILE)
        self.assertNotEqual(j.SOURCE_DIGEST,legacy.SOURCE_DIGEST)
        self.assertEqual(prelaunch.SOURCE_DIGEST,legacy.SOURCE_DIGEST)

    def test_source_drift(self):
        (self.root/"sample.py").write_text("changed")
        with self.assertRaises(ValueError):self.review()
        with self.assertRaises(ValueError):j.fixture_argv(self.snapshot,j.encode(self.plan),self.request)

    def test_plan_rejects_arbitrary_fields_and_duplicates(self):
        for changed in ({"command":"anything"},{"seeds":[128,128]},{"seeds":[True]},
                        {"seeds":list(range(128,193))},{"revision":"f"*64},{"request":"c"*32}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):
                j.plan(j.encode({**self.plan,**changed}),self.request)
        with self.assertRaises(ValueError):j.decode(b'{"x":1,"x":2}',100)
        with self.assertRaises(ValueError):j.decode(b' '*4097,4096)

    def test_reply_binding(self):
        for changed in ({"request":"c"*32},{"hardware_access":True},{"revision":"f"*64},
                        {"rows":self.reply["rows"][::-1]},{"rows":self.reply["rows"][:1]},
                        {"plan_sha256":"a"*64}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):self.review({**self.reply,**changed})

    def test_false_success_and_exception(self):
        r=copy.deepcopy(self.reply);r["rows"][0]["checks"]["protocol_rejection"]=False
        with self.assertRaises(ValueError):self.review(r)
        r["rows"][0]["passed"]=False
        self.assertEqual(self.review(r)["passed"],1)
        r["rows"][0]["error"]="synthetic exception"
        with self.assertRaises(ValueError):self.review(r)
        r["rows"][0]["checks"]={}
        self.assertEqual(self.review(r)["passed"],1)

    def test_policy_binds_limits(self):
        with patch.object(j,"LIMITS",(100,1,1,1)):
            with self.assertRaises(ValueError):self.review()

    def test_self_consistent_wrong_configuration_is_denied(self):
        r=copy.deepcopy(self.reply);row=r["rows"][0]
        row["configuration"]["values"][0]=999
        row["configuration_sha256"]=j.digest(row["configuration"])
        with self.assertRaises(ValueError):self.review(r)
