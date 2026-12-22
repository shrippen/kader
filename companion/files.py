"""JSON-Dateien und Zeitstempel einer Sitzung: lesen, sicher schreiben, vergleichen."""
import hashlib
import json
import os
import sys
import threading
from datetime import datetime, timezone


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def config_dir():
    """Ordner fuer das, was ueber eine Sitzung hinaus gilt."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "kader")


def atomic_write_json(path, obj):
    """Schreibt JSON atomar (temporaere Datei + Umbenennen), damit ein Leser
    (Lua, Neustart) nie eine halbe Datei sieht."""
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def content_hash(obj):
    """SHA-256 ueber die kanonische JSON-Darstellung (fuer plan.json)."""
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def fingerprint(path):
    """Grobe Identitaet einer Bilddatei: Groesse + mtime (ein SHA ueber Raws
    waere unnoetig langsam)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"size": st.st_size, "mtime": round(st.st_mtime, 3)}
