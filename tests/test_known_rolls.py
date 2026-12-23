"""Tests des Vorwissens aus fertig geprueften Rollen (companion/known_rolls.py) und seiner Wirkung in der Erkennung.

Ausfuehren:  .venv/bin/python -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import frame_edges                                      # noqa: E402
import kader                                            # noqa: E402
from companion import detect, known_rolls               # noqa: E402
from companion import session as sess                   # noqa: E402
from tests.test_frame_edges import FRAME_H, FRAME_W, IMG_W, _Rolls, scan   # noqa: E402

SIZE = (600, 400)
CROP = (0.05, 0.05, 0.95, 0.95)                         # 540 x 360 px = 0.9 und 0.6 der langen Kante
CAMERA = "Beispiel Kamera 1"
FMT = "35mm"


class KnownRollsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {"XDG_CONFIG_HOME": os.path.join(self.tmp, "cfg"), "APPDATA": os.path.join(self.tmp, "cfg")}
        patcher = unittest.mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self, film, crops=(CROP,) * 3, camera=CAMERA, size=SIZE, confidence=0.9):
        folder = os.path.join(self.tmp, film)
        os.makedirs(folder, exist_ok=True)
        images = []
        for i, crop in enumerate(crops):
            path = os.path.join(folder, f"{i}.jpg")
            exif = Image.Exif()
            if camera:
                exif[known_rolls.EXIF_MODEL] = camera
            Image.new("RGB", size, (90, 90, 90)).save(path, exif=exif)
            images.append({"id": i + 1, "path": path, "export_size": list(size),
                           "detected": {"crop": list(crop), "confidence": confidence, "method": "test", "reasons": []}})
        s = sess.Session.create({"mode": "folder", "images": images}, os.path.join(self.tmp, "root"))
        for i in range(len(images)):
            s.set_export(i + 1, images[i]["path"])
        s.mark_analysis_done()
        return s

    def finish(self, film, **kw):
        s = self.session(film, **kw)
        known_rolls.remember(s)
        return s

    def suggest(self, **kw):
        s = self.session("Neu", **kw)
        return known_rolls.suggest(s, list(s.state["images"].values()))

    def test_two_rolls_that_agree_give_the_size(self):
        self.finish("A")
        self.assertIsNone(self.suggest())               # eine Rolle allein genuegt nicht
        self.finish("B")
        self.assertEqual(self.suggest(), (0.9, 0.6))

    def test_portrait_is_the_same_size(self):
        self.finish("A")
        self.finish("B", size=SIZE[::-1])
        self.assertEqual(self.suggest(), (0.9, 0.6))

    def test_other_camera_size_or_format_does_not_count(self):
        for film in "AB":
            self.finish(film)
        self.assertIsNone(self.suggest(camera="Andere Kamera"))
        self.assertIsNone(self.suggest(camera=None))
        self.assertIsNone(self.suggest(size=(1200, 800)))
        s = self.session("C")
        paths = {img["path"]: img["id"] for img in s.state["images"].values()}
        self.assertEqual(detect.Analyzer(s)._known_sizes(paths, "6x6"), {})

    def test_rolls_that_disagree_give_nothing(self):
        self.finish("A")
        self.finish("B", crops=((0.1, 0.1, 0.9, 0.9),) * 3)
        self.assertIsNone(self.suggest())

    def test_a_new_distance_replaces_the_old_one(self):
        for film in "AB":
            self.finish(film)
        for film in "CDEFG":
            self.finish(film, crops=((0.1, 0.1, 0.9, 0.9),) * 3)
        self.assertEqual(self.suggest(), (0.8, 0.53333))

    def test_only_crops_that_are_written_count(self):
        for film in "AB":
            self.finish(film, confidence=0.05)          # rot und ungeprueft
        self.assertEqual(known_rolls._load(), [])

    def test_scattered_or_short_roll_is_not_kept(self):
        self.finish("A", crops=(CROP, (0.1, 0.1, 0.9, 0.9), (0.2, 0.2, 0.8, 0.8)))
        self.finish("B", crops=(CROP, CROP))
        self.assertEqual(known_rolls._load(), [])

    def test_finishing_again_replaces_the_roll(self):
        s = self.finish("A")
        known_rolls.remember(s)
        self.assertEqual(len(known_rolls._load()), 1)

    def test_the_same_folder_is_one_roll_in_every_session(self):
        self.finish("A")
        self.finish("A")
        self.assertEqual(len(known_rolls._load()), 1)

    def test_finishing_again_without_crops_forgets_the_roll(self):
        s = self.finish("A")
        s.patch_images([1, 2, 3], {"decision": "skip"})
        known_rolls.remember(s)
        self.assertEqual(known_rolls._load(), [])

    def test_a_changed_distance_ends_the_old_size_at_once(self):
        for film in "ABCDE":
            self.finish(film)
        self.finish("F", crops=((0.1, 0.1, 0.9, 0.9),) * 3)
        self.assertIsNone(self.suggest())

    def test_nothing_here_stops_done_or_the_analysis(self):
        for broken in ([1], [{}], [{"roll": "x"}], {"a": 1}):
            os.makedirs(os.path.dirname(known_rolls.path()), exist_ok=True)
            with open(known_rolls.path(), "w", encoding="utf-8") as f:
                json.dump(broken, f)
            self.assertIsNone(self.suggest(), broken)
            self.finish("A")

    def test_huge_picture_gives_nothing(self):
        with unittest.mock.patch.object(Image, "MAX_IMAGE_PIXELS", 1000):      # wirft ab dem Doppelten
            self.finish("A")
            self.assertIsNone(self.suggest())

    def test_no_names_are_kept(self):
        self.finish("Urlaub 1998")
        with open(known_rolls.path(), encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("Urlaub", text)
        self.assertNotIn(self.tmp, text)

    def test_done_keeps_the_roll_even_if_the_file_cannot_be_written(self):
        s = self.session("A")
        with unittest.mock.patch.object(known_rolls, "atomic_write_json", side_effect=PermissionError("voll")):
            s.finish()
        self.assertEqual(known_rolls._load(), [])
        s = self.session("B")
        s.finish()
        self.assertEqual(len(known_rolls._load()), 1)

    def test_detection_gets_the_size_of_its_roll(self):
        for film in "AB":
            self.finish(film)
        s = self.session("Neu")
        runner = detect.Analyzer(s)
        paths = {img["path"]: img["id"] for img in s.state["images"].values()}
        self.assertEqual(runner._known_sizes(paths, FMT), {"Neu": (0.9, 0.6)})


class WeakRollTest(_Rolls):
    """Schwache Rolle ohne Takt: bestaetigt das Vorwissen ihre Groesse, gilt die Kantenmessung."""

    def methods(self, factor):
        crop = [(side - 2 * kader.EDGES_INSET * FRAME_W) / IMG_W * factor for side in (FRAME_W, FRAME_H)]
        paths = self.write([scan(110, 80, 1)])
        with unittest.mock.patch.object(kader, "EDGES_MIN_ROLL", 9.0), \
                unittest.mock.patch.dict(kader.SCALE_CFG, enabled=False):
            out = kader.compute_batch(paths, 0.3, False, FMT, report=lambda msg: None, known={"Rolle": crop})
        return [r["method"] == "frame_edges" for r in out["results"]]

    def test_confirmed_size_counts(self):
        self.assertEqual(self.methods(1.0), [True])

    def test_other_size_does_not(self):
        self.assertEqual(self.methods(0.94), [False])
        self.assertEqual(self.methods(1.06), [False])

    def test_almost_no_edges_confirm_nothing(self):
        picture = {"img_w": 2000, "img_h": 1333}
        for score, expected in ((0.02, False), (0.2, True)):
            info = {"long_px": 1800, "short_px": 1200, "score_w": score, "score_h": 0.2}
            self.assertIs(frame_edges.is_known(info, picture, (0.9, 0.6)), expected)


class RollSizeTest(unittest.TestCase):
    """Zwei gleich starke Kantenpaare: das Vorwissen entscheidet; eine klare Kante schlaegt es."""

    W = 1000

    def size(self, strong, known=None, mm_px=None):
        ws, hs = np.arange(700, 960), np.arange(450, 660)
        cw, ch = np.zeros(len(ws), np.float32), np.zeros(len(hs), np.float32)
        for width, height, value in strong:
            cw[np.abs(ws - width) < 5], ch[np.abs(hs - height) < 5] = value, value
        item = {"ws": ws, "hs": hs, "cw": cw, "ch": ch, "w": self.W}
        roll = frame_edges.roll_size([item], mm_px, known=known)
        return roll["W"], roll["H"]

    def test_decides_between_equal_edges(self):
        equal = ((900, 600, 0.3), (780, 520, 0.31))
        self.assertEqual(self.size(equal), (780, 520))
        self.assertEqual(self.size(equal, known=(0.9, 0.6)), (900, 600))

    def test_clear_edges_win(self):
        self.assertEqual(self.size(((900, 600, 0.3), (780, 520, 0.6)), known=(0.9, 0.6)), (780, 520))


if __name__ == "__main__":
    unittest.main()
