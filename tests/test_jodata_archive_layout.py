import copy
import time
import unittest

from JoData import archive_layout as m
from JoData import manifest_segments as p


def row(i, size=1, digest=None):
    return dict(path=f"files/{i}", size=size,
                sha256=digest or p.digest(str(i).encode()))


def parent(rows):
    return dict(schema="jodata-project-cas-v1", project="Example",
                generation="a"*32, files=rows, omissions=[], restore_verified=True)


def plan(doc, recipes=None):
    return m.plan_manifest(p.encode(doc), p.encode(recipes or []))


class ArchiveLayoutTest(unittest.TestCase):
    def test_count_bound(self):
        rows = [row(i) for i in range(2050)]
        root, segments, parts, index = plan(parent(rows))
        decoded = [p.decode(x, p.MAX_JSON) for x in parts]
        self.assertEqual([len(x["files"]) for x in decoded], [1024, 1024, 2])
        self.assertEqual([r for part in decoded for r in part["files"]], rows)
        self.assertEqual(p.restore_manifest(root, segments, p.digest(root)), parent(rows))
        self.assertEqual(p.decode(index, p.MAX_JSON)["part_sha256"], [p.digest(x) for x in parts])

    def test_byte_bound(self):
        parts = plan(parent([row(i, m.SOURCE_CAP//2) for i in range(3)]))[2]
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(sum(r["size"] for r in p.decode(x,p.MAX_JSON)["files"]) <= m.SOURCE_CAP for x in parts))

    def test_directory_bound(self):
        rows = [dict(path=f"{i}/a/b/f", size=1, sha256=p.digest(str(i).encode())) for i in range(1000)]
        groups = m.partition(rows, time.monotonic()+3)
        self.assertEqual(len(groups), 2)
        self.assertEqual([r for g in groups for r in g], rows)

    def test_determinism(self):
        doc = parent([row(i) for i in range(1025)])
        self.assertEqual(plan(doc), plan(copy.deepcopy(doc)))

    def test_missing_recipe(self):
        with self.assertRaisesRegex(ValueError, "recipe binding"):
            plan(parent([row(0,m.SOURCE_CAP+1)]))

    def test_split_file(self):
        original = row(0,m.SOURCE_CAP+1)
        recipe = {**original,"chunks":[
            dict(path=f'.jodata-chunks/{original["sha256"]}/000000',size=m.SOURCE_CAP,sha256="b"*64),
            dict(path=f'.jodata-chunks/{original["sha256"]}/000001',size=1,sha256="c"*64)]}
        a = plan(parent([original]),[recipe])
        self.assertEqual(len(a[2]),2)
        changed = copy.deepcopy(recipe)
        changed["chunks"][1]["sha256"]="d"*64
        b = plan(parent([original]),[changed])
        self.assertNotEqual(p.decode(a[2][0],p.MAX_JSON)["generation"],p.decode(b[2][0],p.MAX_JSON)["generation"])
        changed["chunks"][1]["path"]="other"
        with self.assertRaisesRegex(ValueError,"chunk layout"):
            plan(parent([original]),[changed])

    def test_duplicate_paths(self):
        with self.assertRaises(ValueError):
            plan(parent([row(0),row(0)]))

    def test_digest_size_conflict(self):
        with self.assertRaisesRegex(ValueError,"conflicting digest size"):
            plan(parent([row(0,1,"a"*64),row(1,2,"a"*64)]))

    def test_input_unchanged(self):
        doc = parent([row(0)])
        before = copy.deepcopy(doc)
        plan(doc)
        self.assertEqual(doc,before)

    def test_deadline(self):
        with self.assertRaises(TimeoutError):
            m.plan_manifest(p.encode(parent([row(0)])),b"[]",seconds=0)

    def test_part_budget(self):
        from unittest.mock import patch
        with patch.object(m,"MAX_PART_METADATA",1):
            with self.assertRaisesRegex(ValueError,"part metadata budget"):
                plan(parent([row(0)]))

    def test_wrong_project(self):
        doc = parent([row(0)]);doc["project"]="../outside"
        with self.assertRaisesRegex(ValueError,"project identity"):
            plan(doc)
