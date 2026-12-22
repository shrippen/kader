"""Sitzungen einer aelteren Version anpassen, bevor der Server sie wieder oeffnet.

    1 -> 2   xmp und rawtherapee uebernehmen den Winkel. Aeltere Versionen liessen ihn weg, merkten ihn sich aber
             als geschrieben, und entwickelten RAWs mit dem Winkel, der im RawTherapee-Profil stand.
             Crops fuer darktable standen in einem Format, das darktable bis 5.2 falsch liest.
             Gemerkt wurde nur das letzte "Fertig", nicht je Ziel.
"""
import os

from . import applied, pp3
from .converters import RAWTHERAPEE
from .export import is_raw
from .session import REOPENABLE, STATE_VERSION

LEFT_ANGLE_OUT = ("xmp", "rawtherapee")
WROTE_WRONG = (*LEFT_ANGLE_OUT, "darktable", "darktable_xmp")
IDENTITY = {"id", "path", "filename", "film", "fingerprint"}         # was von einem Bild bleibt


def upgrade(session):
    """Aufrufer haelt die Sitzungssperre."""
    if session.state.get("v", 1) >= STATE_VERSION:
        return
    _write_again(session)
    if session.converter_name == RAWTHERAPEE:
        _detect_again(session)
    session.state["v"] = STATE_VERSION
    session.save()


def _write_again(session):
    """Das naechste "Fertig" schreibt alle Bilder neu, wo die Datei falsch ist oder sein kann."""
    record = applied.load(session.dir)
    if not record["images"]:
        return
    for name in WROTE_WRONG:
        angle = {"angle": None} if name in LEFT_ANGLE_OUT else {}       # dort steht hoechstens der Winkel des Nutzers
        record["targets"][name] = {iid: {**entry, **angle, "outdated": True} for iid, entry in record["images"].items()}
    if session.target_name not in WROTE_WRONG:
        record["targets"][session.target_name] = record["images"]
    applied.save(session.dir, record)


def _detect_again(session):
    """Der alte Export ist gedreht oder vergroessert, wie es das Profil verlangte. Ein darauf gemessener
    Crop passt nicht zum Profil, das "Fertig" schreibt: neu entwickeln und erkennen, auch Korrekturen von Hand."""
    turned = [img for img in session.state["images"].values() if img.get("export") and _turned_or_enlarged(img["path"])]
    if not turned:
        return
    if session.phase in REOPENABLE:
        session.reopen()
    for img in turned:
        export = session.export_path(img)
        if os.path.exists(export):
            os.remove(export)               # sonst gaelte er als aktuell
        for key in set(img) - IDENTITY:
            img[key] = None
    session.retry([img["id"] for img in turned])


def _turned_or_enlarged(path):
    side = pp3.sidecar_path(path)
    if not is_raw(path) or not os.path.exists(side):
        return False
    with open(side, encoding="utf-8", errors="replace") as f:
        return pp3.changes_frame(f.read())
