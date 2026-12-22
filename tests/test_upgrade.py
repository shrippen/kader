"""Sitzungen, die eine aeltere Version angelegt hat, liefern nach dem Fortsetzen richtige Ergebnisse.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from companion import upgrade                               # noqa: E402
from companion.session import STATE_VERSION, read_json      # noqa: E402
from test_straighten_targets import AngleCase, H, W         # noqa: E402


class UpgradeTest(AngleCase):
    def old(self, s):
        s.state["v"] = 1
        s.save()

    def raw_session(self, profile):
        """RAW, dessen Export eine aeltere Version mit dem Profil entwickelt hat, von Hand korrigiert und fertig."""
        path = self.file("F/a.nef")
        self.file("F/a.nef.pp3", profile)
        s = self.session("rawtherapee", [(path, 0.9, [W, H])], converter="rawtherapee")
        s.set_export(1, "exports/F/a.jpg")
        os.makedirs(s.path("exports", "F"))
        with open(s.path("exports", "F", "a.jpg"), "wb") as f:
            f.write(b"x")
        s.patch_images([1], {"crop": [0.2, 0.2, 0.8, 0.8]})
        s.finish()
        self.old(s)
        with open(path + ".pp3", "wb") as f:            # der Winkel stand schon vorher da und blieb stehen
            f.write(profile)
        return s

    def test_export_turned_by_the_profile_is_made_and_measured_again(self):
        """RawTherapee vergroessert gedrehte Bilder je nach AutoFill; der alte Crop passt dann zu keinem neuen Profil."""
        s = self.raw_session(b"[Rotation]\nDegree=1.5\n")
        upgrade.upgrade(s)
        img = s.image(1)
        self.assertEqual((s.phase, img["status"], img["export"], img["detected"], img["manual"]),
                         ("analyzing", "pending", None, None, None))
        self.assertFalse(os.path.exists(s.path("exports", "F", "a.jpg")))

    def test_straight_export_stays(self):
        s = self.raw_session(b"[Rotation]\nDegree=0\n")
        before = dict(s.image(1))
        upgrade.upgrade(s)
        self.assertEqual((s.phase, s.image(1)), ("applied", before))

    def test_once_only(self):
        s = self.raw_session(b"[Rotation]\nDegree=1.5\n")
        s.state["v"] = STATE_VERSION
        upgrade.upgrade(s)
        self.assertEqual(s.phase, "applied")

    def test_angle_an_older_version_left_out_is_written(self):
        for target, name, key in (("rawtherapee", "a.jpg", "Degree=3.0"), ("xmp", "b.nef", 'CropAngle="3.000000"')):
            with self.subTest(target):
                s, path = self.finished(target, name)
                side = path + ".pp3" if target == "rawtherapee" else os.path.splitext(path)[0] + ".xmp"
                with open(side, encoding="utf-8") as f:
                    text = f.read()
                with open(side, "w", encoding="utf-8") as f:        # so stand es nach der aelteren Version da
                    f.write(text.replace(key, key.replace("3", "0")))
                self.old(s)
                upgrade.upgrade(s)
                s.reopen()
                s.finish()
                with open(side, encoding="utf-8") as f:
                    self.assertIn(key, f.read())

    def test_other_targets_keep_their_record(self):
        s, _ = self.finished("copies", "a.jpg")
        applied = read_json(s.path("applied.json"))
        self.old(s)
        upgrade.upgrade(s)
        self.assertEqual(read_json(s.path("applied.json")), applied)


if __name__ == "__main__":
    unittest.main()
