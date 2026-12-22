"""Hinweis auf eine neuere Kader-Version. Nur ein Hinweis mit Link: geladen oder installiert wird nichts.

    Web-Oberflaeche, Startfenster ──► check() ──(hoechstens einmal am Tag)──► versions.json
                                        └──► updates.json im Einstellungsordner

Gefragt wird mit einem schlichten GET ohne Parameter; Fehler bleiben still. ``KADER_UPDATE_CHECK=0`` schaltet ganz ab.
Format der Antwort: overview/VERSIONS.md in shrippen.github.io.
"""
import json
import os
import re
import threading
import time
import urllib.request

from . import __version__
from .files import atomic_write_json, config_dir, read_json

URL = "https://shrippen.github.io/versions.json"
PROJECT = "kader"
FORMAT = 1
ON_BY_DEFAULT = False       # ohne Zustimmung keine Anfrage
INTERVAL_S = 24 * 3600
TIMEOUT_S = 5
MAX_BYTES = 1 << 20
ENV = "KADER_UPDATE_CHECK"

_lock = threading.Lock()


def path():
    return os.path.join(config_dir(), "updates.json")


def allowed():
    """Laesst die Umgebung die Pruefung zu? Sonst gibt es auch keinen Schalter."""
    return os.environ.get(ENV) != "0"


def check():
    """Fragt nach, wenn eingeschaltet und faellig. -> {"allowed", "enabled", "hint": {"version", "url"} | None}"""
    with _lock:
        known = _load()
        if _enabled(known) and _due(known):
            # erst merken, dann fragen: auch ein Fehler zaehlt als die Anfrage des Tages
            known["checked_at"] = time.time()
            if _save(known):
                known.update(_fetch() or {})
                _save(known)
        return {"allowed": allowed(), "enabled": _enabled(known), "hint": _hint(known)}


def set_enabled(on):
    _change(enabled=bool(on))


def hide(version):
    """Kein Hinweis mehr auf diese Version; die naechste meldet sich wieder."""
    _change(hidden=str(version))


def _change(**values):
    with _lock:
        _save({**_load(), **values})


def _load():
    known = read_json(path(), {})
    return known if isinstance(known, dict) else {}


def _save(known):
    """-> False, wenn der Ordner nicht beschreibbar ist: dann wird nicht gefragt, sonst geschaehe es bei jedem Start."""
    try:
        os.makedirs(config_dir(), exist_ok=True)
        atomic_write_json(path(), known)
    except OSError:
        return False
    return True


def _enabled(known):
    return allowed() and bool(known.get("enabled", ON_BY_DEFAULT))


def _due(known):
    last = known.get("checked_at")
    # eine Zeit in der Zukunft (verstellte Uhr) gilt nicht
    return not isinstance(last, (int, float)) or not 0 <= time.time() - last < INTERVAL_S


def _fetch():
    """{"version", "url"} der neuesten Version oder None."""
    try:
        with urllib.request.urlopen(URL, timeout=TIMEOUT_S) as answer:
            data = json.loads(answer.read(MAX_BYTES))
        if data["format"] != FORMAT:
            return None
        latest = {key: data["projects"][PROJECT][key] for key in ("version", "url")}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return latest if _valid(latest) else None


def _valid(latest):
    return (all(isinstance(value, str) for value in latest.values())
            and _parts(latest["version"]) is not None and latest["url"].startswith("https://"))


def _hint(known):
    latest = {key: known.get(key) for key in ("version", "url")}
    if not _enabled(known) or not _valid(latest) or latest["version"] == known.get("hidden"):
        return None
    return latest if _parts(latest["version"]) > _parts(__version__) else None


def _parts(version):
    """"0.10.0-rc1" -> [0, 10]; Nullen am Ende zaehlen nicht. None, wenn es keine Version ist."""
    match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:[-+][\w.+-]*)?", version)
    if not match:
        return None
    parts = [int(part) for part in match[1].split(".")]
    while parts and not parts[-1]:
        parts.pop()
    return parts
