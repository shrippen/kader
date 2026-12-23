"""Schraeglage und Filmformate: Python entscheidet, die Oberflaeche zeigt nur an."""
import json
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request

import kader
from companion import skew
from test_companion import ROOT, make_session
from companion.server import make_server

STATIC = os.path.join(ROOT, "companion", "static")


def script(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


class SkewRuleTest(unittest.TestCase):
    def flags(self, deg, conf, chosen=None, **extra):
        got = skew.public({"deg": deg, "conf": conf, **extra}, chosen)
        return {k for k in ("noted", "unsure", "tilted", "corrected") if got[k]}

    def test_flags(self):
        self.assertEqual(self.flags(0.49, 0.9), set())
        self.assertEqual(self.flags(-0.5, 0.4), {"noted", "tilted"})
        self.assertEqual(self.flags(2.0, 0.39), {"noted", "unsure"})

    def test_corrected_only_near_its_angle(self):
        straight = {"deg": 1.0, "crop": [0, 0, 1, 1]}
        self.assertIn("corrected", self.flags(1.0, 0.9, 1.1, straight=straight))
        self.assertNotIn("corrected", self.flags(1.0, 0.9, 1.2, straight=straight))
        self.assertNotIn("corrected", self.flags(1.0, 0.9, None, straight=straight))

    def test_auto_starts_below_the_note(self):
        self.assertEqual(skew.auto_deg({"deg": -0.3, "conf": 0.4}), -0.3)
        self.assertIsNone(skew.auto_deg({"deg": 0.29, "conf": 0.9}))
        self.assertIsNone(skew.auto_deg({"deg": 3.0, "conf": 0.39}))

    def test_nothing_measured(self):
        for nothing in (None, {}, {"deg": None, "conf": 0.0}):
            self.assertIsNone(skew.auto_deg(nothing))
            self.assertEqual(skew.public(nothing, None), nothing)


class SessionPayloadTest(unittest.TestCase):
    """Was der Browser bekommt."""
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.session = make_session(tmp)
        self.app = make_server(self.session)
        threading.Thread(target=self.app.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.app.httpd.shutdown)

    def payload(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.app.port}/api/session",
                                     headers={"X-Token": self.app.token})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    def test_formats_are_those_of_the_detection(self):
        self.assertEqual(self.payload()["formats"], list(kader.ASPECT_RATIOS))

    def test_skew_comes_with_its_rating(self):
        self.session.image(101)["detected"]["skew"] = {"deg": 1.4, "conf": 0.9}
        self.assertTrue(self.payload()["images"][0]["skew"]["tilted"])


class BrowserHasNoRuleTest(unittest.TestCase):
    def test_no_film_format_in_the_scripts(self):
        for name in ("app.js", "editor.js", "gallery.js"):
            for fmt in [*kader.ASPECT_RATIOS, "4x5"]:
                self.assertFalse(f"'{fmt}'" in script(name), f"{name}: {fmt}")

    def test_no_skew_threshold_in_the_scripts(self):
        rule = re.compile(r"(sk|skew)\.(conf|deg)\)? *[<>]=? *0\.\d|straight\.deg")
        for name in ("app.js", "editor.js", "gallery.js"):
            self.assertIsNone(rule.search(script(name)), name)


if __name__ == "__main__":
    unittest.main()
