"""Sitzungszustand der Companion-UI.

Eine Sitzung liegt komplett auf der Platte (``<root>/<session-id>/``), damit sie
einen Neustart des Servers ueberlebt ("Pruefung oeffnen" in darktable):

    job.json        Eingabe (Bilder, Einstellungen, Ziel), von Lua bzw. der CLI
    state.json      veraenderlicher Zustand (Phase, Revision, Bilder, Korrekturen)
    plan.json       Uebergabe an das Ziel (nur ab der Phase "locked"), siehe targets/
    result.json     Rueckmeldung des Ziels (darktable: nach "Plan anwenden")
    applied.json    zuletzt angewendete Crops/Labels (Grundlage fuer Differenzen)
    feedback.jsonl  Protokoll aller Korrekturen (Kalibrierdaten)
    server.json     laufender Server (pid, port, token, url)
    exports/        RAW-Exporte des Konverters (voller Aufloesung, JPEG), siehe converters.py
    thumbs/         abgeleitete Vorschauen

Alle Crops sind normalisiert ``[links, oben, rechts, unten]`` (0..1) und beziehen
sich auf den (bereits gedrehten) Export-Rahmen. Das ist exakt das
Koordinatensystem von darktables Crop-Modul (siehe companion-ui-plan.md, Abschnitt 12).
"""
import copy
import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime

import crop_rating
from crop_rating import GROUPS

from . import known_rolls, messages, patches, skew, targets, view
from .crops import crop_from_pixels
from .files import atomic_write_json, content_hash, fingerprint, now_iso, read_json
from .messages import SessionError
from .straight import crop_from_straight, crop_to_straight, fit_box

DEFAULT_ROOT = os.environ.get("KADER_CACHE") or os.path.join(
    os.path.expanduser("~"), ".cache", "kader")
CACHE_DAYS = 14

STATE_VERSION = 2          # Aufbau von state.json; aeltere Sitzungen passt upgrade.py an
PHASES = ("analyzing", "reviewing", "locked", "applied", "apply_failed")
EDITABLE = ("analyzing", "reviewing")
REOPENABLE = ("locked", "applied", "apply_failed")

DEFAULT_SETTINGS = {
    "format": "35mm",          # Fallback-Format der Erkennung
    "t_green": crop_rating.T_GREEN,      # ab hier gruen
    "t_yellow": crop_rating.T_YELLOW,    # ab hier gelb, darunter rot
}


def new_session_id():
    return datetime.now().strftime("%Y-%m-%dT%H-%M-%S") + "-" + uuid.uuid4().hex[:4]


def _image_entry(item, iid):
    """Ein Bild-Eintrag in ``state["images"]`` aus einem Job-Item (``create``/``add_images``)."""
    path = item["path"]
    return {
        "id": iid if not str(iid).isdigit() else int(iid),
        "path": path,
        "filename": os.path.basename(path),
        "film": item.get("film") or os.path.basename(os.path.dirname(path)),
        "fingerprint": fingerprint(path),
        "export": item.get("export"),      # relativ zur Sitzung oder absolut
        "export_size": item.get("export_size"),
        "detected": item.get("detected"),
        "manual": item.get("manual"),      # {"crop": [...]}
        "group_override": item.get("group_override"),
        "decision": None,
        "status": "done" if item.get("detected") else "pending",
        "error": None,
    }


# ── Sitzung ──────────────────────────────────────────────────────────────────

class Session:
    """Threadsicherer Zustand einer Sitzung. Jede Mutation speichert atomar."""

    def __init__(self, directory):
        self.dir = directory
        self.lock = threading.RLock()
        self.state = read_json(self.path("state.json"))
        if self.state is None:
            raise SessionError("err_no_session", directory, status=404)
        self.history = []          # Undo-Stapel (nur im Speicher)
        self._listeners = []
        self._result_mtime = None

    # -- Erzeugung -----------------------------------------------------------

    @classmethod
    def create(cls, job, root=None):
        """Neue Sitzung aus einem Job: ``{"images":[{id,path,film?}], "settings"?,
        "target"?: Name aus targets/, "converter"?, "out"?, "mode"?: "darktable"|"folder", ...}``.

        Ohne ``target`` folgt es aus ``mode`` (darktable -> darktable, folder -> reviews)."""
        root = root or DEFAULT_ROOT
        sid = job.get("session") or new_session_id()
        directory = os.path.join(root, sid)
        os.makedirs(os.path.join(directory, "exports"), exist_ok=True)
        os.makedirs(os.path.join(directory, "thumbs"), exist_ok=True)
        settings = dict(DEFAULT_SETTINGS)
        settings.update(job.get("settings") or {})
        target = job.get("target") or _target_for_mode(job.get("mode", "darktable"))
        mode = targets.mode_for(target)
        images = {}
        for i, item in enumerate(job.get("images") or []):
            iid = str(item.get("id", i + 1))
            images[iid] = _image_entry(item, iid)
        state = {
            "v": STATE_VERSION, "session": sid, "mode": mode, "phase": "analyzing",
            "target": target, "converter": job.get("converter"), "out": job.get("out"),
            "revision": 1, "created": now_iso(), "settings": settings,
            "source": {k: job[k] for k in ("folder", "results", "reviews") if k in job},
            "images": images, "film_aspects": {},
        }
        atomic_write_json(os.path.join(directory, "job.json"), job)
        atomic_write_json(os.path.join(directory, "state.json"), state)
        return cls(directory)

    # -- Pfade / Speichern ---------------------------------------------------

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def save(self):
        atomic_write_json(self.path("state.json"), self.state)
        self._notify({"type": "state"})

    def subscribe(self, fn):
        self._listeners.append(fn)

    def _notify(self, event):
        for fn in list(self._listeners):
            try:
                fn(event)
            except Exception:
                pass

    # -- Abfragen ------------------------------------------------------------

    @property
    def phase(self):
        return self.state["phase"]

    @property
    def revision(self):
        return self.state["revision"]

    @property
    def mode(self):
        return self.state.get("mode", "darktable")

    @property
    def target_name(self):
        return self.state.get("target") or _target_for_mode(self.mode)

    @property
    def target(self):
        return targets.get(self.target_name)

    @property
    def converter_name(self):
        """RAW-Konverter (converters.py); aeltere Sitzungen und darktable-Jobs: darktable."""
        return self.state.get("converter") or "darktable"

    @property
    def out_dir(self):
        return self.state.get("out")

    def image(self, iid):
        key = str(iid)
        for k, img in self.state["images"].items():
            if k == key:
                return img
        raise SessionError("err_unknown_image", str(iid), status=404)

    def export_path(self, img):
        exp = img.get("export")
        if not exp:
            return None
        return exp if os.path.isabs(exp) else self.path(exp)

    def straight_deg(self, img):
        """Winkel, um den geradegestellt wird (None = aus): Vorschau hier, Drehung in darktable."""
        st = img.get("straighten")
        if st is False:                 # ausdruecklich aus
            return None
        if st:
            deg = float(st.get("deg") or 0.0)
            return deg if abs(deg) >= 0.01 else None
        # Standard: gemessenen Tilt anwenden, wenn er merklich und verlaesslich ist
        return skew.auto_deg((img.get("detected") or {}).get("skew"))

    def effective_crop(self, img):
        """Aktueller Crop im aktuellen Bezugsrahmen (Original oder geradegestellt).

        Ein manueller Crop merkt sich den Winkel, in dem er gesetzt wurde (``deg``, None = Original)
        und wird bei anderem Winkel umgerechnet; so bleibt er richtig, wenn der Tilt an- oder
        ausgeschaltet wird."""
        man = img.get("manual")
        if man:
            cur, was, size = self.straight_deg(img), man.get("deg"), img.get("export_size")
            if size and abs((cur or 0.0) - (was or 0.0)) > 0.005:
                c = man["crop"]
                if was:
                    c = crop_from_straight(c, size, was)
                if cur:
                    c = crop_to_straight(c, size, cur)
                return c
            return man["crop"]
        return self.detected_crop(img)

    def detected_crop(self, img):
        det = img.get("detected")
        if not det:
            return None
        deg, size = self.straight_deg(img), img.get("export_size")
        if deg and size:
            # korrigierte Erkennung (Pipeline-Schritt 3), sofern fuer diesen Winkel gerechnet
            return skew.corrected_crop(det.get("skew"), deg) \
                or crop_to_straight(det["crop"], size, deg)
        return det["crop"]

    def orig_crop(self, img):
        """Aktueller Crop im Originalrahmen (fuer Referenzen: dort liegt die Erkennung)."""
        crop, deg, size = self.effective_crop(img), self.straight_deg(img), img.get("export_size")
        if crop and deg and size:
            return crop_from_straight(crop, size, deg)
        return crop

    def group_of(self, img):
        """Gruppe: Nutzerentscheid, sonst aus der Konfidenz (Schwellen aus den Einstellungen)."""
        if img.get("group_override") in GROUPS:
            return img["group_override"]
        det = img.get("detected")
        if not det:
            return "red"
        s = self.state["settings"]
        return crop_rating.group_of(det.get("confidence", 0.0), s["t_green"], s["t_yellow"])

    def will_apply(self, img):
        """Wird der Crop geschrieben? (skip / ungeprueftes Rot / vom Ziel nicht unterstuetzt: nein)"""
        if img.get("decision") == "skip" or img.get("status") == "error":
            return False
        if self.effective_crop(img) is None:
            return False
        if self.group_of(img) == "red" and not img.get("manual") \
                and img.get("decision") != "accept":
            return False
        if not self.target.compatible(img)[0]:
            return False
        return True

    def public_state(self):
        with self.lock:
            return view.state(self, read_json(self.path("applied.json"), {}) or {}, self._count_changed())

    def _count_changed(self):
        """Zahl der Bilder, deren Stand vom zuletzt angewendeten abweicht."""
        applied = (read_json(self.path("applied.json"), {}) or {}).get("images", {})
        return sum(self._entry_changed(img, applied.get(str(img["id"]))) for img in self.state["images"].values())

    # -- Mutationen (nur in editierbaren Phasen) -----------------------------

    def _require_editable(self):
        if self.phase not in EDITABLE:
            raise SessionError("err_locked_state", status=409, phase=self.phase)

    def add_images(self, items):
        """Neue Bilder zu einer bestehenden eigenstaendigen Sitzung hinzufuegen (Ordner beim
        Fortsetzen gewachsen). Bereits bekannte Pfade werden uebersprungen, vorhandene Bilder und
        ihre Entscheidungen bleiben unberuehrt. War die Sitzung gesperrt/angewendet, geht sie
        zurueck zur Analyse (wie ``reopen``, aber ohne die alten Bilder anzutasten oder die
        Revision zu erhoehen: ihr ``applied.json``-Stand bleibt gueltig).
        Rueckgabe: Zahl der neu hinzugefuegten Bilder."""
        with self.lock:
            if self.mode != targets.MODE_STANDALONE:
                raise SessionError("err_standalone_only")
            existing = {img["path"] for img in self.state["images"].values()}
            next_id = 1 + max((i["id"] for i in self.state["images"].values()
                               if isinstance(i["id"], int)), default=0)
            added = 0
            for item in items:
                if item["path"] in existing:
                    continue
                iid = str(next_id)
                self.state["images"][iid] = _image_entry(item, iid)
                next_id += 1
                added += 1
            if added:
                # immer zurueck zu "analyzing", auch aus "reviewing": sonst holt der Server die neuen
                # (pending) Bilder nicht automatisch ab (serve() startet die Analyse nur in dieser Phase)
                self.state["phase"] = "analyzing"
                self.save()
            return added

    def set_target(self, name):
        """Ziel wechseln (nur eigenstaendige Sitzungen, nur waehrend der Pruefung editierbar)."""
        with self.lock:
            self._require_editable()
            if self.mode != targets.MODE_STANDALONE:
                raise SessionError("err_target_fixed")
            if name not in targets.standalone_names():
                raise SessionError("err_unknown_target", str(name))
            self.state["target"] = name
            self.save()

    def retry(self, ids):
        """Bilder erneut zur Analyse vormerken (Phase zurueck auf "analyzing")."""
        with self.lock:
            self._require_editable()
            if not ids:
                raise SessionError("err_no_images")
            imgs = [self.image(iid) for iid in ids]      # erst alle pruefen, dann aendern
            for img in imgs:
                img["status"], img["error"] = "pending", None
            self.state["phase"] = "analyzing"
            self.save()

    def set_settings(self, patch):
        with self.lock:
            self._require_editable()
            s = self.state["settings"]
            for k in ("t_green", "t_yellow"):
                if k in patch:
                    s[k] = round(float(patch[k]), 3)
            if "format" in patch:
                s["format"] = str(patch["format"])
            if s["t_yellow"] > s["t_green"]:
                s["t_yellow"] = s["t_green"]
            self.save()

    def patch_images(self, ids, patch, log=True):
        """Aendert Crop, Gruppe, Entscheidung oder Winkel (siehe patches.py) fuer mehrere Bilder als EIN Undo-Schritt."""
        with self.lock:
            self._require_editable()
            if not ids:
                raise SessionError("err_no_images")
            patch = patches.check(patch)
            op = {"ids": {}, "t": time.time()}
            for iid in ids:
                img = self.image(iid)
                before, events = patches.change(self, img, patch)
                op["ids"][str(img["id"])] = before
                if log:
                    for kind, old, new in events:
                        self._feedback(img, kind, old, new)
            self.history.append(op)
            del self.history[:-200]
            self.save()

    def apply_roll_size(self, ref_id):
        """Uebertraegt die Groesse des Crops von ``ref_id`` auf die uebrigen Bilder derselben Rolle.

        Die Rollengroesse ist der wirksamste Hebel (ein Wert je Rolle erklaert etwa 95 % der Treffer). Jedes Bild behaelt
        seine erkannte Mitte, nur Breite und Hoehe werden angeglichen (Orientierung je Bild beibehalten). Bilder mit
        eigener manueller Korrektur bleiben unangetastet. Ein Undo-Schritt; es entsteht kein Feedback-Eintrag, denn die
        abgeleiteten Crops sind keine Handarbeit.
        Rueckgabe: Zahl der geaenderten Bilder."""
        with self.lock:
            self._require_editable()
            ref = self.image(ref_id)
            size = ref.get("export_size")
            crop = self.effective_crop(ref)
            if not size or not crop:
                raise SessionError("err_ref_no_crop")
            W0, H0 = size
            rw, rh = (crop[2] - crop[0]) * W0, (crop[3] - crop[1]) * H0
            long_px, short_px = max(rw, rh), min(rw, rh)
            op, n = {"ids": {}, "t": time.time()}, 0
            for img in self.state["images"].values():
                if img["film"] != ref["film"] or img["id"] == ref["id"] or img.get("manual"):
                    continue
                cur, isz = self.effective_crop(img), img.get("export_size")
                if not cur or not isz:
                    continue
                W, H = isz
                cw, ch = (cur[2] - cur[0]) * W, (cur[3] - cur[1]) * H
                landscape = cw >= ch
                w, h = (long_px, short_px) if landscape else (short_px, long_px)
                new = fit_box((cur[0] + cur[2]) / 2 * W, (cur[1] + cur[3]) / 2 * H, w, h, W, H)
                op["ids"][str(img["id"])] = {"manual": copy.deepcopy(img.get("manual"))}
                img["manual"] = {"crop": new, "deg": self.straight_deg(img), "at": now_iso(), "derived": "roll"}
                n += 1
            if n:
                self.history.append(op)
                del self.history[:-200]
                self.save()
            return n

    def undo(self, scope="session", ids=None):
        """Macht die letzte Aenderung rueckgaengig: 'session' = letzte Aktion,
        'selection' = letzte Aktion, die eines der Bilder in ``ids`` betraf
        (nur fuer diese Bilder)."""
        with self.lock:
            self._require_editable()
            target = None
            if scope == "selection":
                sel = {str(i) for i in (ids or [])}
                for op in reversed(self.history):
                    if sel & set(op["ids"]):
                        target = op
                        break
            elif self.history:
                target = self.history[-1]
            if target is None:
                return False
            only = {str(i) for i in ids} if scope == "selection" else None
            for iid, before in list(target["ids"].items()):
                if only is not None and iid not in only:
                    continue
                img = self.image(iid)
                for k, v in before.items():
                    img[k] = v
                del target["ids"][iid]
            if not target["ids"]:
                self.history.remove(target)
            self.save()
            return True

    def apply_detection(self, results, film_aspects=None, film_scales=None):
        """Uebernimmt Erkennungsergebnisse ``{id: result_dict}`` (Pixel -> normalisiert).

        result: Ausgabe der Erkennung (x,y,width,height,_img_w,_img_h,confidence,...)
        oder {"error": "..."}. Vorhandene manuelle Korrekturen bleiben erhalten."""
        with self.lock:
            for iid, r in results.items():
                img = self.image(iid)
                if r.get("error"):
                    img["status"] = "error"
                    img["error"] = r["error"]
                    continue
                w, h = r["_img_w"], r["_img_h"]
                img["export_size"] = [w, h]
                if r.get("x") is None or not r.get("width"):
                    img["status"] = "error"
                    img["error"] = messages.msg("err_no_frame")
                    continue
                img["detected"] = {
                    "crop": crop_from_pixels(r["x"], r["y"], r["width"],
                                             r["height"], w, h),
                    "confidence": round(float(r.get("confidence", 0.0)), 3),
                    "method": r.get("method"),
                    "reasons": r.get("reasons", []),
                    "orientation": r.get("orientation"),
                    "conf_parts": r.get("_conf_parts"),
                    "skew": r.get("_skew"),
                    "at": now_iso(),
                }
                img["status"] = "done"
                img["error"] = None
            if film_aspects:
                self.state.setdefault("film_aspects", {}).update(film_aspects)
            if film_scales:
                # Takt als Bruchteil der langen Bildkante und seine Guete
                self.state.setdefault("film_scales", {}).update(
                    {f: {"pitch_frac": v["pitch_frac"], "score": v.get("score", 0.0), "agree": v.get("agree")}
                     for f, v in film_scales.items() if v.get("pitch_frac")})
            if self.phase == "analyzing" and not any(
                    i.get("status") == "pending" for i in self.state["images"].values()):
                self.state["phase"] = "reviewing"
            self.save()

    def set_proposals(self, results, settings=None):
        """Ergebnisse der Neu-Erkennung als Vorschlag ablegen (ueberschreibt nichts)."""
        with self.lock:
            for iid, r in results.items():
                img = self.image(iid)
                if r.get("error") or r.get("x") is None or not r.get("width"):
                    img["proposal"] = {"error": r.get("error") or messages.msg("err_no_frame")}
                    continue
                w, h = r["_img_w"], r["_img_h"]
                img["proposal"] = {
                    "crop": crop_from_pixels(r["x"], r["y"], r["width"], r["height"], w, h),
                    "confidence": round(float(r.get("confidence", 0.0)), 3),
                    "method": r.get("method"), "reasons": r.get("reasons", []),
                    "orientation": r.get("orientation"),
                    "conf_parts": r.get("_conf_parts"),
                    "skew": r.get("_skew"),
                    "settings": settings or {}, "at": now_iso(),
                }
                img["export_size"] = [w, h]
            self.save()

    def accept_proposals(self, ids):
        """Uebernimmt Vorschlaege der Neu-Erkennung als neue automatische Erkennung."""
        with self.lock:
            self._require_editable()
            op = {"ids": {}, "t": time.time()}
            for iid in ids:
                img = self.image(iid)
                p = img.get("proposal")
                if not p or p.get("error"):
                    continue
                op["ids"][str(img["id"])] = {
                    "detected": copy.deepcopy(img.get("detected")),
                    "proposal": copy.deepcopy(p), "status": img.get("status"),
                    "error": img.get("error")}
                self._feedback(img, "redetect_accept",
                               (img.get("detected") or {}).get("crop"), p["crop"])
                img["detected"] = {k: v for k, v in p.items() if k != "settings"}
                img["proposal"] = None
                img["status"], img["error"] = "done", None
            if op["ids"]:
                self.history.append(op)
            self.save()

    def discard_proposals(self, ids):
        with self.lock:
            self._require_editable()
            for iid in ids:
                self.image(iid)["proposal"] = None
            self.save()

    def set_export(self, iid, rel_path):
        with self.lock:
            self.image(iid)["export"] = rel_path

    def mark_analysis_done(self):
        with self.lock:
            if self.phase == "analyzing":
                for img in self.state["images"].values():
                    if img.get("status") == "pending":
                        img["status"] = "error"
                        img["error"] = img.get("error") or messages.msg("err_not_analyzed")
                self.state["phase"] = "reviewing"
                self.save()

    # -- Fertig / Plan / Rueckkehr -------------------------------------------

    @staticmethod
    def _entry_key(entry):
        return (entry.get("apply"), tuple(entry.get("crop") or ()), entry.get("label"),
                entry.get("angle") or 0.0)

    def _entry_changed(self, img, applied_entry):
        """Weicht der aktuelle Stand vom zuletzt angewendeten ab?"""
        cur = {"apply": self.will_apply(img), "crop": self.effective_crop(img),
               "label": self.group_of(img), "angle": self.straight_deg(img)}
        if applied_entry is None:
            return True                # nie angewendet (auch das Label zaehlt)
        return self._entry_key(cur) != self._entry_key(applied_entry)

    def build_plan(self):
        applied = (read_json(self.path("applied.json"), {}) or {}).get("images", {})
        entries, warnings = [], []
        for img in self.state["images"].values():
            fp_now = fingerprint(img["path"])
            stale = (self.mode != "folder"
                     and (fp_now is None or fp_now != img.get("fingerprint")))
            entry = {
                "id": img["id"], "path": img["path"],
                "size": (img.get("fingerprint") or {}).get("size"),
                "crop": self.effective_crop(img),
                "angle": self.straight_deg(img),   # Grad; darktable-Rotation = dieser Wert
                "label": self.group_of(img),
                "apply": self.will_apply(img) and not stale,
            }
            if stale:
                entry["skip_reason"] = "changed"
                warnings.append({"id": img["id"], "filename": img["filename"],
                                 "reason": "changed"})
            prev = applied.get(str(img["id"])) or {}
            entry["was_applied"] = bool(prev.get("apply"))   # das Ziel nimmt den Crop dann zurueck
            entry["was_angle"] = prev.get("angle")           # ... und ggf. die Drehung
            entry["changed"] = self._entry_changed(img, applied.get(str(img["id"])))
            if stale:
                entry["changed"] = False
            entries.append(entry)
        return entries, warnings

    def finish(self):
        """Fertig: sperrt die Sitzung und schreibt plan.json (atomar). Ein lokales Ziel
        (targets/) wendet den Plan sofort an; darktable wartet auf "Plan anwenden"."""
        with self.lock:
            if self.phase != "reviewing":
                raise SessionError("err_finish_phase", status=409,
                                   phase=self.phase)
            entries, warnings = self.build_plan()
            plan = {
                "v": 1, "session": self.state["session"], "phase": "locked",
                "revision": self.revision, "locked_at": now_iso(),
                "plan_sha256": content_hash(entries), "images": entries,
                "complete": True,
            }
            atomic_write_json(self.path("plan.json"), plan)
            self.state["phase"] = "locked"
            self.history.clear()
            self.save()
            known_rolls.remember(self)
            summary = view.summary(self, self._count_changed())
            target = self.target
            if not target.external:
                self._apply_local(target, plan)
            return {"plan": {k: plan[k] for k in ("revision", "locked_at")},
                    "warnings": warnings, "summary": summary}

    def reopen(self):
        """Zurueck zur Pruefung: entsperrt, Revision + 1 (aus locked/applied/apply_failed)."""
        with self.lock:
            if self.phase not in REOPENABLE:
                raise SessionError("err_nothing_reopen", status=409, phase=self.phase)
            old = self.revision
            for name in ("plan.json", "result.json"):
                p = self.path(name)
                if os.path.exists(p):
                    os.replace(p, self.path(f"{name[:-5]}-rev{old}.json"))
            self.state["revision"] = old + 1
            self.state["phase"] = "reviewing"
            self._result_mtime = None
            self.save()

    def refresh_from_disk(self):
        """Liest result.json (von Lua) und setzt die Phase auf applied/apply_failed."""
        with self.lock:
            if self.phase != "locked":
                return
            p = self.path("result.json")
            try:
                mtime = os.stat(p).st_mtime
            except OSError:
                return
            if mtime == self._result_mtime:
                return
            self._result_mtime = mtime
            res = read_json(p)
            if not isinstance(res, dict) or res.get("revision") != self.revision:
                return
            status = res.get("status", "ok")
            imgs = res.get("images") or {}
            if status != "failed":
                plan = read_json(self.path("plan.json"), {}) or {}
                applied = read_json(self.path("applied.json"),
                                    {"images": {}}) or {"images": {}}
                by_id = {str(e["id"]): e for e in plan.get("images", [])}
                for iid, r in imgs.items():
                    e = by_id.get(str(iid))
                    if e and r.get("status") in ("ok", "skipped"):
                        applied["images"][str(iid)] = {
                            "apply": e["apply"], "crop": e["crop"],
                            "label": e["label"], "angle": e.get("angle")}
                applied["revision"] = self.revision
                atomic_write_json(self.path("applied.json"), applied)
            self.state["phase"] = "apply_failed" if status == "failed" else "applied"
            self.save()

    # -- Feedback / Ordnermodus ---------------------------------------------

    def _feedback(self, img, kind, old, new):
        det = img.get("detected") or {}
        line = {"t": now_iso(), "rev": self.revision, "id": img["id"],
                "film": img["film"], "file": img["filename"], "event": kind,
                "from": old, "to": new,
                "detected_crop": det.get("crop"),
                "confidence": det.get("confidence"),
                "conf_parts": det.get("conf_parts"),
                "export_size": img.get("export_size"),
                "method": det.get("method")}
        try:
            with open(self.path("feedback.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _apply_local(self, target, plan):
        """Lokales Ziel anwenden und wie bei darktable result.json/applied.json fuehren.

        Nur Bilder mit Status ok/skipped zaehlen als angewendet; ein Fehler bleibt "geaendert"
        und wird beim naechsten Fertig erneut versucht."""
        try:
            report = target.apply(self, plan)
        except Exception as e:     # noqa: BLE001 - Fehler sichtbar machen, Sitzung bleibt bedienbar
            atomic_write_json(self.path("result.json"), {
                "revision": self.revision, "status": "failed", "message": messages.of(e), "images": {}})
            self.state["phase"] = "apply_failed"
            self.save()
            return
        applied = read_json(self.path("applied.json"), {"images": {}}) or {"images": {}}
        applied.setdefault("images", {})
        for e in plan["images"]:
            r = (report or {}).get(str(e["id"]), {"status": "ok"})
            if r.get("status") in ("ok", "skipped"):
                applied["images"][str(e["id"])] = {
                    "apply": e["apply"], "crop": e["crop"], "label": e["label"],
                    "angle": e.get("angle")}
        applied["revision"] = self.revision
        applied["target"] = target.name
        atomic_write_json(self.path("applied.json"), applied)
        result = {"revision": self.revision, "status": "ok", "target": target.name, "images": report or {}}
        message = target.summary_message(self, report or {})
        if message:
            result["message"] = message
        atomic_write_json(self.path("result.json"), result)
        self.state["phase"] = "applied"
        self.save()


def _target_for_mode(mode):
    return {targets.MODE_DARKTABLE: targets.DARKTABLE, targets.MODE_FOLDER: targets.REVIEWS}.get(mode, "json")


# ── Aufraeumen / Auffinden ───────────────────────────────────────────────────

def list_sessions(root=None):
    root = root or DEFAULT_ROOT
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.isfile(os.path.join(d, "state.json")):
            out.append(d)
    return out


def cleanup_old(root=None, days=CACHE_DAYS, now=None):
    """Loescht Sitzungen, die seit ``days`` Tagen unberuehrt sind. Gesperrte
    (locked) Sitzungen bleiben, denn ihr Plan wartet auf "Plan anwenden"."""
    now = now or time.time()
    removed = []
    for d in list_sessions(root):
        try:
            mtime = os.stat(os.path.join(d, "state.json")).st_mtime
            state = read_json(os.path.join(d, "state.json"), {}) or {}
        except OSError:
            continue
        if state.get("phase") == "locked":
            continue
        if now - mtime > days * 86400:
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d)
    return removed
