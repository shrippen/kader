"""Sitzungen, die eine aeltere Version angelegt hat, liefern nach dem Fortsetzen richtige Ergebnisse.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from companion import pp3, upgrade                          # noqa: E402
from companion.session import read_json  # noqa: E402
from test_straighten_targets import TILT, AngleCase, straight_crop          # noqa: E402

OWN_DEG = 1.5               # Winkel, den der Nutzer vorher in RawTherapee gesetzt hat


class UpgradeTest(AngleCase):
    def degree(self, path):
        with open(path + ".pp3", encoding="utf-8") as f:
            return float(pp3.get_value(f.read(), "Rotation", "Degree") or 0.0)

    def old(self, s):
        s.state["v"] = 1
        s.save()

    def old_raw_session(self):
        """RAW, dessen Export noch mit dem Winkel des Profils entwickelt wurde."""
        path = self.file("F/a.nef")
        self.file("F/a.nef.pp3", f"[Rotation]\nDegree={OWN_DEG}\n".encode())
        s = self.session("rawtherapee", [(path, 0.9, [1500, 1000])], converter="rawtherapee")
        s.set_export(1, "exports/F/a.jpg")
        self.old(s)
        return s, path

    def test_angle_of_the_profile_stays_with_an_old_export(self):
        s, path = self.old_raw_session()
        upgrade.upgrade(s)
        s.finish()
        self.assertEqual(self.degree(path), OWN_DEG)
        # ein zweites "Fertig" zaehlt den Winkel nicht doppelt, auch nach erneutem Oeffnen
        s.reopen()
        upgrade.upgrade(s)
        s.patch_images([1], {"straighten": {"deg": TILT}})
        s.patch_images([1], {"crop": straight_crop(TILT)})
        s.finish()
        self.assertEqual(self.degree(path), OWN_DEG + TILT)

    def test_new_export_measures_without_the_angle(self):
        s, path = self.old_raw_session()
        upgrade.upgrade(s)
        s.set_export(1, "exports/F/neu.jpg")
        s.finish()
        self.assertEqual(self.degree(path), 0.0)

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
