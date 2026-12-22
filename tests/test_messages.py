"""Meldungen des Servers: Schluessel mit Argumenten, die Texte beider Sprachen in static/messages.json.

Ausfuehren:  .venv/bin/python -m unittest tests.test_messages -v
"""
import ast
import glob
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from companion import session as sess                             # noqa: E402
from companion.server import make_server                          # noqa: E402
from tests.test_tui import make_session                           # noqa: E402

COMPANION = os.path.join(ROOT, "companion")
TEXTS = os.path.join(COMPANION, "static", "messages.json")
LANGS = ("en", "de")
PLACEHOLDER = re.compile(r"\{(\d+)\}")
MAKERS = {"msg": 0, "say": 0, "MessageError": 0, "SessionError": 0, "PluginError": 0, "_error": 1}    # Name -> Stelle des Schluessels


def texts():
    with open(TEXTS, encoding="utf-8") as f:
        return json.load(f)


def placeholders(text):
    return {int(i) for i in PLACEHOLDER.findall(text)}


def keys_of(node):
    """"a" oder "a" if x else "b" -> Schluessel; None: kein fester Schluessel."""
    if isinstance(node, ast.IfExp):
        a, b = keys_of(node.body), keys_of(node.orelse)
        return a + b if a and b else None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    return None


def name_of(node):
    return getattr(node, "attr", getattr(node, "id", None))


def call_name(node):
    return name_of(node.func)


def inits_in(tree):
    """super().__init__(...) in Unterklassen von SessionError."""
    subclasses = [c for c in ast.walk(tree)
                  if isinstance(c, ast.ClassDef) and "SessionError" in map(name_of, c.bases)]
    return {n for c in subclasses for n in ast.walk(c) if isinstance(n, ast.Call) and call_name(n) == "__init__"}


def calls():
    """(Ort, Aufruf, Stelle des Schluessels) aller Stellen in companion/, die eine Meldung bilden."""
    for path in glob.glob(os.path.join(COMPANION, "**", "*.py"), recursive=True):
        if os.path.basename(path) == "messages.py":
            continue
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        inits = inits_in(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            pos = 0 if node in inits else MAKERS.get(call_name(node))
            # server._error reicht den Schluessel weiter, das ist keine Stelle mit festem Text
            if pos is None or len(node.args) <= pos or isinstance(node.args[pos], (ast.Name, ast.Subscript)):
                continue
            yield f"{os.path.relpath(path, ROOT)}:{node.lineno}", node, pos


class SourceTest(unittest.TestCase):
    def test_same_keys_and_placeholders_in_both_languages(self):
        t = texts()
        self.assertEqual(sorted(t["en"]), sorted(t["de"]))
        for key, text in t["en"].items():
            self.assertEqual(placeholders(text), placeholders(t["de"][key]), key)

    def test_no_free_text_in_errors(self):
        free = [where for where, node, pos in calls()
                if not all(re.fullmatch(r"[a-z0-9_]+", k) for k in keys_of(node.args[pos]) or [""])]
        self.assertEqual(free, [])

    def test_every_key_has_a_text_with_matching_placeholders(self):
        t = texts()
        for where, node, pos in calls():
            for key in keys_of(node.args[pos]) or []:
                for lang in LANGS:
                    self.assertIn(key, t[lang], f"{where} ({lang})")
                    self.assertEqual(placeholders(t[lang][key]), set(range(len(node.args) - pos - 1)),
                                     f"{where} ({lang}: {key})")

    def test_no_unused_key(self):
        used = {k for _, node, pos in calls() for k in keys_of(node.args[pos]) or []}
        self.assertEqual(sorted(set(texts()["en"]) - used), [])


class TextTest(unittest.TestCase):
    def test_key_with_arguments(self):
        from companion import messages
        m = messages.msg("err_unknown_image", "7")
        self.assertEqual(m, {"key": "err_unknown_image", "args": ["7"]})
        self.assertEqual(messages.text(m, "en"), "Unknown picture 7")
        self.assertEqual(messages.text(m, "de"), "Bild 7 unbekannt")

    def test_nested_message_and_list(self):
        from companion import messages
        nested = messages.msg("err_export", messages.msg("err_dt_missing"))
        self.assertEqual(messages.text(nested, "en"), "Export: darktable-cli not found")
        notes = [messages.msg("note_crop_removed"), messages.msg("note_imported")]
        self.assertEqual(messages.text(notes, "en"), "Crop removed; already imported in darktable")
        sentences = [messages.msg("sum_xmp_import"), messages.msg("note_unchanged")]
        self.assertNotIn(".;", messages.text(sentences, "en"))

    def test_old_plain_strings_stay(self):
        from companion import messages
        for old in ("Datei {0} kaputt", ["a.", "b"]):
            self.assertIn("kaputt" if isinstance(old, str) else "a. b", messages.text(old, "en"))
        self.assertEqual(messages.text(None, "en"), "")

    def test_error_is_german_as_string(self):
        e = sess.SessionError("err_locked_state", status=409, phase="locked")
        self.assertEqual((str(e), e.status, e.extra), ("Sitzung ist gesperrt", 409, {"phase": "locked"}))


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.s = make_session(self.tmp)

    def test_target_report_carries_keys(self):
        self.s.finish()
        self.s.reopen()
        self.s.finish()
        res = sess.read_json(self.s.path("result.json"))
        self.assertEqual(res["images"]["1"]["message"], {"key": "note_unchanged", "args": []})

    def test_failed_apply_carries_a_key(self):
        err = sess.SessionError("err_no_export")
        with unittest.mock.patch("companion.targets.copies.CopiesTarget.apply", side_effect=err):
            self.s.finish()
        self.assertEqual(sess.read_json(self.s.path("result.json"))["message"]["key"], "err_no_export")

    def test_old_session_with_strings_is_shown_unchanged(self):
        self.s.state["images"]["1"].update(status="error", error="kein Rahmen erkannt",
                                           proposal={"error": "Export: kaputt"})
        img = self.s.public_state()["images"][0]
        self.assertEqual((img["error"], img["proposal"]["error"]), ("kein Rahmen erkannt", "Export: kaputt"))

    def test_detection_error_is_not_turned_into_text(self):
        from companion import messages
        self.s.apply_detection({"1": {"error": messages.msg("err_no_result")}})
        self.assertEqual(self.s.image(1)["error"], {"key": "err_no_result", "args": []})
        self.s.set_proposals({"1": {}})
        self.assertEqual(self.s.image(1)["proposal"]["error"]["key"], "err_no_frame")

    def test_unreadable_picture_with_an_own_aspect_ratio(self):
        from companion.detect import Analyzer
        img = self.s.image(1)
        with open(img["path"], "wb") as f:
            f.write(b"kaputt")
        Analyzer(self.s)._redetect([1], {"aspect_ratio": 1.5})
        self.assertEqual(self.s.image(1)["proposal"]["error"], {"key": "err_unreadable", "args": []})


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.app = make_server(make_session(self.tmp))
        threading.Thread(target=self.app.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.app.httpd.server_close)
        self.addCleanup(self.app.httpd.shutdown)

    def call(self, method, path, body=None, token=True):
        req = urllib.request.Request(f"http://127.0.0.1:{self.app.port}{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode())
        if token:
            req.add_header("X-Token", self.app.token)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_error_answer_has_key(self):
        status, data = self.call("POST", "/api/redetect", {"ids": []})
        self.assertEqual((status, data["key"], data["args"]), (400, "err_nothing_selected", []))
        self.assertEqual(data["error"], "Keine Bilder ausgewählt")

    def test_errors_without_ui_have_keys(self):
        self.assertEqual(self.call("GET", "/api/session", token=False)[1]["key"], "err_token")
        self.assertEqual(self.call("GET", "/api/nothing")[1]["key"], "err_route")

    def test_internal_error_has_key(self):
        with unittest.mock.patch.object(self.app.session, "build_plan", side_effect=RuntimeError("x")):
            status, data = self.call("GET", "/api/summary")
        self.assertEqual((status, data["key"]), (500, "err_internal"))

    def test_texts_are_served_to_the_browser(self):
        self.assertEqual(self.call("GET", "/static/messages.json", token=False)[1], texts())


if __name__ == "__main__":
    unittest.main()
