"""Winkel in den Sidecars: ein schief liegender Rahmen kommt gerade und genau heraus.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import math
import os
import re
import subprocess
import sys
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cv2                                                   # noqa: E402
import numpy as np                                           # noqa: E402

from companion import converters, pp3                        # noqa: E402
from companion.targets.copies import rotate_expand           # noqa: E402
from companion.targets.xmp import crop_values                # noqa: E402
from test_standalone import Tmp                              # noqa: E402

W, H = 1500, 1000
FRAME_C, FRAME_S = (700, 520), (900, 600)       # Rahmen: Mitte und Groesse, absichtlich nicht mittig
TILT = 3.0
MARGIN = 6                                      # px, damit ein weicher Rand nicht zaehlt
BRIGHT = 110
TOL_PX = 2

# EXIF-Orientierung: Sensorlage aus der Anzeigelage
STORED = {1: lambda a: a, 2: np.fliplr, 3: lambda a: np.rot90(a, 2), 4: np.flipud,
          5: lambda a: a.transpose(1, 0, 2), 6: lambda a: np.rot90(a, 1),
          7: lambda a: np.rot90(a, 2).transpose(1, 0, 2), 8: lambda a: np.rot90(a, -1)}


def picture(deg):
    """Heller Rahmen, um ``deg`` im Uhrzeigersinn verdreht, auf dunklem Grund."""
    img = np.full((H, W, 3), 30, np.uint8)
    pts = cv2.boxPoints((FRAME_C, FRAME_S, deg))
    cv2.fillPoly(img, [np.round(pts * 16).astype(np.int32)], (200, 200, 200), cv2.LINE_AA, 4)
    return img


def straight_crop(deg):
    """Der Rahmen im geradegestellten Bild (Bounding-Box), so wie ihn die Erkennung liefert."""
    mask = rotate_expand(picture(deg), deg)[..., 0] > BRIGHT
    ys, xs = np.where(mask)
    h, w = mask.shape
    return [(xs.min() + MARGIN) / w, (ys.min() + MARGIN) / h, (xs.max() - MARGIN) / w, (ys.max() - MARGIN) / h]


def adobe_render(stored, values):
    """Wendet ``crs:Crop*`` an wie darktables Lightroom-Import: um die Mitte drehen, dann die Ecken."""
    v = {name: float(x) for (_, name), x in values.items() if name != "HasCrop"}
    h, w = stored.shape[:2]
    t = math.radians(v["CropAngle"])
    corners = []
    turned = rotate_expand(stored, v["CropAngle"])
    for x, y in ((v["CropLeft"], v["CropTop"]), (v["CropRight"], v["CropBottom"])):
        dx, dy = (x - 0.5) * w, (y - 0.5) * h
        corners += [dx * math.cos(t) + dy * math.sin(t) + turned.shape[1] / 2,
                    -dx * math.sin(t) + dy * math.cos(t) + turned.shape[0] / 2]
    l, t, r, b = (int(round(c)) for c in corners)
    return turned[t:b, l:r]


class AngleCase(Tmp):
    def finished(self, target, name, straighten=TILT):
        """Sitzung mit einem schiefen Bild, fertig gemeldet; liefert (Sitzung, Bildpfad)."""
        path = os.path.join(self.tmp, "F", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        cv2.imwrite(path + ".jpg", picture(TILT), [cv2.IMWRITE_JPEG_QUALITY, 98])
        os.replace(path + ".jpg", path)
        s = self.session(target, [(path, 0.9, [W, H])], converter="rawpy")
        self.set_tilt(s, straighten)
        s.finish()
        return s, path

    def set_tilt(self, s, deg):
        s.patch_images([1], {"straighten": {"deg": deg} if deg else None})
        s.patch_images([1], {"crop": straight_crop(deg) if deg else [0.1, 0.1, 0.9, 0.9]})

    def assert_frame(self, img, size):
        self.assertLessEqual(max(abs(img.shape[1] - size[0]), abs(img.shape[0] - size[1])), TOL_PX, img.shape)
        self.assertGreater(img[..., 0].min(), BRIGHT)       # nirgends schaut der dunkle Grund herein


class LightroomAngleTest(AngleCase):
    def test_every_orientation(self):
        size = [n - 2 * MARGIN for n in FRAME_S]
        for deg in (TILT, -TILT):
            crop = straight_crop(deg)
            for orient, to_stored in STORED.items():
                with self.subTest(deg=deg, orientation=orient):
                    values = crop_values(crop, deg, (W, H), orient)
                    got = adobe_render(to_stored(picture(deg)).copy(), values)
                    self.assert_frame(got, size if orient < 5 else size[::-1])

    def test_sidecar_holds_the_angle_and_drops_it_again(self):
        with unittest.mock.patch("companion.targets.xmp.raw_orientation", return_value=1):
            s, path = self.finished("xmp", "a.nef")
            self.assertEqual(self.crs(path, "CropAngle"), TILT)
            s.reopen()
            self.set_tilt(s, None)
            s.finish()
        self.assertEqual([self.crs(path, k) for k in ("CropAngle", "CropLeft", "CropRight")], [0.0, 0.1, 0.9])

    def crs(self, path, name):
        with open(os.path.splitext(path)[0] + ".xmp", encoding="utf-8") as f:
            return float(re.search(rf'crs:{name}="([^"]+)"', f.read()).group(1))


class RawTherapeeAngleTest(AngleCase):
    def value(self, path, section, key):
        with open(path + ".pp3", encoding="utf-8") as f:
            return pp3.get_value(f.read(), section, key)

    def test_profile_holds_the_angle_and_drops_it_again(self):
        s, path = self.finished("rawtherapee", "a.jpg")
        self.assertEqual(float(self.value(path, "Rotation", "Degree")), TILT)
        self.assertEqual(self.value(path, "Common Properties for Transformations", "AutoFill"), "false")
        s.reopen()
        s.patch_images([1], {"decision": "skip"})
        s.finish()
        self.assertEqual(float(self.value(path, "Rotation", "Degree")), 0.0)
        self.assertEqual(self.value(path, "Crop", "Enabled"), "false")

    def test_crop_without_tilt_replaces_an_angle_of_the_profile(self):
        """Gemessen wird am ungedrehten Bild; ein stehen gebliebener Winkel verschoebe den Crop."""
        self.file("F/a.jpg.pp3", b"[Rotation]\nDegree=1.5\n")
        _, path = self.finished("rawtherapee", "a.jpg", straighten=None)
        self.assertEqual(float(self.value(path, "Rotation", "Degree")), 0.0)

    @unittest.skipUnless(converters.find_rawtherapee_cli(), "rawtherapee-cli fehlt")
    def test_real_rawtherapee_cuts_the_frame(self):
        _, path = self.finished("rawtherapee", "a.jpg")
        out = os.path.join(self.tmp, "out.jpg")
        subprocess.run([converters.find_rawtherapee_cli(), "-Y", "-o", out, "-s", "-j98", "-c", path],
                       capture_output=True, timeout=120)
        self.assert_frame(cv2.imread(out), [n - 2 * MARGIN for n in FRAME_S])

    @unittest.skipUnless(converters.find_rawtherapee_cli(), "rawtherapee-cli fehlt")
    def test_export_for_the_detection_is_not_rotated(self):
        """Zweite Erkennung nach "Fertig": das Profil traegt den Winkel schon, gemessen wird ohne ihn."""
        _, path = self.finished("rawtherapee", "a.jpg")
        out = os.path.join(self.tmp, "exp", "a.jpg")
        converters._export_rawtherapee(converters.find_rawtherapee_cli(), path, out, self.tmp)
        got = cv2.imread(out)
        self.assertEqual(got.shape, (H, W, 3))
        self.assertLess(np.abs(got.astype(int) - picture(TILT)).mean(), 5)


if __name__ == "__main__":
    unittest.main()
