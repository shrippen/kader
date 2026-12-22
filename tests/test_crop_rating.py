"""Die Bewertungsregeln (crop_rating.py) und dass jeder Nutzer dieselbe nimmt.

Lauf: .venv/bin/python -m unittest discover -s tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import crop_rating as rating                    # noqa: E402
from companion import messages   # noqa: E402
from companion import session as sess           # noqa: E402
from companion.sources import folder_job       # noqa: E402

REF = {"x": 100, "y": 100, "width": 1600, "height": 1000}


def detected(conf, crop=(0.1, 0.1, 0.9, 0.9)):
    return {"crop": list(crop), "confidence": conf, "method": "test", "reasons": []}


def moved(**delta):
    return {k: v + delta.get(k, 0) for k, v in REF.items()}


class HitRuleTest(unittest.TestCase):

    def test_every_edge_counts(self):
        self.assertTrue(rating.is_hit(rating.edge_deltas(moved(x=24), REF)))
        self.assertFalse(rating.is_hit(rating.edge_deltas(moved(x=25), REF)))           # Lage
        self.assertFalse(rating.is_hit(rating.edge_deltas(moved(width=25), REF)))       # Groesse
        self.assertFalse(rating.is_hit(rating.edge_deltas(moved(x=15, width=15), REF)))   # rechts 30 px

    def test_tolerance_scales_with_the_image(self):
        d = rating.edge_deltas(moved(y=80), REF)
        self.assertFalse(rating.is_hit(d, rating.edge_tolerance([2000, 1333])))
        self.assertTrue(rating.is_hit(d, rating.edge_tolerance([8000, 5333])))

    def test_measuring_tool_uses_the_rule(self):
        import eval as ev
        result = {"filename": "a.jpg", "confidence": 0.9, **moved(x=100)}      # richtige Groesse, falsche Lage
        rows = ev.collect_deltas([result], {"Film 1/a.jpg": {"manual_crop": REF}})
        self.assertFalse(ev.is_hit(rows[0]))
        self.assertTrue(ev.is_size_hit(rows[0]))


class FeedbackReportTest(unittest.TestCase):
    """tools/feedback_report.py: Korrekturrate je Gruppe, falsches Gruen, Ground-Truth-Export."""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import feedback_report
        self.fr = feedback_report
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")

    def session(self, confs, phase="applied", corrections=None, parts=None):
        imgs = []
        for i, c in enumerate(confs, start=1):
            p = os.path.join(self.tmp, "Film X", f"img{i}.arw")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(b"x")
            det = detected(c)
            if parts:
                det["conf_parts"] = parts
            imgs.append({"id": i, "path": p, "detected": det, "export_size": [3000, 2000]})
        s = sess.Session.create({"images": imgs}, self.root)
        s.mark_analysis_done()
        for iid, crop in (corrections or {}).items():
            s.patch_images([iid], {"crop": crop})
        s.state["phase"] = phase
        s.save()
        return s

    def report(self):
        sessions = self.fr.load_sessions(sess.list_sessions(self.root))
        rows = self.fr.collect(sessions)
        return rows, self.fr.summarize(rows), sessions

    def test_rates_and_false_green(self):
        # detected = (0.1,0.1,0.9,0.9) -> 2400x1600 px. Korrekturen: 1 winzig (Treffer), 2 stark (zu weit)
        parts = {"size_agree": 0.9, "edge_score": 0.2, "film_trust": 0.8, "exposure_factor": 1.0}
        self.session([0.9, 0.8, 0.7, 0.4, 0.1], corrections={
            1: [0.1, 0.1, 0.905, 0.9],          # ~15 px Unterschied: innerhalb der Toleranz
            2: [0.1, 0.25, 0.9, 0.9]}, parts=parts)   # 300 px in der Hoehe: falsches Gruen
        rows, summ, _ = self.report()
        g = summ["groups"]["green"]
        self.assertEqual((g["n"], g["corrected"], g["bad"]), (3, 2, 1))
        self.assertEqual(summ["groups"]["yellow"]["n"], 1)
        self.assertEqual(summ["groups"]["red"]["n"], 1)
        self.assertEqual([r["file"] for r in summ["false_green"]], ["img2.arw"])
        self.assertEqual(summ["weak_factor"], {"edge_score": 1})
        self.assertEqual(dict(summ["symptoms"]), {"Groesse+Position": 1})   # Oberkante 300 px versetzt und Hoehe falsch

    def test_shifted_crop_is_caught_by_strict_check(self):
        # gleiche Groesse, aber 200 px verschoben
        self.session([0.9], corrections={1: [0.1 + 200 / 3000, 0.1, 0.9 + 200 / 3000, 0.9]})
        rows, summ, _ = self.report()
        self.assertFalse(rows[0]["hit"])
        self.assertEqual(rows[0]["symptom"], "Position bei richtiger Groesse")
        self.assertEqual(len(summ["false_green"]), 1)

    def test_same_rule_as_the_web_ui(self):
        # 45 px bei 3000 px langer Kante: ueber der Toleranz von 37.5 px
        s = self.session([0.9], corrections={1: [0.115, 0.1, 0.9, 0.9]})
        rows, _, _ = self.report()
        self.assertFalse(rows[0]["hit"])
        self.assertEqual(rows[0]["hit"], s.public_state()["images"][0]["ref"]["hit"])

    def test_straightened_correction_is_compared_in_original_frame(self):
        s = self.session([0.9])
        s.state["phase"] = "reviewing"
        s.patch_images([1], {"straighten": {"deg": 4.0}})
        s.patch_images([1], {"crop": s.effective_crop(s.image(1))})        # derselbe Rahmen, nur gedreht
        rows, _, _ = self.report()
        self.assertTrue(rows[0]["hit"])

    def test_dedupe_prefers_finished_session(self):
        first = self.session([0.9], phase="applied", corrections={1: [0.1, 0.3, 0.9, 0.9]})
        time.sleep(1.1)                                   # spaetere, aber unfertige Sitzung
        self.session([0.9], phase="reviewing")
        rows, summ, sessions = self.report()
        self.assertEqual(len(sessions), 2)
        self.assertEqual(summ["total"], 1)
        self.assertEqual(rows[0]["session"], first.state["session"])
        self.assertTrue(rows[0]["corrected"])

    def test_group_moves_and_export_gt(self):
        s = self.session([0.9, 0.1], corrections={1: [0.1, 0.3, 0.9, 0.9]})
        s.state["phase"] = "reviewing"
        s.patch_images([2], {"group": "green"})
        s.state["phase"] = "applied"
        s.save()
        rows, summ, _ = self.report()
        self.assertEqual(dict(summ["moves"]), {"red->green": 1})
        out = os.path.join(self.tmp, "gt.json")
        self.assertEqual(self.fr.export_gt(rows, out), 1)
        gt = json.load(open(out))["Film X/img1.arw"]
        self.assertEqual(gt["manual_crop"], {"x": 300, "y": 600, "width": 2400, "height": 1200})
        self.assertEqual(gt["export_size"], [3000, 2000])


class FolderReferenceTest(unittest.TestCase):
    """Ordnermodus als Algorithmus-Test: Referenz-Abweichung, bestaetigte Crops, Rollenfilter."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def session(self, items, reviews_path=None):
        imgs = []
        for i, (conf, manual) in enumerate(items, start=1):
            p = os.path.join(self.tmp, "Film 9", f"i{i}.jpg")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(b"x")
            it = {"id": i, "path": p, "export": p, "export_size": [2000, 3000],
                  "detected": detected(conf, (0.1, 0.1, 0.9, 0.9))}
            if manual:
                it["manual"] = {"crop": manual}
            imgs.append(it)
        job = {"mode": "folder", "images": imgs, "reviews": reviews_path}
        s = sess.Session.create(job, os.path.join(self.tmp, "root"))
        s.mark_analysis_done()
        return s

    def test_reference_deviation_and_summary_by_group(self):
        # detected 0.1..0.9 -> 1600x2400 px; Toleranz bei 3000 px langer Kante = 37.5 px
        s = self.session([
            (0.9, [0.1, 0.1, 0.9, 0.9]),                 # gruen, exakt -> Treffer
            (0.9, [0.1, 0.1, 0.9, 0.7]),                 # gruen, Hoehe 600 px zu klein -> Abweichung
            (0.4, [0.1, 0.1, 0.895, 0.9]),               # gelb, ~10 px -> Treffer
            (0.1, None)])                                # rot, keine Referenz
        pub = {i["id"]: i for i in s.public_state()["images"]}
        self.assertTrue(pub[1]["ref"]["hit"])
        self.assertFalse(pub[2]["ref"]["hit"])
        self.assertEqual(pub[2]["ref"]["bottom"], 600)
        self.assertGreater(pub[2]["ref"]["score"], 1)
        self.assertIsNone(pub[4]["ref"])
        ref = s.public_state()["summary"]["ref"]
        self.assertEqual((ref["n"], ref["hits"]), (3, 2))
        self.assertEqual(ref["by_group"]["green"], {"n": 2, "hits": 1})
        self.assertEqual(ref["by_group"]["yellow"], {"n": 1, "hits": 1})

    def test_right_size_in_wrong_place_is_no_hit(self):
        # Groesse exakt, 100 px (Breite 2000) nach rechts verschoben
        s = self.session([(0.9, [0.15, 0.1, 0.95, 0.9])])
        ref = s.public_state()["images"][0]["ref"]
        self.assertFalse(ref["hit"])
        self.assertEqual((ref["left"], ref["right"], ref["top"], ref["bottom"]), (-100, -100, 0, 0))
        self.assertEqual(s.public_state()["summary"]["ref"]["hits"], 0)

    def test_straightened_reference_is_written_in_original_frame_with_tilt(self):
        rp = os.path.join(self.tmp, "reviews.json")
        s = self.session([(0.9, None)], rp)
        s.patch_images([1], {"straighten": {"deg": 4.0}})
        crop_straight = s.effective_crop(s.image(1))                      # Vorgabe im geraden Bild
        s.patch_images([1], {"crop": crop_straight})
        s.finish()
        rv = json.load(open(rp))["Film 9/i1.jpg"]
        self.assertEqual(rv["tilt_deg"], 4.0)
        self.assertEqual(rv["manual_crop_straight"]["crop"], crop_straight)
        # Rueckrechnung ins Original: Mitte und Groesse des erkannten Crops (0.1..0.9)
        self.assertAlmostEqual(rv["manual_crop"]["x"], 200, delta=4)
        self.assertAlmostEqual(rv["manual_crop"]["width"], 1600, delta=4)
        # ohne Geradestellen: keine Tilt-Felder
        s2 = self.session([(0.9, None)], os.path.join(self.tmp, "r2.json"))
        s2.patch_images([1], {"decision": "accept"})
        s2.finish()
        self.assertNotIn("tilt_deg", json.load(open(os.path.join(self.tmp, "r2.json")))["Film 9/i1.jpg"])

    def test_corrected_detection_is_used_when_straightened(self):
        s = self.session([(0.9, None)])
        s.image(1)["detected"]["skew"] = {"deg": 3.0, "conf": 0.9,
                                          "straight": {"deg": 3.0, "crop": [0.2, 0.2, 0.8, 0.8], "edge": 0.9}}
        s.patch_images([1], {"straighten": {"deg": "auto"}})
        self.assertEqual(s.effective_crop(s.image(1)), [0.2, 0.2, 0.8, 0.8])
        s.patch_images([1], {"straighten": {"deg": 3.5}})                # anderer Winkel: nur umgerechnet
        self.assertNotEqual(s.effective_crop(s.image(1)), [0.2, 0.2, 0.8, 0.8])

    def test_finish_writes_corrections_and_confirmed_crops(self):
        rp = os.path.join(self.tmp, "reviews.json")
        json.dump({"Film 9/i9.jpg": {"manual_crop": {"x": 1, "y": 2, "width": 3, "height": 4}}}, open(rp, "w"))
        s = self.session([(0.9, None), (0.9, None), (0.9, None)], rp)
        s.patch_images([1], {"decision": "accept"})                     # bestaetigt
        s.patch_images([2], {"crop": [0.2, 0.2, 0.8, 0.8]})            # korrigiert
        s.finish()
        rv = json.load(open(rp))
        self.assertEqual(rv["Film 9/i1.jpg"]["manual_crop"], {"x": 200, "y": 300, "width": 1600, "height": 2400})
        self.assertTrue(rv["Film 9/i1.jpg"]["confirmed"])               # aus dem erkannten Crop
        self.assertEqual(rv["Film 9/i2.jpg"]["manual_crop"], {"x": 400, "y": 600, "width": 1200, "height": 1800})
        self.assertNotIn("confirmed", rv["Film 9/i2.jpg"])
        self.assertNotIn("Film 9/i3.jpg", rv)                           # weder geprueft noch korrigiert
        self.assertIn("Film 9/i9.jpg", rv)                              # bestehende Eintraege bleiben

    def test_folder_job_films_filter_and_multiple_review_files(self):
        root = os.path.join(self.tmp, "photos")
        for film in ("Film 1", "Film 33", "Film 34"):
            os.makedirs(os.path.join(root, film))
            for n in ("a.jpg", "b.jpg"):
                open(os.path.join(root, film, n), "wb").write(b"x")
        job = folder_job(root, films=["33", "34"])
        self.assertEqual({i["film"] for i in job["images"]}, {"Film 33", "Film 34"})
        with self.assertRaises(messages.SessionError):
            folder_job(root, films=["99"])
        # zwei Referenzdateien: die erste gewinnt, die zweite ergaenzt
        a, b = os.path.join(self.tmp, "a.json"), os.path.join(self.tmp, "b.json")
        m = lambda x: {"manual_crop": {"x": x, "y": 0, "width": 10, "height": 10}}
        json.dump({"Film 1/a.jpg": m(1)}, open(a, "w"))
        json.dump({"Film 1/a.jpg": m(2), "Film 1/b.jpg": m(3)}, open(b, "w"))
        with unittest.mock.patch("companion.sources.image_size", return_value=[100, 100]):
            job = folder_job(root, reviews=[a, b], films=["1"])
        by = {os.path.basename(i["path"]): i for i in job["images"]}
        self.assertEqual(job["reviews"], a)
        self.assertEqual(by["a.jpg"]["manual"]["crop"][0], 0.01)        # x=1 aus der ersten Datei
        self.assertEqual(by["b.jpg"]["manual"]["crop"][0], 0.03)        # nur in der zweiten


class InstallTest(unittest.TestCase):
    """install.sh legt die Dateien einzeln ins Plugin: eine vergessene und dort startet nichts."""

    @unittest.skipUnless(shutil.which("bash"), "bash fehlt")
    def test_plugin_folder_runs_alone(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        os.makedirs(os.path.join(home, ".config", "darktable", "lua"))
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "XDG_CONFIG_HOME")}
        env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + env["PATH"]    # hat cv2: nichts nachladen
        p = subprocess.run(["bash", os.path.join(ROOT, "install.sh")], env=dict(env, HOME=home),
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        plugin = os.path.join(home, ".config", "darktable", "lua", "contrib", "kader")
        p = subprocess.run([sys.executable, "-c", "import kader, companion.session"], cwd=plugin, env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
