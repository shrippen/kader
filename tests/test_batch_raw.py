"""Stapellauf des Plugins mit RAW-Dateien: dieselbe Umwandlung wie in der Web-Oberflaeche.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import kader                                                 # noqa: E402

# steht fuer darktable-cli: "entwickelt" ein RAW, indem es den Inhalt samt uebergebenem Sidecar in die Ausgabe schreibt
FAKE_CLI = """#!%s
import sys
args = sys.argv[1:sys.argv.index("--out-ext")]
if "kaputt" in args[0]:
    sys.exit("nicht lesbar")
with open(args[-1], "w") as out:
    out.write("".join(open(a).read() for a in args[:-1]))
""" % sys.executable


class BatchRawTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file("bin/darktable-cli", FAKE_CLI, 0o755)

    def file(self, rel, text, mode=0o644):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def run_batch(self, paths):
        """Stapellauf; liefert (Inhalte, die die Erkennung zu lesen bekam, Fortschritt)."""
        seen = []
        sample_paths = kader._sample_paths

        def look(files, n=12):
            for path in files:
                with open(path, encoding="utf-8") as f:
                    seen.append(f.read())
            return sample_paths(files, n)

        err = io.StringIO()
        env = {"PATH": os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"]}
        with unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch.object(kader, "__file__", os.path.join(self.tmp, "kader.py")), \
                unittest.mock.patch.object(kader, "_sample_paths", look), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            kader._run_batch_pipeline(paths, 0.3, 0.5, False, "35mm")
        return seen, err.getvalue()

    def test_same_name_in_two_rolls(self):
        """Die Kamera zaehlt je Film neu: IMG_1.ARW gibt es dann in jeder Rolle."""
        rolls = [self.file(f"{roll}/IMG_1.ARW", roll) for roll in ("A", "B")]
        texts, _ = self.run_batch(rolls)
        self.assertEqual(sorted(texts), ["A", "B"])

    def test_crop_in_the_sidecar_is_left_out(self):
        raw = self.file("A/IMG_1.ARW", "raw ")
        self.file("A/IMG_1.ARW.xmp", '<rdf:li darktable:operation="crop" darktable:enabled="1"/>')
        texts, _ = self.run_batch([raw])
        self.assertEqual(texts, ['raw <rdf:li darktable:operation="crop" darktable:enabled="0"/>'])

    def test_progress_counts_conversion_and_detection(self):
        raws = [self.file(f"A/{name}.ARW", name) for name in ("eins", "kaputt")]
        _, err = self.run_batch(raws)
        steps = [tuple(map(int, m)) for m in re.findall(r"^PROGRESS (\d+)/(\d+)$", err, re.M)]
        self.assertEqual({total for _, total in steps}, {6})            # 2 Umwandlungen, 2 x 2 Durchlaeufe
        self.assertEqual([done for done, _ in steps], sorted(done for done, _ in steps))
        self.assertIn("BATCHINFO raw_export=2", err)
        self.assertRegex(err, r"WARN: .*kaputt")

    def test_without_darktable_cli(self):
        os.remove(os.path.join(self.tmp, "bin", "darktable-cli"))
        with unittest.mock.patch("companion.programs.find", return_value=None), \
                unittest.mock.patch("shutil.which", return_value=None):
            _, err = self.run_batch([self.file("A/IMG_1.ARW", "x")])
        self.assertEqual(err.count("WARN: Export: darktable-cli nicht gefunden"), 1)
        self.assertIn("BATCHDONE green=0 yellow=0 red=0", err)


if __name__ == "__main__":
    unittest.main()
