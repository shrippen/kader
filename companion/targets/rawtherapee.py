"""RawTherapee: Crop und Farblabel im Profil ``<datei>.pp3`` neben dem Bild.

Geschrieben werden ``[Crop] Enabled/X/Y/W/H`` (Pixel), ``[Rotation] Degree`` und ``[General] ColorLabel``
(1 rot, 2 gelb, 3 gruen). Vorhandene Profile werden ergaenzt, alles andere bleibt.

Grenzen (siehe README):
- Die Pixel beziehen sich auf den analysierten Rahmen. Mit dem Konverter ``rawtherapee`` ist das
  RawTherapees eigener Rahmen; mit einem anderen Konverter kann er um einige Pixel abweichen.
- Winkel: ``Degree`` = gemessene Schraeglage (+ = Inhalt im Uhrzeigersinn verdreht); RawTherapee dreht um
  die Mitte und behaelt die Bildgroesse, ``AutoFill`` wuerde vergroessern und ist deshalb aus. Geprueft mit
  rawtherapee-cli 5.10. Ein eigener Winkel im Profil wird ersetzt: gemessen wird am ungedrehten Bild
  (converters.py nimmt ihn beim Export heraus).
- Ein neu angelegtes Profil enthaelt nur diese Werte; RawTherapee nimmt fuer den Rest seine
  eingebauten Standards, nicht dein Standardprofil. Besser: Bilder vorher einmal in
  RawTherapee oeffnen (legt das Profil an).
"""
import os

from . import Target, skip_message
from .. import pp3
from ..export import is_raw
from ..session import crop_to_pixels
from ..straight import crop_same_size

COLOR_LABELS = {"red": 1, "yellow": 2, "green": 3}


class RawTherapeeTarget(Target):
    name = "rawtherapee"

    def apply(self, session, plan):
        return {str(e["id"]): self._one(session, e) for e in plan["images"]}

    def summary_message(self, session, report):
        return ("Profile (.pp3) liegen neben den Bildern: den Ordner in RawTherapee öffnen, "
                "es liest sie automatisch.")

    def _one(self, session, e):
        img = session.image(e["id"])
        side = pp3.sidecar_path(img["path"])
        if e.get("skip_reason"):
            return {"status": "skipped", "message": skip_message(e)}
        if not e.get("changed") and os.path.exists(side):
            return {"status": "ok", "message": "unveraendert"}

        notes = []
        size = img.get("export_size")
        if e["apply"]:
            if not size:
                return {"status": "error", "message": "Bildgroesse unbekannt"}
            if is_raw(img["path"]) and session.converter_name != "rawtherapee":
                notes.append(f"Rahmen aus {session.converter_name}-Export")
        elif e.get("was_applied"):
            notes.append("Crop entfernt")

        try:
            text = ""
            if os.path.exists(side):
                with open(side, encoding="utf-8") as f:
                    text = f.read()
            for section, values in _sections(e, size, img.get("export_deg") or 0.0).items():
                text = pp3.set_values(text, section, values)
            tmp = side + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, side)
        except OSError as ex:
            return {"status": "error", "message": str(ex)}
        status = "ok" if e["apply"] else "skipped"
        return {"status": status, **({"message": "; ".join(notes)} if notes else {})}


def _sections(e, size, base):
    """Werte je Abschnitt des Profils fuer einen Planeintrag; ``base`` = Drehung, die der Export schon hatte."""
    out = {"General": {"ColorLabel": COLOR_LABELS[e["label"]]}}
    if e["apply"]:
        deg = e.get("angle") or 0.0
        px = crop_to_pixels(crop_same_size(e["crop"], size, deg), *size)
        out["Crop"] = {"Enabled": True, "X": px["x"], "Y": px["y"], "W": px["width"],
                       "H": px["height"], "FixedRatio": False}
        out.update(pp3.rotation(base + deg))
    elif e.get("was_applied"):
        out["Crop"] = {"Enabled": False}
        if e.get("was_angle"):
            out.update(pp3.rotation(base))
    return out
