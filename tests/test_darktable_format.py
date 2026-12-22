"""Plugin (kader.lua) und Sidecar-Ziel (darktable_xmp.py) muessen darktable dieselben Schritte geben.

Beide Wege bekommen denselben Plan; verglichen werden Modul, Version, Parameter-Bytes, an/aus und
Mischmodus. Lauf: .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_companion as companion_tests                     # noqa: E402
from companion import session as sess                         # noqa: E402
from companion.targets import darktable_xmp as sidecar       # noqa: E402


@unittest.skipUnless(companion_tests.LUA, "lua fehlt")
class SameStepsTest(unittest.TestCase):
    setUp = companion_tests.LuaBridgeTest.setUp
    run_lua = companion_tests.LuaBridgeTest.run_lua

    def assert_same_steps(self):
        self.s.finish()
        plan = sess.read_json(self.s.path("plan.json"))
        styles = {st["id"]: st for st in self.run_lua("apply")["styles"]}
        blend = [str(sidecar.BLENDOP_VERSION), sidecar.BLENDOP_PARAMS]

        for entry in plan["images"]:
            expected = [[op, str(version), params, "1" if enabled else "0", *blend]
                        for op, version, params, enabled in sidecar.history_steps(entry)] \
                if entry["changed"] else []
            got = styles[entry["id"]]["plugins"] if entry["id"] in styles else []
            self.assertEqual(got, expected, f"Bild {entry['id']}")

    def test_crop_rotation_and_taking_both_back(self):
        self.s.patch_images([101], {"straighten": {"deg": -2.5}})
        self.s.patch_images([102], {"crop": [0.123, 0.2, 0.777, 0.81]})
        self.assert_same_steps()

        # zweite Runde: 101 ohne Drehung, 102 gar nicht mehr
        self.s.refresh_from_disk()
        self.s.reopen()
        self.s.patch_images([101], {"straighten": None})
        self.s.patch_images([102], {"decision": "skip"})
        self.assert_same_steps()


if __name__ == "__main__":
    unittest.main()
