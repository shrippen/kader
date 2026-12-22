"""Rahmengroessen fertig gepruefter Kleinbild-Rollen merken und neuen Rollen derselben Kamera als Vorwissen geben.

    "Fertig"   remember() ── eine Zeile je Rolle ──► known_rolls.json (neben den Einstellungen)
    Analyse    suggest()  ◄── die letzten Rollen mit gleicher Kamera und Bildgroesse

Eine Groesse ist ein Anteil der langen Bildkante. Sie haengt am Abstand der Kamera zum Film; darum gilt das Vorwissen
nur, solange die letzte Rolle dazu passt. Weder Bildnamen noch Ordner werden gespeichert. Es hilft nur: kein Fehler
hier darf "Fertig" oder die Analyse aufhalten.
"""
import hashlib
import os
import statistics
import sys

from PIL import Image

from .files import atomic_write_json, config_dir, now_iso, read_json
from .straight import straight_size

FORMAT = "35mm"             # nur die Rahmenkanten-Erkennung nutzt das Vorwissen
MIN_PICTURES = 3            # so viele zugeschnittene Bilder braucht eine Rolle, um gemerkt zu werden
MAX_SPREAD = 0.03           # so weit duerfen Groessen auseinanderliegen: Bilder einer Rolle, Rollen einer Kamera
MIN_ROLLS = 2               # so viele Rollen muessen sich einig sein
RECENT = 5                  # aeltere Rollen zaehlen nicht mehr
KEEP = 200                  # Zeilen in der Datei
FIELDS = {"roll", "camera", "image", "long", "short"}
EXIF_MAKE, EXIF_MODEL = 0x010F, 0x0110


def path():
    return os.path.join(config_dir(), "known_rolls.json")


def remember(session):
    """Merkt die Rollen der Sitzung. Ein zweites "Fertig" ersetzt oder entfernt ihre Zeilen."""
    try:
        if session.state["settings"]["format"] == FORMAT:
            _remember(session)
    except Exception as e:          # noqa: BLE001 - siehe oben
        _warn(e)


def suggest(session, images):
    """Vorwissen fuer eine Rolle: (lange, kurze Rahmenkante als Anteil der langen Bildkante) oder None."""
    try:
        return _suggest(session, images)
    except Exception as e:          # noqa: BLE001 - siehe oben
        _warn(e)
        return None


def _warn(error):
    print(f"WARN: {path()}: {error!r}", file=sys.stderr, flush=True)


def _remember(session):
    rolls = {}
    for (folder, film), images in _by_roll(session).items():
        size = _common_size([_crop_size(session, img) for img in images if session.will_apply(img)], MIN_PICTURES)
        kind = _kind(session, images[0])
        key = hashlib.sha256(f"{folder}/{film}".encode()).hexdigest()[:16]
        rolls[key] = {"roll": key, **kind, "long": size[0], "short": size[1], "at": now_iso()} \
            if size and kind else None

    before = _load()
    known = [k for k in before if k["roll"] not in rolls] + [roll for roll in rolls.values() if roll]
    if known != before:
        os.makedirs(config_dir(), exist_ok=True)
        atomic_write_json(path(), known[-KEEP:])


def _suggest(session, images):
    kind = _kind(session, images[0])
    if not kind:
        return None
    same = [(k["long"], k["short"]) for k in _load() if all(k[name] == value for name, value in kind.items())]
    size = _common_size(same[-RECENT:], MIN_ROLLS)
    return size if size and _close(same[-1], size) else None        # sonst hat sich der Abstand gerade geaendert


def _load():
    known = read_json(path(), [])
    return [k for k in known if isinstance(k, dict) and FIELDS <= k.keys()] if isinstance(known, list) else []


def _by_roll(session):
    rolls = {}
    for img in session.state["images"].values():
        rolls.setdefault((os.path.dirname(img["path"]), img["film"]), []).append(img)
    return rolls


def _kind(session, img):
    """Was gleich sein muss, damit eine Groesse uebertragbar ist; None ohne Kamera in den Bilddaten."""
    export, size = session.export_path(img), img.get("export_size")
    if not export or not os.path.exists(export):
        return None
    try:
        with Image.open(export) as im:
            exif = im.getexif()
            size = size or im.size
    except (OSError, Image.DecompressionBombError):     # nicht lesbar oder zu gross fuer Pillow
        return None
    camera = " ".join(str(exif.get(tag, "")).strip("\0 ") for tag in (EXIF_MAKE, EXIF_MODEL)).strip()
    return {"camera": camera, "image": sorted(size)} if camera else None


def _crop_size(session, img):
    """(lange, kurze Kante) des Crops als Anteil der langen Bildkante."""
    size, crop = img["export_size"], session.effective_crop(img)
    w, h = straight_size(size, session.straight_deg(img) or 0.0)
    short, long_side = sorted(((crop[2] - crop[0]) * w / max(size), (crop[3] - crop[1]) * h / max(size)))
    return long_side, short


def _close(size, middle):
    return all(abs(v - m) <= MAX_SPREAD * m for v, m in zip(size, middle))


def _common_size(sizes, least):
    """Median, wenn genug Groessen und mehr als die Haelfte nah an ihm liegen; sonst None."""
    if len(sizes) < least:
        return None
    middle = tuple(round(statistics.median(side), 5) for side in zip(*sizes))
    close = sum(_close(size, middle) for size in sizes)
    return middle if close >= least and close * 2 > len(sizes) else None
