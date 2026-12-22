"""Was jedes Ziel zuletzt geschrieben hat (applied.json im Sitzungsordner), Grundlage fuer Differenzen.

    {"revision": 3, "target": "xmp",
     "images":  {id: Eintrag},              letztes "Fertig", liest auch kader.lua
     "targets": {"xmp": {id: Eintrag}}}     je Ziel: ein Wechsel darf keine alten Dateien als aktuell ausgeben

Eintrag: apply, crop, label, angle. "outdated" zeigt an, dass die Datei nicht stimmt (siehe upgrade.py).
"""
import os

from .files import atomic_write_json, read_json

KEYS = ("apply", "crop", "label", "angle")


def path(folder):
    return os.path.join(folder, "applied.json")


def load(folder):
    return {"images": {}, "targets": {}, **(read_json(path(folder), {}) or {})}


def save(folder, record):
    atomic_write_json(path(folder), record)


def entries(folder, target):
    """{id: Eintrag} dessen, was dieses Ziel zuletzt geschrieben hat."""
    return load(folder)["targets"].get(target, {})


def remember(folder, target, revision, plan_images, report):
    """Nur ok und skipped zaehlen als geschrieben: ein Fehler bleibt "geaendert" und kommt beim naechsten Fertig dran."""
    record = load(folder)
    known = record["targets"].setdefault(target, {})
    written = {str(e["id"]): {key: e.get(key) for key in KEYS} for e in plan_images
               if (report.get(str(e["id"])) or {}).get("status") in ("ok", "skipped")
               and not _left_outdated(e, known.get(str(e["id"])))}
    record["images"].update(written)
    known.update(written)
    record.update(revision=revision, target=target)
    save(folder, record)


def _left_outdated(plan_entry, before):
    """Ein Plan aus der Zeit vor dem Update nennt das Bild unveraendert: niemand hat es neu geschrieben."""
    return bool(before) and bool(before.get("outdated")) and not plan_entry.get("changed")


def same(now, written):
    """Steht der aktuelle Stand so in der Datei? (auch das Label zaehlt)"""
    return bool(written) and not written.get("outdated") and _key(now) == _key(written)


def _key(entry):
    return entry.get("apply"), tuple(entry.get("crop") or ()), entry.get("label"), entry.get("angle") or 0.0
