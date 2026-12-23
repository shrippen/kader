"""Eine Aenderung an Bildern: pruefen, dann auf ein Bild anwenden. Sperre, Undo und Speichern macht session.py.

    {"crop": [l, t, r, b] | None      (None = Korrektur zuruecknehmen)
     "group": "green|yellow|red" | None    (None = automatisch)
     "decision": "accept|skip" | None
     "straighten": {"deg": float | "auto"} | None}     ("auto" = je Bild der gemessene Wert, None = nicht geradestellen)

Nur vorhandene Schluessel gelten. Ein Crop bezieht sich auf den Rahmen nach der Aenderung, bei "straighten" also auf
das geradegestellte Bild.
"""
import copy

from crop_rating import GROUPS

from .crops import clamp_crop
from .files import now_iso
from .messages import SessionError

MAX_STRAIGHTEN_DEG = 10.0
MIN_STRAIGHTEN_DEG = 0.01
AUTO = "auto"


def check(patch):
    """Geprueft und normalisiert; wirft SessionError."""
    patch = dict(patch)
    if patch.get("crop") is not None:
        patch["crop"] = clamp_crop(patch["crop"])
    if patch.get("group") not in (None, *GROUPS):
        raise SessionError("err_bad_group")
    if patch.get("decision") not in (None, "accept", "skip"):
        raise SessionError("err_bad_decision")
    if patch.get("straighten") is not None and patch["straighten"].get("deg") != AUTO:
        patch["straighten"] = {"deg": _checked_deg(patch["straighten"].get("deg"))}
    return patch


def _checked_deg(value):
    try:
        deg = float(value)
    except (TypeError, ValueError):
        raise SessionError("err_deg_number")
    if abs(deg) > MAX_STRAIGHTEN_DEG:
        raise SessionError("err_deg_range", f"{MAX_STRAIGHTEN_DEG:g}")
    return round(deg, 2)


def change(session, img, patch):
    """Aendert ``img``. Rueckgabe: (alte Werte fuer Undo, [(Art, alt, neu)] fuer das Protokoll)."""
    before, events = {}, []
    if "straighten" in patch:
        want = _wanted_angle(img, patch["straighten"])
        if want is None and patch["straighten"]:
            return before, events           # "auto" ohne Messwert: nichts zu tun fuer dieses Bild
        before["straighten"] = copy.deepcopy(img.get("straighten"))
        events.append(("straighten", session.straight_deg(img), _effective(want)))
        img["straighten"] = want or False
    if "crop" in patch:
        before["manual"] = copy.deepcopy(img.get("manual"))
        events.append(("crop", (before["manual"] or {}).get("crop"), patch["crop"]))
        img["manual"] = ({"crop": patch["crop"], "deg": session.straight_deg(img), "at": now_iso()}
                         if patch["crop"] is not None else None)
    if "group" in patch:
        before["group_override"] = img.get("group_override")
        events.append(("group", session.group_of(img), patch["group"]))
        img["group_override"] = patch["group"]
    if "decision" in patch:
        before["decision"] = img.get("decision")
        events.append(("decision", img.get("decision"), patch["decision"]))
        img["decision"] = patch["decision"]
    return before, events


def _wanted_angle(img, straighten):
    if not straighten or straighten.get("deg") != AUTO:
        return straighten
    deg = ((img.get("detected") or {}).get("skew") or {}).get("deg")
    return None if deg is None else {"deg": deg}


def _effective(straighten):
    """Winkel, der wirklich gedreht wird; unter der kleinsten Stufe keiner."""
    deg = straighten.get("deg") if straighten else None
    return deg if deg and abs(deg) >= MIN_STRAIGHTEN_DEG else None
