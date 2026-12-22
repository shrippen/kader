"""Farbe eines Bildes: Python entscheidet (crop_rating.group_of), Plugin und Browser zeigen sie nur.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_companion as companion_tests                     # noqa: E402
import crop_rating                                           # noqa: E402
import kader                                                 # noqa: E402
from companion import session as sess                         # noqa: E402

ROOT = companion_tests.ROOT

# Erkennung zum Schein: meldet Farben, die zur Konfidenz nicht passen
FAKE_DETECTION = """#!/bin/sh
echo '{"results": [
  {"filename": "%s", "x": 0.1, "width": 0.8, "confidence": 0.9, "band": "yellow"},
  {"filename": "%s", "x": 0.1, "width": 0.8, "confidence": 0.1, "band": "green"}]}'
echo "BATCHDONE green=1 yellow=1 red=0" >&2
"""


def source(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


class RuleTest(unittest.TestCase):
    def test_thresholds_belong_to_the_better_colour(self):
        self.assertEqual([crop_rating.group_of(c, 0.6, 0.4) for c in (0.6, 0.59, 0.4, 0.39)],
                         ["green", "yellow", "yellow", "red"])

    def test_one_default_for_session_and_plugin(self):
        self.assertEqual((sess.DEFAULT_SETTINGS["t_green"], sess.DEFAULT_SETTINGS["t_yellow"]),
                         (crop_rating.T_GREEN, crop_rating.T_YELLOW))
        lua = source("kader.lua")
        for name, value in (("t_green", crop_rating.T_GREEN), ("t_yellow", crop_rating.T_YELLOW)):
            block = re.search(rf'register\(MOD_LT, "{name}".*?\n  ([\d.]+), 0\.0, 1\.0', lua, re.S)
            self.assertEqual(float(block.group(1)), value, name)

    def test_factors_get_their_colour_in_python(self):
        parts = {"edge_left": 0.7, "edge_top": 0.4, "edge_right": 0.39, "note": "x"}
        self.assertEqual(crop_rating.factor_groups(parts),
                         {"edge_left": "green", "edge_top": "yellow", "edge_right": "red"})
        self.assertIsNone(re.search(r">= 0\.\d", source("companion", "static", "editor.js")))


class BatchTest(unittest.TestCase):
    def test_result_carries_the_colour_of_the_queue(self):
        crop = {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8}
        results = [{"filename": f"{c}.jpg", "confidence": c, **crop} for c in (0.8, 0.5, 0.2)]
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(kader, "__file__", os.path.join(d, "kader.py")), \
                unittest.mock.patch.object(kader, "compute_batch",
                                           return_value={"results": results, "film_aspects": {}}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            kader._run_batch_pipeline([], 0.4, 0.7, False, "35mm")
            with open(os.path.join(d, "crop_queue.json"), encoding="utf-8") as f:
                queue = {name: entry["band"] for name, entry in json.load(f).items()}

        self.assertEqual([r["band"] for r in json.loads(out.getvalue())["results"]], ["green", "yellow", "red"])
        self.assertEqual(queue, {"0.8.jpg": "green", "0.5.jpg": "yellow"})


@unittest.skipUnless(companion_tests.LUA, "lua fehlt")
class PluginTest(unittest.TestCase):
    setUp = companion_tests.LuaBridgeTest.setUp
    run_lua = companion_tests.LuaBridgeTest.run_lua

    def test_label_is_the_colour_python_reports(self):
        names = [i["filename"] for i in self.s.state["images"].values()][:2]
        plugin = os.path.join(self.tmp, "plugin")
        os.makedirs(plugin)
        with open(os.path.join(plugin, "kader.lua"), "w", encoding="utf-8") as f:
            f.write(source("kader.lua"))
        script = os.path.join(plugin, "kader_wrapper.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(FAKE_DETECTION % tuple(names))
        os.chmod(script, 0o755)

        labels = self.run_lua("detect", script=os.path.join(plugin, "kader.lua"), HARNESS_SELECT="1")["labels"]

        self.assertEqual([[c for c in crop_rating.GROUPS if label[c]] for label in labels[:2]], [["yellow"], ["green"]])


if __name__ == "__main__":
    unittest.main()
