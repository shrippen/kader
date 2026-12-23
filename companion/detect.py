"""Analyse und Neu-Erkennung fuer eine Sitzung.

Die eigentliche Erkennung bleibt in ``kader.py``; dieses Modul
- exportiert Raws (``converters.py``) in einen Ordner je Filmrolle, damit der
  Film-Konsens (ein Ordner = eine Rolle) weiter funktioniert,
- ruft ``compute_batch`` fuer die Standardanalyse auf,
- bietet eine Einzelbild-Erkennung mit frei waehlbaren Parametern
  (Seitenverhaeltnis, Filmrand-Schwelle, Aspekt-Strafe, Verfeinerung) fuer die
  Neu-Erkennung und liefert Kandidaten fuer den Crop-Editor.
"""
import collections
import concurrent.futures as cf
import os
import re
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from . import converters             # noqa: E402
from . import export as exp          # noqa: E402
from . import known_rolls            # noqa: E402
from .messages import SessionError, msg   # noqa: E402
from .skew import AUTO_MIN_DEG       # noqa: E402
from .straight import crop_to_straight     # noqa: E402
from .thumbs import image_size       # noqa: E402


def _acn():
    import kader as acn   # importiert cv2/numpy erst bei Bedarf
    return acn


def formats():
    """Namen der Filmformate, die die Erkennung kennt."""
    return list(_acn().ASPECT_RATIOS)


def _single_worker(item):
    """Einzelbild-Erkennung mit Parametern (laeuft im Prozesspool)."""
    path, aspect, fbl, no_penalty, skip_refine = item
    acn = _acn()
    img = acn.load_image(path)
    full, small, scale = acn._prepare_detect_gray(img)
    r = acn.find_best_crop(small, target_ratio=aspect, film_border_level=fbl,
                           no_aspect_penalty=no_penalty, skip_refine=skip_refine)
    if scale < 1.0:
        for k in ("x", "y", "width", "height"):
            if r.get(k) is not None:
                r[k] = int(round(r[k] / scale))
    r["input_file"] = os.path.abspath(path)
    r["_img_w"], r["_img_h"] = full.shape[1], full.shape[0]
    return r


def straighten_gray(gray, deg):
    """Bild um ``deg`` gegen den Uhrzeigersinn drehen, Flaeche = Bounding-Box (wie darktables
    ashift ohne Zuschnitt). Liefert (bild, breite, hoehe)."""
    import math
    import cv2
    h, w = gray.shape
    t = math.radians(abs(deg))
    W, H = int(w * math.cos(t) + h * math.sin(t)), int(h * math.cos(t) + w * math.sin(t))
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), deg, 1.0)
    M[0, 2] += W / 2.0 - w / 2.0
    M[1, 2] += H / 2.0 - h / 2.0
    return cv2.warpAffine(gray, M, (W, H), flags=cv2.INTER_LINEAR, borderValue=0), W, H


def _skew_worker(item):
    """Pipeline-Schritte 2 und 3 fuer ein Bild:
    Tilt-Erkennung (Schraeglage am erkannten Crop messen, Grad, + = im Uhrzeigersinn) und, wenn
    das Bild merklich schief ist, korrigierte Erkennung: Bild geradestellen, den umgerechneten
    Crop dort lokal an die Kanten einpassen (``_refine_box`` wie beim Film-Konsens)."""
    path, x, y, w, h = item
    acn = _acn()
    _, small, scale = acn._prepare_detect_gray(acn.load_image(path))
    sx, sy, sw, sh = int(x * scale), int(y * scale), max(8, int(w * scale)), max(8, int(h * scale))
    out = acn.measure_skew(small, sx, sy, sw, sh)
    deg = out.get("deg")
    if deg is None or abs(deg) < AUTO_MIN_DEG:
        return out
    ih, iw = small.shape
    start = crop_to_straight([sx / iw, sy / ih, (sx + sw) / iw, (sy + sh) / ih], (iw, ih), deg)
    rot, W, H = straighten_gray(small, deg)
    box = (int(start[0] * W), int(start[1] * H), max(8, int((start[2] - start[0]) * W)),
           max(8, int((start[3] - start[1]) * H)))
    box = (max(0, min(W - box[2], box[0])), max(0, min(H - box[3], box[1])), box[2], box[3])
    nx, ny, nw, nh, score = acn._refine_box(rot, *box)
    out["straight"] = {"deg": deg, "crop": [round(nx / W, 5), round(ny / H, 5),
                                            round((nx + nw) / W, 5), round((ny + nh) / H, 5)],
                       "edge": round(float(score), 3)}
    return out


def measure_skews(results, paths, workers=None):
    """Haengt jedem Ergebnis ``_skew`` an. ``paths`` = {abs_pfad: id}, ``results`` = {id: result}.
    Fehler bei der Messung machen die Erkennung nicht ungueltig (dann fehlt nur die Angabe)."""
    items = {}
    for path, iid in paths.items():
        r = results.get(iid)
        if r and not r.get("error") and r.get("x") is not None and r.get("width"):
            items[iid] = (path, r["x"], r["y"], r["width"], r["height"])
    if not items:
        return
    with cf.ThreadPoolExecutor(max_workers=workers or min(4, os.cpu_count() or 2)) as ex:
        futs = {ex.submit(_skew_worker, it): iid for iid, it in items.items()}
        for fut in cf.as_completed(futs):
            try:
                results[futs[fut]]["_skew"] = fut.result()
            except Exception:      # noqa: BLE001 - Diagnose, nie fatal
                pass


def _candidates_worker(item):
    path, aspect = item
    acn = _acn()
    img = acn.load_image(path)
    full, small, scale = acn._prepare_detect_gray(img)
    dump = acn.find_best_crop(small, target_ratio=aspect, dump_all=True)
    h, w = small.shape
    out = []
    for c in dump.get("candidates", []):
        out.append({"crop": [c["x"] / w, c["y"] / h,
                             (c["x"] + c["width"]) / w, (c["y"] + c["height"]) / h],
                    "confidence": c.get("confidence"), "method": c.get("method")})
    b = dump.get("best_refined")
    if b:
        out.append({"crop": [b["x"] / w, b["y"] / h,
                             (b["x"] + b["width"]) / w, (b["y"] + b["height"]) / h],
                    "confidence": b.get("confidence"), "method": "refined"})
    return out


DETECT_DIR = "detect"
RAW_KINDS = {"neg": "negative", "pos": "slide"}     # term_<name> in i18n.js
BOX_KEYS = (("x", 0), ("y", 1), ("width", 0), ("height", 1))


def _to_export(r, export, kind):
    """Rechnet ein Ergebnis vom Erkennungsbild auf den Export um (gleiches Seitenverhaeltnis)."""
    size = image_size(export)
    if r.get("x") is not None:
        scale = (size[0] / r["_img_w"], size[1] / r["_img_h"])
        for key, axis in BOX_KEYS:
            r[key] = int(round(r[key] * scale[axis]))
    r["_img_w"], r["_img_h"] = size
    r["input_file"] = export
    r.setdefault("reasons", []).append(_acn().reason("raw_image", _acn().term(kind)))


def _pool_map(fn, items):
    """Verteilt ``fn`` ueber die Erkennungs-Prozesse, Ergebnisse in Reihenfolge der ``items``."""
    with _acn()._process_pool(len(items)) as ex:
        yield from ex.map(fn, items)


def film_slug(name, used):
    """Ordnername je Filmrolle; zwei verschiedene Rollen mit gleichem Namen bleiben getrennt."""
    base = re.sub(r"[^\w.\- ]+", "_", name).strip() or "film"
    slug, n = base, 1
    while used.get(slug, name) != name:
        n += 1
        slug = f"{base}_{n}"
    used[slug] = name
    return slug


class Busy(SessionError):
    def __init__(self):
        super().__init__("err_busy", status=409, busy=True)


class Analyzer:
    """Fuehrt Analysen im Hintergrund aus (immer nur eine gleichzeitig)."""

    def __init__(self, session, emit=None):
        self.session = session
        self.emit = emit or (lambda e: None)
        self.log = collections.deque(maxlen=500)
        self.progress = {"stage": "", "done": 0, "total": 0, "busy": False}
        self._busy = threading.Lock()
        self._thread = None
        self._cand_cache = {}

    # -- Statusmeldungen -----------------------------------------------------

    def report(self, msg):
        msg = str(msg)
        if msg.startswith("PROGRESS "):
            try:
                a, b = msg.split()[1].split("/")
                self.progress.update(done=int(a), total=int(b))
                self.emit({"type": "progress", **self.progress})
            except ValueError:
                pass
            return
        self.log.append(msg)
        self.emit({"type": "log", "line": msg})

    def _stage(self, name, done=0, total=0):
        self.progress.update(stage=name, done=done, total=total)
        self.emit({"type": "progress", **self.progress})

    # -- Start ---------------------------------------------------------------

    def start_analysis(self):
        """Analysiert alle Bilder ohne Ergebnis (Neustart-fest: bereits erkannte bleiben)."""
        ids = [i["id"] for i in self.session.state["images"].values()
               if i.get("status") == "pending"]
        self._run(self._analyze, ids)

    def start_redetect(self, ids, settings):
        if not ids:
            raise SessionError("err_nothing_selected")
        self._run(self._redetect, ids, settings or {})

    def _run(self, fn, *args):
        if not self._busy.acquire(blocking=False):
            raise Busy()
        self.progress["busy"] = True

        def target():
            try:
                fn(*args)
            except Exception as e:      # noqa: BLE001 - Fehler sichtbar machen, nicht sterben
                self.report(f"FEHLER: {e}")
            finally:
                self.progress.update(busy=False, stage="")
                self.emit({"type": "progress", **self.progress})
                self._busy.release()
                self.emit({"type": "state"})

        self._thread = threading.Thread(target=target, daemon=True)
        self._thread.start()

    def wait(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    # -- Analyse --------------------------------------------------------------

    def _prepare_paths(self, ids):
        """Export (falls noetig) und Liefert {abs_export_path: id}."""
        s = self.session
        used, jobs, paths = {}, [], {}
        for iid in ids:
            img = s.image(iid)
            if exp.is_raw(img["path"]):
                if not img.get("export") or not os.path.exists(s.export_path(img) or ""):
                    slug = film_slug(img["film"], used)
                    rel = os.path.join("exports", slug, exp.export_name(
                        os.path.splitext(img["filename"])[0], img["id"]))
                    jobs.append((iid, img["path"], s.path(rel)))
                    s.set_export(iid, rel)
            else:
                s.set_export(iid, os.path.abspath(img["path"]))
        if jobs:
            self._stage("export", 0, len(jobs))
            done = [0]
            failed = {}

            def on_done(iid, out, err):
                done[0] += 1
                self.progress.update(done=done[0])
                self.emit({"type": "progress", **self.progress})
                if err:
                    failed[iid] = err

            converters.export_many(jobs, on_done, s.converter_name)
            for iid, err in failed.items():
                s.image(iid)["export"] = None
                s.apply_detection({iid: {"error": msg("err_export", err)}})
        for iid in ids:
            img = s.image(iid)
            p = s.export_path(img)
            if p and os.path.exists(p):
                paths[os.path.abspath(p)] = iid
        return paths

    def _raw_detect_paths(self, paths):
        """Erkennungsbilder aus dem RAW (``rawdetect``). -> {abs_export_path: (erkennungsbild, polung)}

        Ein Bild, das sich nicht umrechnen laesst (Export im RAW-Entwickler gedreht, RAW unlesbar), fehlt im
        Ergebnis und wird auf dem Export gemessen."""
        from . import rawdetect
        s = self.session
        if not rawdetect.available():
            return {}
        rolls = collections.defaultdict(list)       # Export-Ordner -> [(export, raw, basis)]
        for export, iid in paths.items():
            img = s.image(iid)
            if not exp.is_raw(img["path"]):
                continue
            folder = os.path.dirname(export)
            base = s.path(os.path.join(DETECT_DIR, os.path.basename(folder),
                                       os.path.splitext(os.path.basename(export))[0]))
            rolls[folder].append((export, img["path"], base))
        todo = [(raw, export, base) for items in rolls.values() for export, raw, base in items
                if not rawdetect.cached(base, raw)]
        if todo:
            self._stage("detect", 0, len(todo))
            for n, _ in enumerate(_pool_map(rawdetect.write, todo), 1):
                self.report(f"PROGRESS {n}/{len(todo)}")
        out = {}
        for folder, items in rolls.items():
            items = [it for it in items if rawdetect.cached(it[2], it[1])]
            pol = rawdetect.settle([base for _, _, base in items])
            name = os.path.basename(folder)
            if pol is None:
                self.report(f"RAW-Erkennungsbild fuer {name} nicht moeglich, nutze den Export")
                continue
            self.report(f"Erkennung auf dem RAW: {name} ({pol}), {len(items)} von {len(rolls[folder])} Bildern")
            for export, _, base in items:
                out[export] = (os.path.abspath(rawdetect.path_for(base, pol)), pol)
        return out

    def _known_sizes(self, paths, fmt):
        """Vorwissen je Rolle, wie ``compute_batch`` sie nennt (Ordner der Bilder). paths: {erkennungsbild: id}"""
        if fmt != known_rolls.FORMAT:
            return {}
        rolls = collections.defaultdict(list)
        for path, iid in paths.items():
            rolls[os.path.basename(os.path.dirname(path))].append(self.session.image(iid))
        sizes = {roll: known_rolls.suggest(self.session, images) for roll, images in rolls.items()}
        return {roll: size for roll, size in sizes.items() if size}

    def _batch(self, paths, fmt, units):
        """``compute_batch`` ueber die Erkennungsbilder; Ergebnisse in Pixeln des Exports. -> (batch, {id: ergebnis})"""
        s = self.session
        # nur Kleinbild: dort ist das Erkennungsbild gemessen, andere Formate laufen wie bisher ueber den Export
        raw = self._raw_detect_paths(paths) if fmt == _acn().EDGES_FORMAT else {}
        used = {raw[p][0] if p in raw else p: p for p in paths}     # Erkennungsbild -> Export
        self._stage("detect", 0, units)
        batch = _acn().compute_batch(list(used), s.state["settings"]["t_yellow"], False, fmt, report=self.report,
                                     known=self._known_sizes({p: paths[export] for p, export in used.items()}, fmt))
        results = {}
        for r in batch["results"]:
            export = used.get(os.path.abspath(r["input_file"]))
            if export is None:
                continue
            if export in raw:
                _to_export(r, export, RAW_KINDS[raw[export][1]])
            results[paths[export]] = r
        return batch, results

    def _analyze(self, ids):
        s = self.session
        if not ids:
            s.mark_analysis_done()
            return
        acn = _acn()
        paths = self._prepare_paths(ids)
        st = s.state["settings"]
        batch, results = self._batch(paths, st.get("format", "35mm"), 2 * max(len(paths), 1))
        for path, iid in paths.items():
            results.setdefault(iid, {"error": msg("err_no_result")})
        aspects = {k: v["aspect_ratio"] for k, v in batch["film_aspects"].items()}
        self._stage("skew", 0, 0)          # Tilt-Erkennung und korrigierte Erkennung
        measure_skews(results, paths)
        s.apply_detection(results, aspects, batch.get("film_scales"))
        s.mark_analysis_done()

    # -- Neu-Erkennung ---------------------------------------------------------

    def _redetect(self, ids, settings):
        s = self.session
        acn = _acn()
        paths = self._prepare_paths(ids)
        overrides = any(settings.get(k) not in (None, False, "")
                        for k in ("aspect_ratio", "film_border_level",
                                  "no_aspect_penalty", "skip_refine"))
        results = {}
        if overrides:
            self._stage("detect", 0, max(len(paths), 1))
            fmt = settings.get("format") or s.state["settings"].get("format", "35mm")
            items = []
            for path, iid in paths.items():
                img = s.image(iid)
                aspect = (float(settings["aspect_ratio"])
                          if settings.get("aspect_ratio")
                          else s.state.get("film_aspects", {}).get(img["film"])
                          or acn.ASPECT_RATIOS.get(fmt, 1.5))
                fbl = (float(settings["film_border_level"])
                       if settings.get("film_border_level") not in (None, "") else None)
                items.append((path, aspect, fbl, bool(settings.get("no_aspect_penalty")),
                              bool(settings.get("skip_refine"))))
            done = 0
            with acn._process_pool(len(items)) as ex:
                futs = {ex.submit(_single_worker, it): it[0] for it in items}
                for fut in cf.as_completed(futs):
                    done += 1
                    self.report(f"PROGRESS {done}/{len(items)}")
                    path = futs[fut]
                    try:
                        results[paths[path]] = fut.result()
                    except FileNotFoundError:       # so meldet die Erkennung ein unlesbares Bild
                        results[paths[path]] = {"error": msg("err_unreadable")}
                    except Exception as e:      # noqa: BLE001
                        results[paths[path]] = {"error": str(e)}
        else:
            fmt = settings.get("format") or s.state["settings"].get("format", "35mm")
            results = self._batch(paths, fmt, max(len(paths), 1))[1]
        measure_skews(results, paths)
        s.set_proposals(results, settings)

    # -- Kandidaten fuer den Editor ------------------------------------------

    def candidates(self, iid):
        """Alle Kandidaten der Strategien (normalisiert), fuer die Overlays im Editor."""
        if iid in self._cand_cache:
            return self._cand_cache[iid]
        s = self.session
        img = s.image(iid)
        path = s.export_path(img)
        if not path or not os.path.exists(path):
            raise SessionError("err_no_export", status=404)
        acn = _acn()
        fmt = s.state["settings"].get("format", "35mm")
        aspect = (s.state.get("film_aspects", {}).get(img["film"])
                  or acn.ASPECT_RATIOS.get(fmt, 1.5))
        out = _candidates_worker((path, aspect))
        out = sorted((c for c in out if c["confidence"] is not None),
                     key=lambda c: -c["confidence"])[:8]
        for c in out:
            c["crop"] = [round(min(1.0, max(0.0, v)), 5) for v in c["crop"]]
        self._cand_cache[iid] = out
        return out


def measure_size(path):
    """Groesse eines Exports wie die Erkennung sie sieht."""
    return image_size(path)
