"""Sitzungen einer aelteren Version anpassen, bevor der Server sie wieder oeffnet.

    1 -> 2   xmp und rawtherapee uebernehmen den Winkel. Aeltere Versionen liessen ihn weg, merkten ihn sich aber
             als geschrieben, und entwickelten RAWs mit dem Winkel, der im RawTherapee-Profil stand.
"""
import os

from . import pp3
from .converters import RAWTHERAPEE
from .export import is_raw
from .session import STATE_VERSION, atomic_write_json, read_json

LEFT_ANGLE_OUT = ("xmp", "rawtherapee")


def upgrade(session):
    """Aufrufer haelt die Sitzungssperre."""
    if session.state.get("v", 1) >= STATE_VERSION:
        return
    _forget_angles(session)
    if session.converter_name == RAWTHERAPEE:
        _note_export_angles(session)
    session.state["v"] = STATE_VERSION
    session.save()


def _forget_angles(session):
    """Der gemerkte Winkel steht in keinem Sidecar: das naechste "Fertig" schreibt ihn."""
    applied = read_json(session.path("applied.json"), {}) or {}
    if applied.get("target") not in LEFT_ANGLE_OUT:
        return
    for entry in applied.get("images", {}).values():
        entry["angle"] = None
    atomic_write_json(session.path("applied.json"), applied)


def _note_export_angles(session):
    """Um wie viel Grad der vorhandene Export schon gedreht ist (gemessen wurde auf ihm)."""
    for img in session.state["images"].values():
        side = pp3.sidecar_path(img["path"])
        if not img.get("export") or not is_raw(img["path"]) or not os.path.exists(side):
            continue
        with open(side, encoding="utf-8", errors="replace") as f:
            deg = pp3.get_value(f.read(), "Rotation", "Degree")
        img["export_deg"] = float(deg or 0.0)
