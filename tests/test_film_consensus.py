"""Rollen-Konsens Schritt fuer Schritt, ohne Bilder: jede Detektion ist ein Kasten in einem 3000 x 2000 grossen Bild.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import film_consensus as fc                                   # noqa: E402

W, H = 3000, 2000
FRAME = (2400, 1600)
TAKT = {"pitch_frac": 0.1, "score": 0.9, "agree": 0.0, "n": 9}


def picture(film, n, size=FRAME, at=None, image=(W, H)):
    w, h = size
    x, y = at or ((image[0] - w) // 2, (image[1] - h) // 2)
    return {"film": film, "input_file": f"{film}/{n}.jpg", "_img_w": image[0], "_img_h": image[1],
            "_raw": {"x": x, "y": y, "width": w, "height": h}, "_exposure_contrast": 60}


def film(name, n, size=FRAME):
    return [picture(name, i, size) for i in range(n)]


def silent(_msg):
    pass


def keep(items):
    """Einpassen, das nichts verschiebt."""
    return [(*box, 1.0) for _path, *box in items]


class SizeTest(unittest.TestCase):
    def test_wrong_detections_do_not_move_the_size(self):
        rolls = fc.roll_sizes(film("A", 5) + film("A", 3, (1200, 1500)), {}, {})
        self.assertEqual((rolls["A"]["long_px"], rolls["A"]["short_px"]), FRAME)

    def test_two_pictures_are_no_roll_without_a_measured_scale(self):
        self.assertEqual(fc.roll_sizes(film("A", 2), {}, {}), {})

    def test_rolls_of_one_format_share_a_group(self):
        rolls = fc.roll_sizes(film("A", 3) + film("B", 3, (2400, 1560)) + film("6x6", 3, (1500, 1500)), {}, {})
        self.assertEqual(rolls["A"]["bucket"], rolls["B"]["bucket"])
        self.assertNotEqual(rolls["A"]["bucket"], rolls["6x6"]["bucket"])

    def test_measured_scale_sets_the_size(self):
        rolls = fc.roll_sizes(film("A", 9), {"A": TAKT}, {})
        fc.use_scale(rolls, {"A": TAKT}, lambda *a: ("3:2", "Test"), silent)
        mm_px = 0.1 * W / fc.PITCH_MM
        long_mm, short_mm = fc.SCALE_CFG["crop_mm"]
        self.assertAlmostEqual(rolls["A"]["long_px"], long_mm * mm_px)
        self.assertAlmostEqual(rolls["A"]["short_px"], short_mm * mm_px)


class ClampTest(unittest.TestCase):
    def clamped(self, others, size=(2640, 1760)):
        rolls = fc.roll_sizes(film("A", 5, size) + film("B", others), {}, {})
        fc.clamp_to_pool(rolls, silent)
        return rolls["A"]["long_px"], rolls["A"]["short_px"]

    def test_too_large_a_roll_takes_the_size_of_the_others(self):
        self.assertEqual(self.clamped(fc.MIN_POOL_SUPPORT), FRAME)

    def test_few_other_pictures_do_not_count(self):
        self.assertEqual(self.clamped(fc.MIN_POOL_SUPPORT - 1), (2640, 1760))

    def test_a_smaller_roll_keeps_its_size(self):
        self.assertEqual(self.clamped(fc.MIN_POOL_SUPPORT, (2160, 1440)), (2160, 1440))


class PlaceTest(unittest.TestCase):
    def boxes(self, results):
        return {p["r"]["input_file"]: p["box"] for p in fc.start_boxes(fc.roll_sizes(results, {}, {}))}

    def test_half_a_frame_gets_the_usual_size_and_place(self):
        half = picture("A", 9, (1100, 1600), at=(100, 200))
        self.assertEqual(self.boxes(film("A", 6) + [half])["A/9.jpg"], (300, 200, *FRAME))

    def test_a_portrait_picture_gets_a_portrait_box(self):
        portrait = picture("A", 9, FRAME[::-1], image=(H, W))
        self.assertEqual(self.boxes(film("A", 6) + [portrait])["A/9.jpg"], (200, 300, *FRAME[::-1]))

    def test_box_stays_inside_the_picture(self):
        edge = picture("A", 9, FRAME, at=(590, 390))
        x, y, w, h = self.boxes(film("A", 6) + [edge])["A/9.jpg"]
        self.assertLessEqual((x + w, y + h), (W, H))


class RatingTest(unittest.TestCase):
    def confidence(self, results, fit=keep):
        fc.apply(results, {}, fit, None, silent)
        return [r["confidence"] for r in results]

    def test_blurred_edges_lower_the_confidence(self):
        sharp = self.confidence(film("A", 9))
        blurred = self.confidence(film("A", 9), lambda items: [(*box, 0.2) for _path, *box in items])
        self.assertGreater(min(sharp), max(blurred))

    def test_low_contrast_is_named_as_the_reason(self):
        results = film("A", 9)
        results[0]["_exposure_contrast"] = 8
        conf = self.confidence(results)
        self.assertLess(conf[0], conf[1])
        self.assertIn("low_contrast", [r["key"] for r in results[0]["reasons"]])

    def test_pictures_of_a_small_roll_are_left_alone(self):
        results = film("A", 2)
        self.assertIsNone(fc.apply(results, {}, keep, None, silent))
        self.assertNotIn("confidence", results[0])


if __name__ == "__main__":
    unittest.main()
