"""Was Web-Oberflaeche und Terminal von einer Sitzung sehen. Liest nur; geaendert wird in session.py."""
import os

import crop_rating

from . import skew, targets
from .crops import crop_to_pixels
from .straight import crop_to_straight, point_to_straight, straight_size


def image(session, img):
    det = img.get("detected") or {}
    target_ok, target_reason = (True, None) if session.mode != targets.MODE_STANDALONE \
        else session.target.compatible(img)
    return {
        "target_ok": target_ok, "target_reason": target_reason,
        "id": img["id"], "filename": img["filename"], "film": img["film"],
        "status": img.get("status"), "error": img.get("error"),
        "group": session.group_of(img),
        "auto_group": _auto_group(session, img),
        "confidence": det.get("confidence"),
        "method": det.get("method"), "reasons": det.get("reasons", []),
        "conf_parts": det.get("conf_parts"),
        "conf_part_groups": crop_rating.factor_groups(det.get("conf_parts")),
        "skew": skew.public(det.get("skew"), session.straight_deg(img)),
        "detected_crop": session.detected_crop(img),
        "straighten": session.straight_deg(img),
        "view_size": _view_size(session, img),
        "skew_lines": _skew_lines(session, img),
        "manual_crop": (img.get("manual") or {}).get("crop"),
        "crop": session.effective_crop(img),
        "decision": img.get("decision"),
        "proposal": _proposal(img, session.straight_deg(img)),
        "ref": _ref_deviation(session, img),
        "apply": session.will_apply(img),
        "export_size": img.get("export_size"),
        "has_export": bool(session.export_path(img)
                           and os.path.exists(session.export_path(img))),
    }


def _skew_lines(session, img):
    """Gemessene Rahmenkanten im aktuellen Bezugsrahmen (nach dem Geradestellen also gedreht)."""
    lines = ((img.get("detected") or {}).get("skew") or {}).get("lines")
    if not lines:
        return None
    deg, size = session.straight_deg(img), img.get("export_size")
    if deg and size:
        return {k: [point_to_straight(p, size, deg) for p in v] for k, v in lines.items()}
    return lines


def _view_size(session, img):
    size, deg = img.get("export_size"), session.straight_deg(img)
    if size and deg:
        return [round(v, 1) for v in straight_size(size, deg)]
    return size


def _proposal(img, deg):
    p = img.get("proposal")
    if not p:
        return None
    if p.get("error"):
        return {"error": p["error"]}
    crop = p["crop"]
    if deg and img.get("export_size"):
        crop = crop_to_straight(crop, img["export_size"], deg)
    return {"crop": crop, "confidence": p.get("confidence"),
            "method": p.get("method"), "reasons": p.get("reasons", [])}


def _ref_deviation(session, img):
    """Abweichung der automatischen Erkennung von der Referenz (manueller/bestaetigter Crop).

    Liefert None ohne beides. Pixel beziehen sich auf das analysierte Bild; Regel in crop_rating.py."""
    det, man, size = img.get("detected"), img.get("manual"), img.get("export_size")
    if not (det and man and size):
        return None
    deltas = crop_rating.edge_deltas(crop_to_pixels(det["crop"], *size),
                                     crop_to_pixels(session.orig_crop(img), *size))
    tol = crop_rating.edge_tolerance(size)
    return {**deltas, "tol": round(tol, 1), "hit": crop_rating.is_hit(deltas, tol),
            "score": round(crop_rating.worst_edge(deltas) / tol, 2)}


def _auto_group(session, img):
    keep = img.get("group_override")
    img["group_override"] = None
    try:
        return session.group_of(img)
    finally:
        img["group_override"] = keep


def state(session, applied, changed):
    imgs = [image(session, i) for i in session.state["images"].values()]
    applied_target = applied.get("target")
    return {
        "session": session.state["session"], "mode": session.mode,
        "target": session.target.describe(session), "converter": session.converter_name,
        "target_options": targets.options_for(session) if session.mode == targets.MODE_STANDALONE else None,
        "phase": session.phase, "revision": session.revision,
        "settings": session.state["settings"],
        "film_aspects": session.state.get("film_aspects", {}),
        "images": imgs, "summary": summary(session, changed),
        "can_undo": bool(session.history),
        "applied_revision": applied.get("revision"),
        # frueheres Ziel dieser Sitzung, falls seither gewechselt (dessen Dateien bleiben
        # beim naechsten Anwenden unangetastet liegen, siehe i18n "target_switch_warn")
        "applied_target": applied_target if applied_target and applied_target != session.target_name else None,
    }


def summary(session, changed):
    n = {"total": 0, "apply": 0, "red": 0, "skipped": 0, "yellow": 0,
         "green": 0, "pending": 0, "error": 0, "changed": changed}
    ref = {"n": 0, "hits": 0, "by_group": {g: {"n": 0, "hits": 0} for g in crop_rating.GROUPS}}
    for img in session.state["images"].values():
        dev = _ref_deviation(session, img)
        if dev:
            g0 = _auto_group(session, img)
            ref["n"] += 1
            ref["hits"] += int(dev["hit"])
            ref["by_group"][g0]["n"] += 1
            ref["by_group"][g0]["hits"] += int(dev["hit"])
        n["total"] += 1
        g = session.group_of(img)
        n[g] += 1
        if img.get("status") == "pending":
            n["pending"] += 1
        if img.get("status") == "error":
            n["error"] += 1
        if img.get("decision") == "skip":
            n["skipped"] += 1
        if session.will_apply(img):
            n["apply"] += 1
    n["ref"] = ref
    return n
