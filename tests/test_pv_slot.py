# SPDX-License-Identifier: EUPL-1.2
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from JoEnergy.pv_slot import admission, SlotDenied

@unittest.skipUnless(os.name=="posix","POSIX admission fixture")
class Slots(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.time=4000
    def slot(self, root=None, boot='boot-a'):
        return admission(root or self.root,boot=boot,wall=lambda:self.time,mono=lambda:self.time)
    def test_denies_concurrent_entry(self):
        with self.slot():
            self.time+=1000
            with self.assertRaisesRegex(SlotDenied,'BUSY'):
                with self.slot(): self.fail()
    def test_persistent_cooldown_even_after_failure(self):
        with self.assertRaisesRegex(ValueError,'failure'):
            with self.slot(): raise ValueError('failure')
        self.time+=899
        with self.assertRaisesRegex(SlotDenied,'COOLDOWN'):
            with self.slot(): self.fail()
        self.time+=1
        with self.slot(): pass
    def test_after_reboot_requires_wall_cooldown(self):
        with self.slot(): pass
        self.time+=100
        with self.assertRaisesRegex(SlotDenied,'COOLDOWN'):
            with self.slot(boot='boot-b'): self.fail()
        self.time+=800
        with self.slot(boot='boot-b'): pass
    def test_rollback_of_clock_fails_closed(self):
        with self.slot(): pass
        self.time-=50
        with self.assertRaisesRegex(SlotDenied,'CLOCK'):
            with self.slot(): self.fail()
    def test_nonprivate_state_refused(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(SlotDenied,'STATE'):
            with self.slot(): self.fail()
    def test_symlink_state_refused_and_never_touched(self):
        other=self.root/'safe'
        other.write_text('leave me')
        other.chmod(0o600)
        (self.root/'slot.json').symlink_to(other)
        with self.assertRaisesRegex(SlotDenied,'STATE'):
            with self.slot(): self.fail()
        self.assertEqual(other.read_text(),'leave me')
    def test_corrupt_state_not_silently_removed(self):
        state=self.root/'slot.json'
        state.write_text('{')
        state.chmod(0o600)
        with self.assertRaisesRegex(SlotDenied,'STATE'):
            with self.slot(): self.fail()
        self.assertEqual(state.read_text(),'{')

    def test_duplicate_or_oversized_state_denied_without_rewrite(self):
        state=self.root/"slot.json"
        valid='{"boot":"boot-a","wall":0,"mono":0,"delay":900}'
        for raw in (valid[:-1]+',"delay":900}',valid+" "*600):
            state.write_text(raw);state.chmod(0o600)
            with self.assertRaisesRegex(SlotDenied,"STATE"):
                with self.slot():self.fail()
            self.assertEqual(state.read_text(),raw)

    def test_fractional_clock_cannot_shorten_spacing(self):
        self.time=4000.99
        with self.slot():pass
        self.time=4900.01
        with self.assertRaisesRegex(SlotDenied,"COOLDOWN"):
            with self.slot():self.fail()
        self.time=4901.00
        with self.slot():pass
