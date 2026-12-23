"""Schichten aus ARCHITECTURE.md, die sich an den Importen pruefen lassen."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class LayerTest(unittest.TestCase):
    def loaded(self, code):
        """Module, die ``code`` in einem frischen Python laedt."""
        out = subprocess.run([sys.executable, "-c", f"{code}\nimport sys\nprint(*sys.modules)"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return set(out.split())

    def test_targets_do_not_need_the_session(self):
        self.assertNotIn("companion.session", self.loaded("from companion import targets\ntargets.all_targets()"))

    def test_detection_does_not_need_the_companion(self):
        self.assertFalse({m for m in self.loaded("import kader") if m.startswith("companion")})


if __name__ == "__main__":
    unittest.main()
