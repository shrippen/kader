"""Meldungen fuer die Oberflaechen: Schluessel mit Argumenten, die Texte beider Sprachen in static/messages.json.

    msg("err_unknown_image", "7")  ->  {"key": "err_unknown_image", "args": ["7"]}
            │                              ├── Browser (static/i18n.js): beide Sprachen als Elementpaar
            │                              └── text(..., "de"): Klartext fuer Protokoll und Kommandozeile
    static/messages.json: {"en": {"err_unknown_image": "Unknown picture {0}"}, "de": {...}}

Ein Argument ist ein String, ein Begriff {"t": name} (Text term_<name>) oder selbst eine Meldung. Statt einer
Meldung kann eine Liste stehen (mehrere Hinweise). Fertige Strings (alte Sitzungen, kader.lua) bleiben, wie sie sind.
"""
import json
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "messages.json")
with open(PATH, encoding="utf-8") as _f:
    TEXTS = json.load(_f)


def msg(key, *args):
    return {"key": key, "args": list(args)}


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


def of(exc):
    """Meldung eines Fehlers; Fremdfehler (OSError, ...) als ihr eigener Text."""
    return exc.message if isinstance(exc, MessageError) else str(exc)
