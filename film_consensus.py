"""Rollen-Konsens: alle Bilder einer Rolle bekommen dieselbe Rahmengroesse, je Bild wird nur die Lage geloest.

Grundannahme: ein Ordner = eine Rolle, gleiche Kamera, gleicher Abstand; lange und kurze Bildkante sind ueber
die Rolle nahezu konstant (gemessen MAD ~10 px). Der Median ueberlebt mehr als die Haelfte Fehldetektionen;
damit verschwinden die Totalausfaelle (halber Frame, Nachbarframe).

    rohe Boxen je Bild
      1  roll_sizes      Groesse je Rolle, Rollen gleichen Formats gruppiert
      2  use_scale       gemessener Perforationstakt ersetzt die Groesse
      3  clamp_to_known  zu grosse Rollen auf das Mass bekannter Rollen derselben Kamera, sonst
         clamp_to_pool   auf das Mass der anderen Rollen
      4  start_boxes     Groesse, Ausrichtung und Lage je Bild
      5  fit_boxes       an die Kanten im Bild einpassen, danach rate_image: Konfidenz und Gruende

Dieses Modul rechnet nur; Bilder laedt der Aufrufer (``fit``, ``resolve_format`` in kader.py).
"""
from collections import defaultdict

from crop_reasons import reason, term
from film_scale import PITCH_MM

BUCKET_TOL = 0.08           # Rollen, deren Seitenverhaeltnis hoechstens so weit auseinanderliegt, sind ein Format
MIN_POOL_SUPPORT = 10       # Bilder aus ANDEREN Rollen, damit der Pool zaehlt
CLAMP_TOL = 1.03            # so viel groesser als der Pool darf eine Rolle sein
MIN_ROLL = 3                # darunter gibt es ohne Takt keinen verlaesslichen Median
GOOD_SIZE = 0.15            # Groesse nah am Konsens: zaehlt fuer die uebliche Lage
SIZE_OK = 0.20              # Groesse passt noch: Lage und Ausrichtung der Detektion gelten
POS_OK = 0.12               # so weit darf die Mitte von der ueblichen Lage abweichen (Anteil der Bildseite)
SQUARE_IMAGE = 0.1          # Bild mit fast gleich langen Seiten: seine Ausrichtung sagt nichts


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return 0.0
    m = n // 2
    return xs[m] if n % 2 else 0.5 * (xs[m - 1] + xs[m])


def _cluster_center(vals, rel_band=0.035):
    """Median des groessten eng beieinander liegenden Clusters.

    Robuster als der Median, wenn die Fehler einseitig streuen: eine
    fehldetektierte Teilfläche macht den Crop fast immer *kleiner*, nie
    groesser. Der echte Frame liegt als dichter Haufen vor (GT-MAD ~7px),
    die Fehldetektionen als breiter Schweif darunter.
    """
    vals = sorted(vals)
    if len(vals) <= 2:
        return median(vals)
    band = rel_band * median(vals)
    best_i, best_j = 0, 0
    j = 0
    for i in range(len(vals)):
        if j < i:
            j = i
        while j + 1 < len(vals) and vals[j + 1] - vals[i] <= band:
            j += 1
        if j - i > best_j - best_i:
            best_i, best_j = i, j
    return median(vals[best_i:best_j + 1])


# Massstab aus der Perforation (film_scale.py). Physik: Lochabstand 4,7625 mm, Rahmen 36 x 24 mm. Gemessen an 52 Rollen mit
# Referenz: darktable-Crops 35.99 x 23.95 mm (= 36 x 24), Handcrops (Film 27-35) 36.81 x 24.40 mm (etwa 0.4 mm je Seite
# weiter aussen). CROP_MM ist deshalb die *Konvention* (lange, kurze Kante in mm), nicht die Physik; der Mittelwert liegt
# bei beiden Referenzsaetzen innerhalb der 60-px-Toleranz.
SCALE_CFG = {
    "enabled": True,
    "min_score": 0.30,           # Autokorrelations-Score, ab dem der Takt gilt
    "small_extra": 0.20,         # Zuschlag fuer Rollen mit < 3 Bildern (weniger Bilder, weniger Evidenz fuer den Takt)
    "agree_max": 0.02,           # Haelften der Rolle duerfen hoechstens so weit auseinanderliegen, sonst gilt der Takt nicht
                                 # (62 Rollen: groesste Abweichung einer richtigen Messung 0,0104, kleinste Fehlmessung 0,0326)
    "agree_strong": 0.002,       # so genau bestaetigt, dass der Takt auch ohne hohen Score gilt
    "no_scale_conf": 0.5,        # Konfidenz-Faktor fuer Rollen ohne bestaetigten Takt (Groesse kommt dort aus dem Pool)
    "crop_mm": (36.2, 24.1),     # (lang, kurz) der gewuenschten Crop-Groesse (Sweep 36.0-36.8: bester Wert auf beiden Referenzsaetzen)
    "square_aspect": 1.037,      # quadratisch belichteter 35-mm-Film (Film 29/31: 24.9 x 24.0 mm)
    "adapt": 0,                  # >0: Rollengroesse per Kantenevidenz um hoechstens so viele px nachfuehren (Zweitdurchlauf)
    "adapt_min_n": 6,
    "adapt_min_px": 4,
    "hypothesis": True,          # bei unklarem Seitenverhaeltnis 3:2 gegen quadratisch per Kantenevidenz pruefen
}


def scale_accepted(sc, n):
    """Gilt der gemessene Takt als Massstab fuer diese Rolle?

    Entscheidend ist nicht die Peakhoehe, sondern ob die Rolle ihre eigene Messung bestaetigt: die Bilder werden in
    zwei Haelften geteilt und getrennt gemessen ("agree" = relativer Abstand beider Ergebnisse). Auf 62 Rollen liegt
    die Wiederholbarkeit im Median bei 0,13 %, der Fehler gegen die Referenz-Crops dagegen bei 1,0 % - die Peakhoehe
    trennt richtige von falschen Messungen schlecht, die Uebereinstimmung gut.
    """
    cfg = SCALE_CFG
    if not (cfg["enabled"] and sc and sc.get("pitch_frac")):
        return False
    agree = sc.get("agree")
    if agree is not None and agree > cfg["agree_max"]:
        return False          # die Rolle widerspricht sich selbst (beobachtet bei Fremdmustern im Filmhalter)
    if agree is not None and agree < cfg["agree_strong"]:
        return True           # doppelt bestaetigt, auch ohne hohen Peak
    return sc.get("score", 0) >= cfg["min_score"] + (0.0 if n >= 3 else cfg["small_extra"])


# Rollen-Verlaessligkeit (Konfidenz-Faktor, siehe _roll_factor). Auf 1662 Referenzen aus 62 Rollen
# (darktable-Crops aus den Sidecars, tools/eval_darktable_crops.py) haengt die Trefferquote stark an drei
# Rollen-Eigenschaften, die die Bild-Konfidenz nicht sieht:
#   film_trust  Streuung der Roh-Groessen der Rolle: < 0.6 -> 0-35 % Treffer, 0.7-0.8 -> 72 %, >= 0.9 -> 97 %
#   clamp       wie stark der Cross-Film-Abgleich die Rollengroesse nach unten ziehen musste: > 6 % -> 22 % Treffer
#   aspect_dev  Abweichung des Konsens-Seitenverhaeltnisses vom gemessenen: < 2 % -> 86 %, 5-10 % -> 36 %
# Die Rampen sind bewusst grob (Sweep aller Stuetzstellen aendert AUC/Praezision kaum).
ROLL_TRUST = (0.55, 0.85, 0.15)     # Faktor 0.15 bei Vertrauen <= 0.55, linear bis 1.0 ab 0.85
ROLL_CLAMP = (0.03, 0.07, 0.4)      # kein Abzug bis 3 % Abgleich, linear bis Faktor 0.4 ab 7 %
ROLL_ASPECT = (0.03, 0.10, 0.4)     # kein Abzug bis 3 % Abweichung, linear bis Faktor 0.4 ab 10 %
ROLL_SCALE = (0.30, 0.60, 0.6, 1.0)  # Rollen mit Massstab: Faktor 0.6 bei Takt-Score 0.30, 1.0 ab 0.60


def _ramp(x, x0, x1, y0, y1):
    """Stueckweise linear: y0 bis x0, y1 ab x1, dazwischen linear."""
    if x1 == x0:
        return y1 if x >= x1 else y0
    t = min(1.0, max(0.0, (x - x0) / (x1 - x0)))
    return y0 + (y1 - y0) * t


def roll_reliability(film_trust, clamp, aspect_dev):
    """Faktor 0.06-1 fuer die Konfidenz aller Bilder einer Rolle (1 = unauffaellig)."""
    t0, t1, tmin = ROLL_TRUST
    c0, c1, cmin = ROLL_CLAMP
    a0, a1, amin = ROLL_ASPECT
    return (_ramp(film_trust, t0, t1, tmin, 1.0)
            * _ramp(max(clamp, 0.0), c0, c1, 1.0, cmin)
            * _ramp(aspect_dev, a0, a1, 1.0, amin))


# ─── 1: Groesse je Rolle ──────────────────────────────────────────────────────

def _long_short(r):
    w, h = r["_raw"]["width"], r["_raw"]["height"]
    return max(w, h), min(w, h)


def roll_sizes(results, film_scales, known):
    """Rohe Konsens-Groesse je Rolle: {rolle: werte}. Zu kleine Rollen ohne Takt fehlen."""
    by_film = defaultdict(list)
    for r in results:
        raw = r.get("_raw") or {}
        if raw.get("width") and raw.get("height"):
            by_film[r["film"]].append(r)

    rolls = {}
    for film, rs in by_film.items():
        # mit Perforationstakt oder bekannter Groesse genuegt auch ein Bild
        if len(rs) < MIN_ROLL and film not in known and not scale_accepted(film_scales.get(film), len(rs)):
            continue

        # Lange/kurze Kante getrennt: eine Rolle kann Hoch- UND Querformat
        # mischen (Kamera pro Aufnahme gedreht).
        longs, shorts = map(list, zip(*map(_long_short, rs)))
        long_px, short_px = _cluster_center(longs), _cluster_center(shorts)
        aspect = rs[0].get("film_aspect") or (long_px / max(short_px, 1))
        rolls[film] = {
            "rs": rs, "n": len(rs), "longs": longs, "shorts": shorts,
            "long_px": long_px, "short_px": short_px,
            "raw_long_px": long_px, "raw_short_px": short_px,
            "bucket_aspect": max(aspect, 1.0 / aspect), "phys": None, "known": known.get(film),
        }
    _group_formats(rolls)
    return rolls


def _group_formats(rolls):
    """Rollen nach Seitenverhaeltnis sortiert zu Ketten zusammenfassen, statt in ein festes Raster zu runden (das
    verteilt zwei fast gleiche Werte auf verschiedene Gruppen, z. B. 1.027 und 1.081 bei 0.1-Rasterung)."""
    bucket, prev = -1, None
    for roll in sorted(rolls.values(), key=lambda s: s["bucket_aspect"]):
        aspect = roll["bucket_aspect"]
        if prev is None or abs(aspect - prev) / prev > BUCKET_TOL:
            bucket += 1
        roll["bucket"] = bucket
        prev = aspect


# ─── 2: Massstab ──────────────────────────────────────────────────────────────

def use_scale(rolls, film_scales, resolve_format, report):
    """Rollen mit gemessenem Perforationstakt bekommen ihre Groesse aus der Physik.

    Der Takt (4,7625 mm) ist eine Konstante des Films; die Pixelgroesse des Rahmens ist damit fuer die Rolle in mm
    bekannt, ohne Stichprobe und ohne den Pool der anderen Rollen (dessen Cluster kippt schon bei einer weiteren Rolle)."""
    long_mm, short_mm = SCALE_CFG["crop_mm"]
    for film, roll in rolls.items():
        sc = film_scales.get(film)
        if not scale_accepted(sc, roll["n"]):
            continue
        first = roll["rs"][0]
        pitch_px = sc["pitch_frac"] * max(first["_img_w"], first["_img_h"])
        mm_px = pitch_px / PITCH_MM
        fmt, why = resolve_format(roll["rs"], mm_px, roll["bucket_aspect"], roll["raw_long_px"])
        short_px = short_mm * mm_px
        long_px = long_mm * mm_px if fmt == "3:2" else short_px * SCALE_CFG["square_aspect"]
        roll["phys"] = {"score": sc["score"], "agree": sc.get("agree")}
        roll["long_px"], roll["short_px"] = long_px, short_px
        roll["bucket_aspect"] = long_px / short_px
        roll["bucket"] = ("phys", fmt)
        report(f"BATCHINFO scale film={film!r} pitch={pitch_px:.1f}px score={sc['score']:.2f} "
               f"format={fmt} ({why}) -> {long_px:.0f}x{short_px:.0f}px "
               f"(roh {roll['raw_long_px']:.0f}x{roll['raw_short_px']:.0f})")


# ─── 3: Abgleich mit den anderen Rollen ───────────────────────────────────────

def clamp_to_known(rolls, report):
    """Rollen ohne Takt nach oben deckeln: auf das Mass fertig gepruefter Rollen derselben Kamera
    (companion/known_rolls.py). Zu wenige Bilder fuer einen Median: das bekannte Mass gilt ganz."""
    for film, roll in rolls.items():
        if roll["phys"] or not roll["known"]:
            continue
        first = roll["rs"][0]
        image = max(first["_img_w"], first["_img_h"])
        for side, part in zip(("long", "short"), roll["known"]):
            size, limit = roll[side + "_px"], part * image
            if size > limit * CLAMP_TOL or roll["n"] < MIN_ROLL:
                report(f"BATCHINFO known_size film={film!r} {side} {size:.0f}->{limit:.0f}")
                roll[side + "_px"] = limit


def clamp_to_pool(rolls, report):
    """Rollen ohne Takt nach oben deckeln: auf das Mass der uebrigen Rollen desselben Formats.

    Grundannahme (Nutzer): dieselbe Digitalisierungs-Rigg fuer alle Rollen -> gleiches Seitenverhaeltnis heisst (fast)
    gleiche Bildgroesse in Pixeln. Liegt eine Rolle deutlich darueber, ist ihre Rohverteilung vermutlich systematisch
    zu gross (beobachtet: die Kantensuche rutscht auf eine staerkere, aber falsche Kante - Nachbarframe/Filmhalter
    statt Bildrand). Ein kleinerer eigener Wert bleibt: Fehldetektionen verkleinern typischerweise, das faengt schon
    _cluster_center() ab."""
    for film, roll in rolls.items():
        if roll["phys"] or roll["known"]:
            continue                    # Groesse steht aus der Physik oder aus bekannten Rollen fest
        pool = {f: other for f, other in rolls.items() if f != film and other["bucket"] == roll["bucket"]}
        support = sum(other["n"] for other in pool.values())
        if support < MIN_POOL_SUPPORT:
            continue
        for side in ("long", "short"):
            limit = _cluster_center([v for other in pool.values() for v in other[side + "s"]])
            size = roll[side + "_px"]
            if size > limit * CLAMP_TOL:
                report(f"BATCHINFO consensus_clamp film={film!r} {side} {size:.0f}->{limit:.0f} "
                       f"(Pool {support} Bilder aus {sorted(pool)})")
                roll[side + "_px"] = limit


# ─── 4: Startbox je Bild ──────────────────────────────────────────────────────

def _near(r, roll, tol):
    """Liegt die Groesse der Detektion hoechstens ``tol`` neben dem Konsens?"""
    long_px, short_px = _long_short(r)
    return (abs(long_px - roll["long_px"]) <= tol * roll["long_px"]
            and abs(short_px - roll["short_px"]) <= tol * roll["short_px"])


def _center(r):
    raw = r["_raw"]
    return raw["x"] + raw["width"] / 2, raw["y"] + raw["height"] / 2


def _describe(roll):
    """Streuung, Verlaesslichkeit, uebliche Ausrichtung und Lage einer Rolle."""
    # Streuung um den eigenen Mittelpunkt der Detektionen (mit Takt ist long_px nicht mehr aus ihnen abgeleitet)
    own = "raw_" if roll["phys"] else ""
    mid_long, mid_short = roll[own + "long_px"], roll[own + "short_px"]
    roll["mad_long"] = median([abs(v - mid_long) for v in roll["longs"]])
    roll["mad_short"] = median([abs(v - mid_short) for v in roll["shorts"]])
    spread = roll["mad_long"] / max(mid_long, 1) + roll["mad_short"] / max(mid_short, 1)
    roll["film_trust"] = max(0.4, 1.0 - spread * 2) * min(1.0, roll["n"] / 8.0)

    # Mehrheit der Detektionen: fuer Ausreisser ist die eigene Ausrichtung nicht vertrauenswuerdig
    wide = sum(1 for r in roll["rs"] if r["_raw"]["width"] >= r["_raw"]["height"])
    roll["landscape"] = wide * 2 >= roll["n"]

    # Relativ-Zentrum der "guten" Detektionen als Positions-Prior fuer die Ausreisser
    good = [(_center(r), r) for r in roll["rs"] if _near(r, roll, GOOD_SIZE)]
    roll["center"] = (median([c[0] / r["_img_w"] for c, r in good]),
                      median([c[1] / r["_img_h"] for c, r in good])) if good else None


def _is_portrait(r, roll, size_ok):
    """Das Bild entscheidet: auf 209 Referenzbildern stimmt die Crop-Orientierung in 208 Faellen mit der des Bildes
    ueberein (die Einzeldetektion lag in 12 Faellen falsch: Querformat-Box in Hochformatbild). Nur bei fast
    quadratischem Bild (Mittelformat 6x6) zaehlt die Detektion bzw. die Rolle."""
    iw, ih = r["_img_w"], r["_img_h"]
    if abs(iw - ih) > SQUARE_IMAGE * max(iw, ih):
        return ih > iw
    if size_ok:
        return r["_raw"]["height"] > r["_raw"]["width"]
    return not roll["landscape"]


def _box_at(cx, cy, w, h, size):
    """Kasten w x h um (cx, cy), in das Bild geschoben."""
    iw, ih = size
    w, h = min(w, iw), min(h, ih)
    return int(round(max(0, min(iw - w, cx - w / 2)))), int(round(max(0, min(ih - h, cy - h / 2)))), w, h


def start_boxes(rolls):
    """Startbox je Bild ueber alle Rollen: [{"r", "roll", "box", "portrait"}]."""
    plans = []
    for roll in rolls.values():
        _describe(roll)
        for r in roll["rs"]:
            size = r["_img_w"], r["_img_h"]
            size_ok = _near(r, roll, SIZE_OK)
            portrait = _is_portrait(r, roll, size_ok)
            long_px, short_px = int(round(roll["long_px"])), int(round(roll["short_px"]))
            w, h = (short_px, long_px) if portrait else (long_px, short_px)

            center, usual = _center(r), roll["center"]
            pos_ok = usual is None or all(abs(c / s - u) < POS_OK for c, s, u in zip(center, size, usual))
            if usual is not None and not (size_ok and pos_ok):
                center = usual[0] * size[0], usual[1] * size[1]
            plans.append({"r": r, "roll": roll, "portrait": portrait, "box": _box_at(*center, w, h, size)})
    return plans


# ─── 5: Einpassen und bewerten ────────────────────────────────────────────────

def fit_boxes(plans, fit, report):
    """Passt die Startboxen an die Kanten im Bild ein (``p["fit"]`` = x, y, w, h, Kantenschaerfe) und legt je Rolle
    die Evidenz ab: wie scharf die Kanten sind und wie weit sie den Rahmen verschieben mussten. Stimmt die Groesse
    fuer die Rolle, liegen die Kanten ohne Zug in dieselbe Richtung."""
    report(f"BATCHINFO consensus_refine={len(plans)}")
    pulls = defaultdict(list)
    for p, res in zip(plans, fit([(p["r"]["input_file"], *p["box"]) for p in plans])):
        p["fit"] = tuple(res)
        pulls[p["r"]["film"]].append((res[4], res[2] - p["box"][2], res[3] - p["box"][3]))
    for p in plans:
        edge, dw, dh = (median(list(v)) for v in zip(*pulls[p["r"]["film"]]))
        p["roll"].update(edge=edge, pull=(dw, dh))
    if SCALE_CFG["adapt"]:
        _adapt_sizes(plans, fit, report)


def _adapt_sizes(plans, fit, report):
    """Zweiter Durchlauf (Evidenz ueber die Rolle aufsummieren): zieht das Einpassen die Kanten bei den meisten Bildern
    einer Rolle in dieselbe Richtung, ist die Physik-Groesse fuer diese Rolle zu gross/klein. Die Groesse wird dann um
    den Median dieses Zugs angepasst (hoechstens "adapt" px) und noch einmal eingepasst."""
    limit = SCALE_CFG["adapt"]
    redo = []
    for p in plans:
        roll = p["roll"]
        if not roll["phys"] or roll["n"] < SCALE_CFG["adapt_min_n"]:
            continue
        dw, dh = (max(-limit, min(limit, v)) for v in roll["pull"])
        if max(abs(dw), abs(dh)) < SCALE_CFG["adapt_min_px"]:
            continue
        # Mitte wie eingepasst, Groesse = Startgroesse + Zug der Rolle
        fx, fy, fw, fh, _ = p["fit"]
        w, h = int(round(p["box"][2] + dw)), int(round(p["box"][3] + dh))
        p["box"] = _box_at(fx + fw / 2, fy + fh / 2, w, h, (p["r"]["_img_w"], p["r"]["_img_h"]))
        redo.append(p)
    if not redo:
        return
    for p, res in zip(redo, fit([(p["r"]["input_file"], *p["box"]) for p in redo])):
        p["fit"] = tuple(res)
    report(f"BATCHINFO scale_adapt rollen={len({p['r']['film'] for p in redo})} bilder={len(redo)}")


def _exposure_factor(contrast):
    """Unterbelichtete/kontrastarme Aufnahmen: Pass A findet dort kaum oder keine Bild/Rand-Grenze (siehe
    measure_image_aspect), was auch die Kantensuche unzuverlaessig macht - selbst bei hohem Groessen-/Kanten-Score.
    Ohne Bezug zu einer Referenz gibt es kein anderes Signal dafuer; die Konfidenz wird daher gedeckelt, statt den
    (moeglicherweise falschen) Crop als sicher zu markieren."""
    if contrast is None:
        return 0.45
    return min(1.0, max(0.45, 0.45 + 0.55 * (float(contrast) - 8) / 22))


def _roll_factor(roll):
    """Rollen-Verlaesslichkeit (siehe ROLL_* oben): (Faktor, Umfang des Abgleichs, Abweichung vom Seitenverhaeltnis)."""
    long_px, short_px = roll["long_px"], roll["short_px"]
    raw_long, raw_short = roll["raw_long_px"], roll["raw_short_px"]
    clamp = max((raw_long - long_px) / max(raw_long, 1.0), (raw_short - short_px) / max(raw_short, 1.0), 0.0)
    aspect_dev = abs(long_px / max(short_px, 1.0) - roll["bucket_aspect"]) / roll["bucket_aspect"]
    phys = roll["phys"]
    if not phys:
        # Ohne bestaetigten Massstab kommt die Groesse aus dem Pool der uebrigen Rollen. Der kann fuer eine ganze
        # Rolle gleichmaessig danebenliegen, ohne dass Streuung oder Kantenschaerfe das zeigen (gemessen auf 62
        # Rollen: 41 % Treffer gegen 93 %, und 61 % statt 96 % der Gruenen richtig) - daher gedeckelt.
        factor = roll_reliability(roll["film_trust"], clamp, aspect_dev) * SCALE_CFG["no_scale_conf"]
        return factor, clamp, aspect_dev

    # Groesse aus dem Perforationstakt: Streuung/Abgleich/Seitenverhaeltnis der Roh-Detektionen sagen nichts mehr
    # ueber die Rollengroesse, sondern die Guete der Takt-Messung. Hat die Rolle ihren Takt auf beiden Haelften
    # bestaetigt, ist das die staerkere Evidenz und die Peakhoehe zaehlt nicht mehr.
    if phys["agree"] is not None and phys["agree"] < SCALE_CFG["agree_strong"]:
        return 1.0, clamp, aspect_dev
    return _ramp(phys["score"], *ROLL_SCALE), clamp, aspect_dev


def _roll_reasons(roll, factor, clamp, aspect_dev):
    """Warum die Rolle die Konfidenz senkt."""
    if factor >= 1.0:
        return []
    weak = []
    if roll["film_trust"] < ROLL_TRUST[1]:
        weak.append(reason("roll_spread", f"{roll['film_trust']:.2f}"))
    if clamp > ROLL_CLAMP[0]:
        weak.append(reason("roll_clamp", f"{clamp * 100:.0f}"))
    if aspect_dev > ROLL_ASPECT[0]:
        weak.append(reason("roll_aspect", f"{aspect_dev * 100:.0f}"))
    return [reason("roll_unsure", f"{factor:.2f}")] + (weak or [reason("roll_vague")])


def rate_image(p):
    """Traegt Crop, Konfidenz und Gruende in das Ergebnis des Bildes ein.

    Konfidenz: Groessenuebereinstimmung mit dem Rollen-Konsens und Kantenklarheit, gedeckelt durch den
    Belichtungsfaktor (kontrastarme/unterbelichtete Bilder: die Kantensuche ist dort unzuverlaessig, auch bei hohem
    Groessen-/Kanten-Score).
    Geschichte: Mit 98 Referenzen (7 Filme) drueckte der Belichtungsdeckel richtige Crops nach gelb/rot ohne
    Praezisionsgewinn und wurde entfernt (Version size+edge-v2). Mit allen 209 Testfotos (9 Filme, alle von Hand
    gecroppt) kehrt sich das um: bei den Produktionsschwellen (gruen >= 0.5) sinken die falschen Gruenen von 11 auf 1
    (139 statt 183 Gruene, Praezision 94.0 % -> 99.3 %; AUC 0.813 -> 0.848, ohne Film 34 0.802 -> 0.871).
    Nachvollziehbar mit: tools/calibrate.py --loo --from-json <eval-Rohdaten>
    Version v4 (Rollen-Verlaesslichkeit, siehe ROLL_*): dazu 1662 darktable-Crops aus 62 weiteren Rollen
    (tools/eval_darktable_crops.py). Dort waren 18 % der Gruenen falsch (Praezision 79.7 %), obwohl die Bild-Konfidenz
    hoch war, weil ganze Rollen falsch lagen (falsches Seitenverhaeltnis aus Pass A, uneinheitliche Groessen).
    Mit dem Faktor: AUC 0.74 -> 0.85, Praezision der Gruenen 91.8 %; auf den 209 Handcrops unveraendert (99.3 %)."""
    r, roll, phys = p["r"], p["roll"], p["roll"]["phys"]
    x, y, w, h, edge_score = p["fit"]
    r["x"], r["y"], r["width"], r["height"] = x, y, w, h
    r["orientation"] = "Portrait" if p["portrait"] else "Landscape"

    long_px, short_px = roll["long_px"], roll["short_px"]
    own_long, own_short = _long_short(r)
    size_dev = abs(own_long - long_px) / max(long_px, 1) + abs(own_short - short_px) / max(short_px, 1)
    size_agree = max(0.0, 1.0 - size_dev)
    contrast = r.get("_exposure_contrast")
    exposure_factor = _exposure_factor(contrast)
    roll_factor, clamp, aspect_dev = _roll_factor(roll)
    conf = (0.5 * size_agree + 0.5 * edge_score) * exposure_factor * roll_factor

    r["confidence"] = float(round(min(1.0, max(0.0, conf)), 3))
    r["conf_formula"] = "size+edge*exposure*roll-v4"
    # Fuer die Konfidenz-Kalibrierung (tools/calibrate.py): die Einzelfaktoren unveraendert mitgeben
    r["_conf_parts"] = {
        "size_agree": round(size_agree, 4),
        "edge_score": round(float(edge_score), 4),
        "film_trust": round(roll["film_trust"], 4),
        "exposure_factor": round(exposure_factor, 4),
        "roll_factor": round(roll_factor, 4),
    }
    r["_roll_evidence"] = {"edge": round(roll["edge"], 4), "pull": round(max(map(abs, roll["pull"])), 2),
                           "phys": bool(phys), "takt": round(phys["score"], 3) if phys else None,
                           "agree": phys["agree"] if phys else None,
                           "d_w": int(w - p["box"][2]), "d_h": int(h - p["box"][3])}

    why = r.setdefault("reasons", [])
    why.extend(_roll_reasons(roll, roll_factor, clamp, aspect_dev))
    if exposure_factor < 1.0:
        why.append(reason("low_contrast", term("unknown") if contrast is None else int(contrast),
                          f"{exposure_factor:.2f}"))
    why.append(reason("consensus", int(long_px), int(short_px), roll["n"], int(roll["mad_long"]),
                      int(roll["mad_short"])))


def apply(results, film_scales, fit, resolve_format, report, known=None):
    """Alle Schritte; aendert ``results``. Bilder zu kleiner Rollen bleiben, wie sie sind.

    fit(items)                                   [(datei, x, y, w, h)] -> [(x, y, w, h, kantenschaerfe)]
    resolve_format(rs, mm_px, aspect, long_px)   -> ("3:2" | "square", Begruendung)
    known    {rolle: (lange, kurze Kante) als Anteil der langen Bildkante}"""
    rolls = roll_sizes(results, film_scales, known or {})
    use_scale(rolls, film_scales, resolve_format, report)
    clamp_to_known(rolls, report)
    clamp_to_pool(rolls, report)
    plans = start_boxes(rolls)
    if not plans:
        return
    fit_boxes(plans, fit, report)
    for p in plans:
        rate_image(p)
