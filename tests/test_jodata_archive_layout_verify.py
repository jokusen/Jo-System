import copy
import unittest

from JoData import archive_layout as layout
from JoData import archive_layout_verify as verify
from JoData import manifest_segments as codec


def fixture(n=1025):
    parent = dict(schema="jodata-project-cas-v1", project="Example",
                  generation="a"*32, files=[
                      dict(path=f"files/{i}", size=i, sha256=codec.digest(str(i).encode()))
                      for i in range(n)],
                  omissions=[dict(path="not_present", reason="fixture")])
    recipe_raw = codec.encode([])
    root, blocks, parts, index = layout.plan_manifest(codec.encode(parent), recipe_raw)
    return index, codec.digest(index), root, blocks, recipe_raw, parts


class VerifyLayoutTests(unittest.TestCase):
    def test_roundtrip(self):
        i, pin, root, blocks, recipes, parts = fixture()
        result = verify.verify_layout(i, pin, root, iter(blocks), recipes, iter(parts))
        self.assertEqual(result["files"], 1025)
        self.assertEqual(result["parts"], 2)
        self.assertEqual(result["omissions"], 1)
        self.assertTrue(result["metadata_verified"])
        self.assertFalse(result["file_restore_verified"])
        self.assertFalse(result["external_verified"])
        self.assertFalse(result["authorizes_deletion"])

    def test_wrong_trusted_pin(self):
        i, pin, root, blocks, recipes, parts = fixture()
        with self.assertRaisesRegex(ValueError, "index pin"):
            verify.verify_layout(i, "0"*64, root, blocks, recipes, parts)

    def test_wrong_root(self):
        i, pin, root, blocks, recipes, parts = fixture()
        with self.assertRaisesRegex(ValueError, "root pin"):
            verify.verify_layout(i, pin, root+b" ", blocks, recipes, parts)

    def test_bad_segments(self):
        i, pin, root, blocks, recipes, parts = fixture()
        for bad in (blocks[:-1], list(reversed(blocks)),
                    blocks+[b"extra"], [blocks[0]+b" ", *blocks[1:]]):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                verify.verify_layout(i, pin, root, bad, recipes, parts)

    def test_bad_parts(self):
        i, pin, root, blocks, recipes, parts = fixture()
        for bad in (parts[:-1], list(reversed(parts)),
                    parts+[b"extra"], [parts[0]+b" ", *parts[1:]],
                    [parts[0],parts[0]]):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                verify.verify_layout(i, pin, root, blocks, recipes, bad)

    def test_rewritten_part_and_index(self):
        i, pin, root, blocks, recipes, parts = fixture()
        part = codec.decode(parts[0], codec.MAX_JSON)
        part["files"][0]["size"] += 1
        parts[0] = codec.encode(part)
        index = codec.decode(i, codec.MAX_JSON)
        index["part_sha256"][0] = codec.digest(parts[0])
        changed = codec.encode(index)
        with self.assertRaisesRegex(ValueError, "index pin"):
            verify.verify_layout(changed, pin, root, blocks, recipes, parts)
        with self.assertRaisesRegex(ValueError, "layout binding"):
            verify.verify_layout(changed, codec.digest(changed), root, blocks, recipes, parts)

    def test_recipe_change(self):
        i, pin, root, blocks, recipes, parts = fixture()
        with self.assertRaisesRegex(ValueError, "recipe pin"):
            verify.verify_layout(i, pin, root, blocks, b"[{}]", parts)

    def test_recipe_whitespace(self):
        i, pin, root, blocks, recipes, parts = fixture()
        self.assertTrue(verify.verify_layout(i, pin, root, blocks, b" [ ] ", parts)["metadata_verified"])

    def test_iterator_extra_bounded(self):
        i, pin, root, blocks, recipes, parts = fixture()
        def extra():
            yield from parts
            yield b"extra"
            raise AssertionError("consumed beyond sentinel")
        with self.assertRaisesRegex(ValueError, "extra part"):
            verify.verify_layout(i, pin, root, blocks, recipes, extra())

    def test_deadline(self):
        with self.assertRaises(TimeoutError):
            verify.verify_layout(*fixture(), seconds=0)

    def test_index_schema(self):
        i, pin, root, blocks, recipes, parts = fixture()
        doc = codec.decode(i, codec.MAX_JSON)
        for bad in (True, [], ["not a digest"], ["a"*64,"a"*64]):
            changed = copy.deepcopy(doc)
            changed["part_sha256"] = bad
            raw = codec.encode(changed)
            with self.subTest(value=bad), self.assertRaisesRegex(ValueError, "index list"):
                verify.verify_layout(raw, codec.digest(raw), root, blocks, recipes, parts)

    def test_split_file_recipe(self):
        original = dict(path="file.bin", size=layout.SOURCE_CAP+1, sha256="a"*64)
        parent = dict(schema="jodata-project-cas-v1",project="Example",
                      generation="b"*32,files=[original],omissions=[])
        recipe = {**original,"chunks":[
            dict(path=f'.jodata-chunks/{original["sha256"]}/000000',size=layout.SOURCE_CAP,sha256="c"*64),
            dict(path=f'.jodata-chunks/{original["sha256"]}/000001',size=1,sha256="d"*64)]}
        recipes = codec.encode([recipe])
        root, blocks, parts, index = layout.plan_manifest(codec.encode(parent), recipes)
        out = verify.verify_layout(index, codec.digest(index), root, blocks, recipes, parts)
        self.assertEqual(out["files"],1)
        self.assertEqual(out["parts"],2)
