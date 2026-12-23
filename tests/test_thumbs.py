"""Vorschauen: der Editor bekommt gezoomt das ganze Bild (companion/thumbs.py)."""
import io
import os
import tempfile
import unittest

from PIL import Image

from companion.thumbs import thumb_bytes

SIZE = (6000, 4000)      # 24-MP-Scan


class ThumbTest(unittest.TestCase):
    def test_full_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "scan.jpg")
            Image.new("RGB", SIZE).save(src)
            data = thumb_bytes(src, os.path.join(tmp, "thumbs"), "1", max(SIZE))
            self.assertEqual(Image.open(io.BytesIO(data)).size, SIZE)


if __name__ == "__main__":
    unittest.main()
