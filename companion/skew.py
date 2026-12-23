"""Ab wann ein Bild als schraeg gilt. Die Regel steht nur hier; die Oberflaeche bekommt das Ergebnis.

    gemessen +0,6 Grad, Sicherheit 0,8  ->  tilted, wird von selbst geradegestellt
    gemessen +0,6 Grad, Sicherheit 0,2  ->  unsure, nur auf Wunsch
"""
AUTO_MIN_DEG = 0.3      # ab hier wird von selbst geradegestellt
NOTE_MIN_DEG = 0.5      # ab hier faellt es im Bild auf: Marke in der Galerie, betonter Knopf
MIN_CONF = 0.4          # darunter ist die Messung unsicher
SAME_DEG = 0.15         # so nah gilt die korrigierte Erkennung noch fuer den gewaehlten Winkel


def _measured(skew):
    """(Winkel, Sicherheit); ohne Messung (None, 0)."""
    skew = skew or {}
    return skew.get("deg"), skew.get("conf") or 0.0


def auto_deg(skew):
    """Winkel, um den ohne Zutun geradegestellt wird, oder None."""
    deg, conf = _measured(skew)
    if deg is None or abs(deg) < AUTO_MIN_DEG or conf < MIN_CONF:
        return None
    return float(deg)


def corrected_crop(skew, deg):
    """Crop der Erkennung auf dem geradegestellten Bild, sofern fuer diesen Winkel gerechnet."""
    st = (skew or {}).get("straight")
    if not st or deg is None or abs(st["deg"] - deg) >= SAME_DEG:
        return None
    return st["crop"]


def public(skew, deg):
    """Messung samt Einstufung fuer die Oberflaeche; ``deg`` = eingestellter Winkel."""
    measured, conf = _measured(skew)
    if measured is None:
        return skew
    noted = abs(measured) >= NOTE_MIN_DEG
    unsure = conf < MIN_CONF
    return {**skew, "noted": noted, "unsure": unsure, "tilted": noted and not unsure,
            "corrected": corrected_crop(skew, deg) is not None}
