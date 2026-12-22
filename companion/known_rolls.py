"""Rahmengroessen fertig gepruefter Rollen merken und neuen Rollen derselben Kamera als Vorwissen geben.

    "Fertig"   remember() ── eine Zeile je Rolle ──► known_rolls.json (neben den Einstellungen)
    Analyse    suggest()  ◄── die letzten Rollen mit gleicher Kamera, Bildgroesse und gleichem Format

Eine Groesse ist ein Anteil der langen Bildkante. Sie haengt am Abstand der Kamera zum Film; darum gilt das Vorwissen
nur, wenn sich die letzten Rollen einig sind. Weder Bildnamen noch Ordner werden gespeichert.
"""
import hashlib
import os
import statistics
import sys

from PIL import Image

from .files import atomic_write_json, config_dir, now_iso, read_json
from .straight import straight_size

MIN_PICTURES = 3            # so viele zugeschnittene Bilder braucht eine Rolle, um gemerkt zu werden
MAX_SPREAD = 0.03           # so weit duerfen Groessen auseinanderliegen: Bilder einer Rolle, Rollen einer Kamera
MIN_ROLLS = 2               # so viele Rollen muessen sich einig sein
RECENT = 5                  # aeltere Rollen zaehlen nicht mehr: der Aufbau kann sich geaendert haben
KEEP = 200                  # Zeilen in der Datei
EXIF_MAKE, EXIF_MODEL = 0x010F, 0x0110


def path():
    return os.path.join(config_dir(), "known_rolls.json")


def remember(session):
    """Merkt die Rollen der Sitzung; ein zweites "Fertig" ersetzt ihre Zeilen."""
    fresh = {}
    for film, images in _by_film(session).items():
        size = _roll_size([_crop_size(session, img) for img in images if session.will_apply(img)])
        kind = _kind(session, images[0])
        if size and kind:
            key = hashlib.sha256(f"{session.state['session']}/{film}".encode()).hexdigest()[:16]
            fresh[key] = {"roll": key, **kind, "long": size[0], "short": size[1], "at": now_iso()}
    if not fresh:
        return
    known = [k for k in _load() if k["roll"] not in fresh] + list(fresh.values())
    try:
        os.makedirs(os.path.dirname(path()), exist_ok=True)
        atomic_write_json(path(), known[-KEEP:])
    except OSError as e:        # ohne Vorwissen geht es auch: "Fertig" darf daran nicht scheitern
        print(f"WARN: {path()}: {e}", file=sys.stderr, flush=True)


def suggest(session, images, fmt):
    """Vorwissen fuer eine Rolle: (lange, kurze Rahmenkante als Anteil der langen Bildkante) oder None."""
    kind = _kind(session, images[0], fmt)
    if not kind:
        return None
    same = [(k["long"], k["short"]) for k in _load() if all(k.get(name) == value for name, value in kind.items())]
    return _roll_size(same[-RECENT:], MIN_ROLLS)


def _load():
    known = read_json(path(), [])
    return known if isinstance(known, list) else []


def _by_film(session):
    films = {}
    for img in session.state["images"].values():
        films.setdefault(img["film"], []).append(img)
    return films


def _kind(session, img, fmt=None):
    """Was gleich sein muss, damit eine Groesse uebertragbar ist; None ohne Kamera in den Bilddaten."""
    export, size = session.export_path(img), img.get("export_size")
    try:
        with Image.open(export) as im:
            exif = im.getexif()
            size = size or im.size
    except (OSError, AttributeError):       # kein Export oder kein lesbares Bild
        return None
    camera = " ".join(str(exif.get(tag, "")).strip("\0 ") for tag in (EXIF_MAKE, EXIF_MODEL)).strip()
    if not camera:
        return None
    return {"camera": camera, "image": sorted(size), "format": fmt or session.state["settings"]["format"]}


def _crop_size(session, img):
    """(lange, kurze Kante) des Crops als Anteil der langen Bildkante."""
    size, crop = img["export_size"], session.effective_crop(img)
    w, h = straight_size(size, session.straight_deg(img) or 0.0)
    sides = sorted(((crop[2] - crop[0]) * w / max(size), (crop[3] - crop[1]) * h / max(size)))
    return sides[1], sides[0]


def _roll_size(sizes, least=MIN_PICTURES):
    """Median, wenn genug Groessen da sind und sie eng beieinander liegen; sonst None."""
    if len(sizes) < least:
        return None
    middle = [statistics.median(side) for side in zip(*sizes)]
    close = [s for s in sizes if all(abs(v - m) <= MAX_SPREAD * m for v, m in zip(s, middle))]
    if len(close) * 2 <= len(sizes) or len(close) < least:
        return None
    return tuple(round(m, 5) for m in middle)
