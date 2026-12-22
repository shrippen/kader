"""Meldungen und Texte der Oberflaechen: Schluessel mit Argumenten, die Texte beider Sprachen in static/messages.json.

    msg("err_unknown_image", "7")  ->  {"key": "err_unknown_image", "args": ["7"]}
            │                              ├── Browser (static/i18n.js): beide Sprachen als Elementpaar
            │                              └── text(..., "de"): Klartext fuer Protokoll und Kommandozeile
    static/messages.json: {"en": {"err_unknown_image": "Unknown picture {0}"}, "de": {...}}

Ein Argument ist ein String, ein Begriff {"t": name} (Text term_<name>) oder selbst eine Meldung. Statt einer
Meldung kann eine Liste stehen (mehrere Hinweise). Fertige Strings (alte Sitzungen, kader.lua) bleiben, wie sie sind.
"""
import json
import os
import sys

LANG_ENV = "KADER_LANG"
LOCALE_VARS = ("LC_ALL", "LC_MESSAGES", "LANG")     # die erste gesetzte entscheidet
WIN_GERMAN = 0x07                                    # primaere Sprache einer Windows-LANGID
WIN_PRIMARY_MASK = 0x3FF

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "messages.json")
with open(PATH, encoding="utf-8") as _f:
    TEXTS = json.load(_f)


def msg(key, *args):
    return {"key": key, "args": list(args)}


def ui_lang():
    """Sprache von Startfenster, Terminal-Anzeige und Dialogen: KADER_LANG (de | en), sonst Deutsch auf deutschem
    System und Englisch ueberall sonst."""
    wanted = os.environ.get(LANG_ENV, "").lower()
    if wanted in TEXTS:
        return wanted
    return "de" if _system_german() else "en"


def _system_german():
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & WIN_PRIMARY_MASK == WIN_GERMAN
    name = next((os.environ[v] for v in LOCALE_VARS if os.environ.get(v)), "")
    return name.lower().startswith("de")


def show(message):
    """Meldung in der Sprache der Oberflaeche."""
    return text(message, ui_lang())


def say(key, *args):
    return show(msg(key, *args))


def text(message, lang):
    """Klartext einer Meldung in ``lang`` (de | en)."""
    if isinstance(message, list):
        return _join([text(m, lang) for m in message])
    if not isinstance(message, dict):
        return "" if message is None else str(message)
    if "t" in message:
        return TEXTS[lang].get("term_" + message["t"], message["t"])

    key, args = message["key"], [text(a, lang) for a in message.get("args", [])]
    template = TEXTS[lang].get(key)
    return " ".join([key, *args]) if template is None else template.format(*args)


def _join(parts):
    """Hinweise mit "; " verbinden, ganze Saetze (enden mit Punkt) nur mit Leerzeichen."""
    out = ""
    for part in parts:
        sep = " " if out.endswith(".") else "; "
        out += (sep if out else "") + part
    return out


class MessageError(Exception):
    """Fehler mit Meldung; ``str(e)`` ist der deutsche Klartext."""

    def __init__(self, key, *args):
        self.message = msg(key, *args)
        super().__init__(text(self.message, "de"))


class SessionError(MessageError):
    """Fachlicher Fehler mit HTTP-Status (409 gesperrt, 400 ungueltig, 404)."""

    def __init__(self, key, *args, status=400, **extra):
        super().__init__(key, *args)
        self.status = status
        self.extra = extra


def of(exc):
    """Meldung eines Fehlers; Fremdfehler (OSError, ...) als ihr eigener Text."""
    return exc.message if isinstance(exc, MessageError) else str(exc)
