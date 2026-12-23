"""Jedes Ziel merkt sich, was es selbst zuletzt geschrieben hat (companion/applied.py).

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_standalone import Tmp                              # noqa: E402


class AppliedTest(Tmp):
    def test_each_target_knows_what_it_wrote(self):
        """Geaendert, mit einem anderen Ziel fertig, zurueck: das erste Ziel hat den neuen Crop noch nicht."""
        p = self.file("a.nef")
        s = self.session("rawtherapee", [(p, 0.9, [100, 100])], converter="rawpy")
        s.finish()
        s.reopen()
        s.patch_images([1], {"crop": [0.3, 0.3, 0.7, 0.7]})
        s.set_target("json")
        s.finish()
        s.reopen()
        s.set_target("rawtherapee")
        s.finish()
        with open(p + ".pp3", encoding="utf-8") as f:
            self.assertIn("X=30", f.read())
        s.reopen()
        self.assertFalse(s.build_plan()[0][0]["changed"])

    def test_deselected_picture_is_taken_back_from_each_target(self):
        p = self.file("a.nef")
        s = self.session("rawtherapee", [(p, 0.9, [100, 100])], converter="rawpy")
        s.finish()
        s.reopen()
        s.patch_images([1], {"group": "red"})
        for target in ("json", "rawtherapee"):
            s.set_target(target)
            s.finish()
            s.reopen()
        with open(p + ".pp3", encoding="utf-8") as f:
            self.assertIn("Enabled=false", f.read())


if __name__ == "__main__":
    unittest.main()
