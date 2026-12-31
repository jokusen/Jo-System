"""Fixed semantic witnesses, no provider, network or real hardware."""
import ast
from pathlib import Path
import unittest
import antigravity_task_review as review

class TaskReviewTests(unittest.TestCase):
    def fixture(self, method):
        return {"class":"SourceCapsuleTests"}, {
            "path":"tests/test_work_source_capsule.py","methods":["test_added"],
            "content":"class SourceCapsuleTests:\n    def test_added(self):\n        "+method+"\n"}
    def test_known_fixture_calls_allowed(self):
        r,c=self.fixture('self.assertEqual(list(self.root.iterdir()), [])')
        self.assertEqual(review.review_methods(r,c),["SourceCapsuleTests.test_added"])
    def test_reject_unreviewed_calls_and_host_access(self):
        for bad in ('self.git("status")','open("secret")','os.system("test")',
                    'self.__class__','self.verify("/etc/passwd")','self.verify("../outside")',
                    'getattr(self, "verify")("x")'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                review.review_methods(*self.fixture(bad))
    def test_exact_fake_ci_endpoint_assertion_not_a_filesystem_path(self):
        def ci_fixture(method):
            return {"class":"HandoffCiObservationTests"}, {
                "path":"tests/test_handoff_ci_observation.py","methods":["test_added"],
                "content":"class HandoffCiObservationTests:\n    def test_added(self):\n        "+method+"\n"}
        good="self.assertNotIn('/actions/runs/123', self.calls)"
        self.assertEqual(review.review_methods(*ci_fixture(good)),
                         ["HandoffCiObservationTests.test_added"])
        for bad in ("self.assertNotIn('/etc/passwd', self.calls)",
                    "self.assertNotIn('/actions/runs/124', self.calls)",
                    "self.assertNotIn('/actions/runs/../123', self.calls)",
                    "self.assertNotIn('/actions/runs/123', self.root)",
                    "self.assertIn('/actions/runs/123', self.calls)",
                    "self.assertNotIn('/actions/runs/123', self.calls, 'extra')",
                    "self.assertNotIn('/actions/runs/123', self.calls, msg='extra')",
                    "self.assertNotIn('/actions/runs/123', list(self.calls))",
                    "self.verify('/actions/runs/123')",
                    "path = '/actions/runs/123'",
                    "self.assertNotIn(self.calls, '/actions/runs/123')"):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,"NATIVE_REVIEW_PATH"):
                review.review_methods(*ci_fixture(bad))
        with self.assertRaisesRegex(ValueError,"NATIVE_REVIEW_PATH"):
            review.review_methods(*self.fixture(good))

    def test_profiles_match_pinned_source_and_driver(self):
        for p,(target,_) in review.PROFILES.items():
            raw=Path(__file__).resolve().parents[1].joinpath(target).read_text()
            generated=review.mutations(p,raw)
            self.assertEqual(len(generated),3)
            for name,source in generated:
                self.assertNotEqual(source,raw)
                ast.parse(source)
        compile(review.driver_for(["test_x.C.test_y"]),"<driver>","exec")
        with self.assertRaises(ValueError):
            review.mutations("tests/test_work_source_capsule.py","changed source")

if __name__=="__main__":unittest.main()
