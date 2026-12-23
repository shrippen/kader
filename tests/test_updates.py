"""Tests des Update-Hinweises (companion/updates.py): Abstand, Abschalten, Fehlerfall. Ohne Netz.

Ausfuehren:  .venv/bin/python -m unittest discover -s tests -v
"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import unittest.mock
from http.client import BadStatusLine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from companion import updates, window                   # noqa: E402

NEWER = {"version": "99.1.0", "url": "https://example.com/v99"}


def answer(project=NEWER, fmt=1):
    return json.dumps({"format": fmt, "projects": {"kader": project}}).encode()


class UpdatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {"XDG_CONFIG_HOME": self.tmp, "APPDATA": self.tmp}
        self.patch(unittest.mock.patch.dict(os.environ, env))
        os.environ.pop(updates.ENV, None)
        self.now = 1_000_000.0
        self.patch(unittest.mock.patch("companion.updates.time.time", lambda: self.now))
        self.reply = answer()
        self.net = self.patch(unittest.mock.patch("companion.updates.urllib.request.urlopen", side_effect=self.open))

    def patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def open(self, *_args, **_kw):
        if isinstance(self.reply, Exception):
            raise self.reply
        return io.BytesIO(self.reply)

    def hint(self, reply=None):
        """Hinweis bei frischem Zustand und dieser Antwort."""
        self.reply = reply if reply is not None else self.reply
        self.now += 2 * updates.INTERVAL_S
        return updates.check()["hint"]

    def test_on_until_switched_off(self):
        self.assertEqual(updates.check(), {"allowed": True, "enabled": True, "hint": NEWER})
        self.net.reset_mock()
        updates.set_enabled(False)
        self.now += 2 * updates.INTERVAL_S
        self.assertEqual(updates.check(), {"allowed": True, "enabled": False, "hint": None})
        self.net.assert_not_called()

    def test_hint_and_plain_request(self):
        updates.set_enabled(True)
        self.assertEqual(updates.check()["hint"], NEWER)
        self.assertEqual(self.net.call_count, 1)
        request = self.net.call_args.args[0]
        self.assertEqual(request.full_url, "https://shrippen.github.io/versions.json")
        self.assertEqual(request.headers, {"User-agent": "Kader"})
        self.assertIsNone(request.data)

    def test_once_a_day(self):
        updates.set_enabled(True)
        for _ in range(3):
            self.assertEqual(updates.check()["hint"], NEWER)
        self.now += updates.INTERVAL_S - 1
        updates.check()
        self.assertEqual(self.net.call_count, 1)
        self.now += 1
        updates.check()
        self.assertEqual(self.net.call_count, 2)

    def test_failure_is_silent_and_counts_as_the_request_of_the_day(self):
        updates.set_enabled(True)
        for error in (OSError("kein Netz"), b"<html>", b"[]", answer(fmt=2), b'{"format": 1, "projects": {}}',
                      BadStatusLine("kein HTTP"), b"[" * 100_000,
                      answer({**NEWER, "version": "9" * 5000}), answer({**NEWER, "url": "https://\ud800"})):
            self.assertIsNone(self.hint(error))
        count = self.net.call_count
        updates.check()
        self.assertEqual(self.net.call_count, count)

    def test_a_failure_keeps_the_known_hint(self):
        updates.set_enabled(True)
        updates.check()
        self.assertEqual(self.hint(OSError("kein Netz")), NEWER)

    def test_only_newer_versions_and_https(self):
        updates.set_enabled(True)
        for version in (updates.__version__, updates.__version__ + ".0", "0.0.9", "neu", "99 <b>", "99-<b>", 99, ""):
            self.assertIsNone(self.hint(answer({**NEWER, "version": version})), version)
        for url in ("http://example.com", "javascript:alert(1)", None):
            self.assertIsNone(self.hint(answer({**NEWER, "url": url})), url)

    def test_versions_compare_as_numbers(self):
        self.assertGreater(updates._parts("0.10.0"), updates._parts("0.9.3"))
        self.assertEqual(updates._parts("1.2-rc1"), updates._parts("1.2.0+5"))

    def test_switched_off_asks_nothing_and_shows_nothing(self):
        updates.set_enabled(True)
        updates.check()
        updates.set_enabled(False)
        self.assertIsNone(self.hint())
        self.assertEqual(self.net.call_count, 1)

    def test_environment_switches_off(self):
        updates.set_enabled(True)
        with unittest.mock.patch.dict(os.environ, {updates.ENV: "0"}):
            self.assertEqual(updates.check(), {"allowed": False, "enabled": False, "hint": None})
        self.net.assert_not_called()

    def test_hidden_until_the_next_version(self):
        updates.set_enabled(True)
        updates.check()
        updates.hide("99.1.0")
        self.assertIsNone(self.hint())
        self.assertEqual(self.hint(answer({**NEWER, "version": "99.2.0"}))["version"], "99.2.0")

    def test_switched_off_while_waiting_stays_off(self):
        updates.set_enabled(True)

        def other_kader(*_args, **_kw):
            updates._save({**updates._load(), "enabled": False})
            return io.BytesIO(self.reply)

        self.net.side_effect = other_kader
        self.assertEqual(updates.check(), {"allowed": True, "enabled": False, "hint": None})
        self.assertFalse(updates._load()["enabled"])

    def test_certificates_of_the_system_without_the_built_in_path(self):
        found = next((p for p in updates.CA_FILES if os.path.exists(p)), None)
        if not found:
            self.skipTest("keine Zertifikate an den ueblichen Orten")
        nowhere = {"SSL_CERT_FILE": self.tmp + "/fehlt", "SSL_CERT_DIR": self.tmp}
        with unittest.mock.patch.dict(os.environ, nowhere):
            self.assertGreater(updates._context().cert_store_stats()["x509_ca"], 0)

    def test_last_click_in_the_start_window_counts(self):
        """Die Klicks warten auf eine langsame Antwort und duerfen sich dabei nicht ueberholen."""
        w = window.Window.__new__(window.Window)            # ohne Tk
        w.update, w.update_changes, w.update_lock = None, [], threading.Lock()
        started = []
        with unittest.mock.patch.object(window.threading, "Thread",
                                        lambda target, daemon: started.append(target) or unittest.mock.Mock()):
            for on in (True, False):
                w.ask_update(lambda on=on: updates.set_enabled(on))
        for ask in reversed(started):                       # der zweite Thread kommt zuerst dran
            ask()
        self.assertFalse(w.update["enabled"])

    def test_no_request_if_it_cannot_be_remembered(self):
        with unittest.mock.patch.object(updates, "atomic_write_json", side_effect=PermissionError("voll")):
            self.assertIsNone(updates.check()["hint"])
        self.net.assert_not_called()


if __name__ == "__main__":
    unittest.main()
