"""RawTherapee-Profile (.pp3) zeilenweise aendern, ohne den Rest anzufassen.

Ein .pp3 ist INI-artig (``[Abschnitt]``, ``Schluessel=Wert``). ``configparser`` passt nicht:
es wuerde Gross-/Kleinschreibung der Schluessel und Kommentare verlieren. Hier werden nur
die genannten Schluessel ersetzt oder angehaengt; alles andere bleibt Byte fuer Byte.
"""
import re

_SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_TRANSFORM = "Common Properties for Transformations"
# Regler, die das Bild verformen (RawTherapee 5.10); 0 = aus
_GEOMETRY = {
    "Distortion": ("Amount",),
    "Perspective": ("Horizontal", "Vertical", "CameraPitch", "CameraRoll", "CameraYaw", "CameraShiftHorizontal",
                    "CameraShiftVertical", "ProjectionPitch", "ProjectionRotate", "ProjectionYaw",
                    "ProjectionShiftHorizontal", "ProjectionShiftVertical"),
}


def sidecar_path(image_path):
    """RawTherapee legt das Profil neben das Bild: ``IMG_0001.NEF.pp3``."""
    return image_path + ".pp3"


def get_value(text, section, key):
    current = None
    for line in text.splitlines():
        m = _SECTION.match(line)
        if m:
            current = m.group(1)
            continue
        if current != section or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == key:
            return v.strip()
    return None


def set_values(text, section, values):
    """Setzt ``values`` ({schluessel: wert}) in ``[section]``; fehlender Abschnitt wird angehaengt."""
    lines = text.splitlines()
    pending = dict(values)
    out, current, section_end = [], None, None

    for line in lines:
        m = _SECTION.match(line)
        if m:
            if current == section:
                section_end = len(out)
            current = m.group(1)
            out.append(line)
            continue
        if current == section and "=" in line:
            k = line.split("=", 1)[0].strip()
            if k in pending:
                out.append(f"{k}={_fmt(pending.pop(k))}")
                continue
        out.append(line)
    if current == section:
        section_end = len(out)

    # Rest einfuegen: ans Ende des vorhandenen Abschnitts, sonst neuer Abschnitt am Dateiende
    rest = [f"{k}={_fmt(v)}" for k, v in pending.items()]
    if section_end is not None:
        while section_end > 0 and not out[section_end - 1].strip():
            section_end -= 1
        out[section_end:section_end] = rest
    elif rest:
        if out and out[-1].strip():
            out.append("")
        out += [f"[{section}]"] + rest
    return "\n".join(out) + "\n"


def rotation(deg):
    """Abschnitte fuer eine Drehung um ``deg``, bei der das Bild nicht vergroessert wird."""
    return {"Rotation": {"Degree": deg}, _TRANSFORM: {"AutoFill": False}}


def changes_frame(text):
    """Dreht oder vergroessert RawTherapee das Bild mit diesem Profil? Vergroessert wird, wenn eine Korrektur Ecken
    leer liesse und AutoFill an ist (ohne Zeile: an)."""
    if _number(get_value(text, "Rotation", "Degree")):
        return True
    if get_value(text, _TRANSFORM, "AutoFill") == "false":
        return False
    lens = get_value(text, "LensProfile", "LcMode") not in (None, "none") \
        and get_value(text, "LensProfile", "UseDistortion") != "false"
    return lens or any(_number(get_value(text, section, key)) for section, keys in _GEOMETRY.items() for key in keys)


def _number(value):
    try:
        return float(value or 0)
    except ValueError:
        return 0.0


def _fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)
