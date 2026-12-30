# SPDX-License-Identifier: EUPL-1.2
import unittest
from JoData.music_catalog.match_keys import classify
class MatchTest(unittest.TestCase):
    def test_exact(self): self.assertEqual(classify(('Example Artist','Example Track','Album'),('EXAMPLE ARTIST','EXAMPLE TRACK','Album')),'METADATA_MATCH')
    def test_version(self): self.assertEqual(classify(('A','B','Live'),('A','B','Studio')),'VERSION_REVIEW')
    def test_missing(self): self.assertEqual(classify(('A','B',''),('A','B','C')),'POSSIBLE_MATCH')
    def test_wrong(self): self.assertEqual(classify(('A','B','C'),('X','B','C')),'NO_MATCH')
    def test_empty(self): self.assertEqual(classify(('','B','C'),('','B','C')),'NO_MATCH')
    def test_remix(self): self.assertEqual(classify(('A','B Remix','C'),('A','B','C')),'NO_MATCH')
