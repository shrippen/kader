"""Sitzungen, die eine aeltere Version angelegt hat, liefern nach dem Fortsetzen richtige Ergebnisse.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from companion import upgrade                               # noqa: E402
from companion import files                                 # noqa: E402
from companion.files import read_json                       # noqa: E402
from companion.session import STATE_VERSION                 # noqa: E402
from test_straighten_targets import AngleCase, H, W         # noqa: E402


class UpgradeTest(AngleCase):
    def old(self, s):
        s.state["v"] = 1
        s.save()
        record = read_json(s.path("applied.json"))
        del record["targets"]               # gab es noch nicht
        files.atomic_write_json(s.path("applied.json"), record)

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

    def test_export_enlarged_by_another_correction_is_measured_again(self):
        """AutoFill (ohne Zeile: an) vergroessert auch bei Perspektive, Verzeichnung und Objektivprofil."""
        for profile in (b"[Perspective]\nHorizontal=10\n", b"[Distortion]\nAmount=-0.2\n",
                        b"[LensProfile]\nLcMode=lfauto\nUseDistortion=true\n"):
            with self.subTest(profile):
                s = self.raw_session(profile)
                upgrade.upgrade(s)
                self.assertEqual(s.phase, "analyzing")

    def test_export_that_fits_stays(self):
        """Handkorrekturen bleiben, wo der alte Export zum neuen Profil passt."""
        fill_off = b"[Common Properties for Transformations]\nAutoFill=false\n"
        for profile in (b"[Rotation]\nDegree=0\n[Distortion]\nAmount=0\n[LensProfile]\nLcMode=none\nUseDistortion=true\n",
                        b"[Crop]\nEnabled=true\n", fill_off + b"[Perspective]\nHorizontal=10\n",
                        b"[Perspective]\nMethod=simple\nHorizontal=0\nCameraFocalLength=50\nControlLineValues=\n"):
            with self.subTest(profile):
                s = self.raw_session(profile)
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

    def test_angle_is_written_after_another_target_was_finished(self):
        s, path = self.finished("xmp", "b.nef")
        side = os.path.splitext(path)[0] + ".xmp"
        with open(side, encoding="utf-8") as f:
            text = f.read()
        with open(side, "w", encoding="utf-8") as f:
            f.write(text.replace('CropAngle="3', 'CropAngle="0'))
        s.reopen()
        s.set_target("json")
        s.finish()
        self.old(s)
        upgrade.upgrade(s)
        s.reopen()
        s.set_target("xmp")
        s.finish()
        with open(side, encoding="utf-8") as f:
            self.assertIn('CropAngle="3.000000"', f.read())

    def test_what_was_changed_outside_stays(self):
        """Ohne Winkel gibt es nichts nachzutragen; einen Crop, den der Nutzer spaeter im Programm setzte, behaelt er."""
        for target in ("xmp", "rawtherapee", "darktable_xmp", "copies"):
            with self.subTest(target):
                s, _ = self.finished(target, "a.nef" if target != "copies" else "a.jpg", straighten=None)
                self.old(s)
                upgrade.upgrade(s)
                s.reopen()
                self.assertFalse(s.build_plan()[0][0]["changed"])

    def test_copy_is_renewed_after_another_target_was_finished(self):
        s, _ = self.finished("copies", "a.jpg", straighten=None)
        s.reopen()
        s.patch_images([1], {"crop": [0.3, 0.3, 0.7, 0.7]})
        s.set_target("json")
        s.finish()
        s.reopen()
        s.set_target("copies")
        self.old(s)
        upgrade.upgrade(s)
        entry = s.build_plan()[0][0]
        self.assertEqual((entry["changed"], entry["was_applied"]), (True, True))

    def test_other_targets_keep_their_record(self):
        s, _ = self.finished("copies", "a.jpg")
        applied = read_json(s.path("applied.json"))
        self.old(s)
        upgrade.upgrade(s)
        self.assertEqual(read_json(s.path("applied.json"))["images"], applied["images"])
        s.reopen()
        self.assertFalse(s.build_plan()[0][0]["changed"])


if __name__ == "__main__":
    unittest.main()
