"""Startfenster, Terminal-Anzeige und Dialoge auf Deutsch und Englisch (Sprache: messages.ui_lang).

Ausfuehren:  .venv/bin/python -m unittest tests.test_languages -v
"""
import contextlib
import glob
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

from companion import converters, dtplugin, launcher, messages, tui, window   # noqa: E402
from companion.server import make_server                          # noqa: E402
from tests.test_tui import make_session, needs_rich               # noqa: E402

LOCALE_VARS = ("KADER_LANG", "LC_ALL", "LC_MESSAGES", "LANG")
ENGLISH_WORDS = ("green", "yellow", "total")


def env(**values):
    """Nur diese Sprachvariablen, alle anderen aus LOCALE_VARS sind weg."""
    base = {k: v for k, v in os.environ.items() if k not in LOCALE_VARS}
    return unittest.mock.patch.dict(os.environ, {**base, **values}, clear=True)


def has_display():
    try:
        import tkinter
        tkinter.Tk().destroy()
    except Exception:           # noqa: BLE001 - kein tkinter oder kein Display
        return False
    return True


class UiLangTest(unittest.TestCase):
    def lang(self, **values):
        with env(**values), unittest.mock.patch.object(sys, "platform", "linux"):
            return messages.ui_lang()

    def test_system_language(self):
        self.assertEqual(self.lang(LANG="de_DE.UTF-8"), "de")
        self.assertEqual(self.lang(LANG="de_AT"), "de")
        for other in ("en_US.UTF-8", "fr_FR.UTF-8", "C", ""):
            self.assertEqual(self.lang(LANG=other), "en", other)
        self.assertEqual(self.lang(), "en")

    def test_locale_order(self):
        self.assertEqual(self.lang(LANG="de_DE", LC_MESSAGES="en_US"), "en")
        self.assertEqual(self.lang(LANG="en_US", LC_MESSAGES="de_DE"), "de")
        self.assertEqual(self.lang(LC_MESSAGES="de_DE", LC_ALL="en_US"), "en")

    def test_kader_lang_wins(self):
        self.assertEqual(self.lang(KADER_LANG="en", LANG="de_DE"), "en")
        self.assertEqual(self.lang(KADER_LANG="DE", LANG="en_US"), "de")
        self.assertEqual(self.lang(KADER_LANG="fr", LANG="de_DE"), "de")     # unbekannt: wie ohne

    def test_windows_primary_language(self):
        for langid, want in ((0x0407, "de"), (0x0C07, "de"), (0x0409, "en"), (0x040C, "en")):
            windll = unittest.mock.Mock()
            windll.kernel32.GetUserDefaultUILanguage.return_value = langid
            with env(LANG="de_DE" if want == "en" else "en_US"), \
                    unittest.mock.patch.object(sys, "platform", "win32"), \
                    unittest.mock.patch("ctypes.windll", windll, create=True):
                self.assertEqual(messages.ui_lang(), want, hex(langid))


class WindowTextTest(unittest.TestCase):
    """Was das Fenster je Zustand schreibt, ohne Tk."""

    READY = {"mode": "ready", "green": 2, "yellow": 1, "red": 0, "total": 3}
    DONE = {"mode": "done", "ok": 2, "skipped": 1, "error": 0, "total": 3, "message": messages.msg("sum_pp3")}

    def view(self, lang, fn, snap):
        with env(KADER_LANG=lang):
            return fn(snap)

    def test_ready_in_both_languages(self):
        badge, facts, hint = self.view("de", window.ready_view, self.READY)
        self.assertEqual((badge, [f[1] for f in facts]), ("Bereit", ["grün", "gelb", "rot", "gesamt"]))
        self.assertEqual(hint, "1 Bild braucht einen Blick im Browser.")
        badge, facts, hint = self.view("en", window.ready_view, self.READY)
        self.assertEqual((badge, [f[1] for f in facts]), ("Ready", ["green", "yellow", "red", "total"]))
        self.assertEqual(hint, "1 picture needs a look in the browser.")

    def test_plural(self):
        snap = dict(self.READY, red=1)
        self.assertEqual(self.view("de", window.ready_view, snap)[2], "2 Bilder brauchen einen Blick im Browser.")
        self.assertEqual(self.view("en", window.ready_view, snap)[2], "2 pictures need a look in the browser.")

    def test_analysis_line(self):
        snap = {"stage": "export", "images_done": 1, "total": 1}
        self.assertEqual(self.view("de", window.analysis_view, snap), ("RAW-Entwicklung · 1 von 1", "1 Bild"))
        self.assertEqual(self.view("en", window.analysis_view, snap), ("RAW development · 1 of 1", "1 picture"))

    def test_result_with_message_of_the_target(self):
        badge, facts, hint = self.view("en", window.result_view, self.DONE)
        self.assertEqual((badge, facts[0][1]), ("Done", "written"))
        self.assertIn("next to the pictures", hint)
        self.assertIn("neben den Bildern", self.view("de", window.result_view, self.DONE)[2])


class DialogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_plugin_error_follows_the_language(self):
        shown = []
        for lang, want in (("de", "Das Plugin wurde nicht installiert"), ("en", "The plug-in was not installed")):
            with env(KADER_LANG=lang), \
                    unittest.mock.patch.object(launcher, "should_offer_plugin", return_value=True), \
                    unittest.mock.patch.object(launcher, "_ask_plugin", return_value="install"), \
                    unittest.mock.patch.object(dtplugin, "app_command", return_value=None), \
                    unittest.mock.patch.object(launcher, "_message", lambda *a, **k: shown.append(a[1])):
                launcher._offer_plugin()
            self.assertIn(want, shown[-1])
        self.assertIn("with Python", shown[-1])

    def test_exit_code_dialog(self):
        shown = []
        with env(KADER_LANG="en"), unittest.mock.patch.object(launcher, "_error", shown.append), \
                unittest.mock.patch("companion.__main__.main", return_value=3):
            launcher.main([ROOT])
        self.assertEqual(shown, ["Kader ended with code 3."])

    def failed_start(self, *patches):
        """Doppelklick-Weg auf englischem System; liefert, was der Fehlerdialog zeigt."""
        shown = []
        patches += (env(KADER_LANG="en"),
                    unittest.mock.patch.object(launcher, "_error", shown.append),
                    unittest.mock.patch.object(launcher, "_refresh_plugin"),
                    unittest.mock.patch("companion.window.unavailable_reason", return_value=None),
                    unittest.mock.patch("companion.session.DEFAULT_ROOT", self.folder("root")))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            launcher.main([self.folder("roll")])
        return shown

    def folder(self, name):
        path = os.path.join(self.tmp, name)
        os.makedirs(path, exist_ok=True)
        return path

    def test_dialog_folder_without_pictures(self):
        self.assertEqual(self.failed_start(), [f"Error: No pictures in {self.folder('roll')}"])

    def test_dialog_without_raw_converter(self):
        with open(os.path.join(self.folder("roll"), "a.nef"), "wb"):
            pass
        none = unittest.mock.patch("companion.converters.available", return_value=dict.fromkeys(converters.NAMES, False))
        shown = self.failed_start(none)
        self.assertRegex(shown[0], "^Error: No RAW converter .*pip install rawpy")

    def test_dialog_server_cannot_listen(self):
        from PIL import Image
        Image.new("RGB", (60, 40)).save(os.path.join(self.folder("roll"), "a.jpg"))
        busy = unittest.mock.patch("companion.__main__.make_server", side_effect=OSError("in use"))
        lock = unittest.mock.patch("companion.__main__.acquire_lock", return_value=object())
        shown = self.failed_start(busy, lock)
        self.assertEqual(shown, ["Error: The server cannot listen on 127.0.0.1:auto: in use"])


class Fronts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.s = make_session(self.tmp)
        self.app = make_server(self.s)
        self.addCleanup(self.app.httpd.server_close)


@needs_rich
class TerminalTest(Fronts):
    def text(self, lang):
        from rich.console import Console
        con = Console(record=True, width=100, color_system=None, file=io.StringIO())
        with env(KADER_LANG=lang):
            con.print(tui._renderable(self.app))
        return con.export_text()

    def test_both_languages(self):
        de, en = self.text("de"), self.text("en")
        for word in ("Prüfen", "Ziel: copies", "1 grün", "Bereit.", "In einem Browser öffnen", "Server beenden"):
            self.assertIn(word, de)
        for word in ("Reviewing", "Target: copies", "1 green", "Ready.", "Open in a browser", "Stop server"):
            self.assertIn(word, en)
        for word in ENGLISH_WORDS:
            self.assertNotIn(word, de)

    def test_result_and_progress(self):
        self.app.analyzer.progress.update(busy=True, stage="skew", done=1, total=4)
        self.assertIn("Tilt: 1/4", self.text("en"))
        self.assertIn("Schräglage: 1/4", self.text("de"))
        self.app.analyzer.progress.update(busy=False)
        self.s.finish()
        self.assertIn("OK: 1  Skipped: 0  Errors: 0", self.text("en"))
        self.assertIn("OK: 1  Übersprungen: 0  Fehler: 0", self.text("de"))


@unittest.skipUnless(has_display(), "kein tkinter oder Display")
class WindowTest(Fronts):
    def labels(self, widget):
        own = [widget.cget("text")] if "text" in widget.keys() else []
        return own + [t for child in widget.winfo_children() for t in self.labels(child)]

    def test_both_languages(self):
        for lang, words in (("de", ("Beenden", "Im Browser öffnen", "GRÜN", "Bereit".upper())),
                            ("en", ("Quit", "Open in browser", "GREEN", "Ready".upper()))):
            with env(KADER_LANG=lang):
                w = window.Window(self.app)
                self.addCleanup(w.root.destroy)
                w.show(window.snapshot(self.app))
                shown = self.labels(w.root)
            for word in words:
                self.assertIn(word, shown, lang)


class ColourTest(unittest.TestCase):
    def test_dialogs_use_only_colours_that_exist(self):
        """Ein fehlender Name bricht den Dialog ab, und _offer_plugin verschluckt den Fehler: seit 0.4.0 erschien er nicht."""
        used = set()
        for path in glob.glob(os.path.join(ROOT, "companion", "*.py")):
            with open(path, encoding="utf-8") as f:
                used |= set(re.findall(r'\bCOL\["(\w+)"\]', f.read()))
        self.assertEqual(sorted(used - set(window.COL)), [])


if __name__ == "__main__":
    unittest.main()
