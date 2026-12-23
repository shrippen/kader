"""Umrechnen zwischen Original und geradegestelltem Bild. Kennt weder Sitzung noch Ziel.

    Original w x h          geradegestellt W x H (darktable,      gleich gross w x h (RawTherapee:
    Inhalt um deg im        Kopien, Web-Oberflaeche):             die Ecken fallen weg)
    Uhrzeigersinn schief    die ganze gedrehte Flaeche

``deg``: gemessene Schraeglage, + = Inhalt im Uhrzeigersinn verdreht. Gedreht wird immer um die Bildmitte.
"""
import math


def straight_size(size, deg):
    """Groesse der geradegestellten Flaeche = Bounding-Box des gedrehten Bildes.
    Entspricht der Ausgabe von darktables Modul "Drehen und Perspektive" (ashift) ohne
    Zuschnitt (Rotation 5 Grad auf 1333x2000 ergibt dort 1502x2108)."""
    w, h = size
    t = math.radians(abs(deg))
    return (w * math.cos(t) + h * math.sin(t), h * math.cos(t) + w * math.sin(t))


def _rot(dx, dy, deg_cw):
    t = math.radians(deg_cw)
    return dx * math.cos(t) - dy * math.sin(t), dx * math.sin(t) + dy * math.cos(t)


def crop_to_straight(crop, size, deg):
    """Crop [l,t,r,b] im Original -> im geradegestellten Bild (Mitte mitdrehen, Groesse behalten).

    ``deg`` = gemessene Schraeglage (+ = Bildinhalt im Uhrzeigersinn verdreht); die
    Korrektur dreht den Inhalt um ``deg`` gegen den Uhrzeigersinn."""
    w, h = size
    W, H = straight_size(size, deg)
    l, t, r, b = crop
    dx, dy = _rot((l + r) / 2 * w - w / 2, (t + b) / 2 * h - h / 2, -deg)
    cw, ch = (r - l) * w, (b - t) * h
    return fit_box(W / 2 + dx, H / 2 + dy, cw, ch, W, H)


def crop_from_straight(crop, size, deg):
    """Umkehrung von :func:`crop_to_straight`."""
    w, h = size
    W, H = straight_size(size, deg)
    l, t, r, b = crop
    dx, dy = _rot((l + r) / 2 * W - W / 2, (t + b) / 2 * H - H / 2, deg)
    cw, ch = (r - l) * W, (b - t) * H
    return fit_box(w / 2 + dx, h / 2 + dy, cw, ch, w, h)


def point_to_straight(pt, size, deg):
    """Punkt [x, y] (normiert im Original) -> normiert im geradegestellten Bild."""
    w, h = size
    W, H = straight_size(size, deg)
    dx, dy = _rot(pt[0] * w - w / 2, pt[1] * h - h / 2, -deg)
    return [round((W / 2 + dx) / W, 5), round((H / 2 + dy) / H, 5)]


def fit_box(cx, cy, cw, ch, W, H):
    """Kasten um (cx, cy), in die Flaeche W x H geschoben, normiert als [l, t, r, b]."""
    cw, ch = min(cw, W), min(ch, H)
    x0 = min(max(cx - cw / 2, 0.0), W - cw)
    y0 = min(max(cy - ch / 2, 0.0), H - ch)
    return [round(x0 / W, 5), round(y0 / H, 5), round((x0 + cw) / W, 5), round((y0 + ch) / H, 5)]


def point_from_straight(pt, size, deg):
    """Umkehrung von :func:`point_to_straight`; Punkte ausserhalb des Originals kommen an den Rand."""
    w, h = size
    W, H = straight_size(size, deg)
    dx, dy = _rot(pt[0] * W - W / 2, pt[1] * H - H / 2, deg)
    return [round(min(max(v, 0.0), 1.0), 6) for v in (dx / w + 0.5, dy / h + 0.5)]


def crop_same_size(crop, size, deg):
    """Crop im geradegestellten Bild -> in einem gedrehten Bild, das so gross bleibt wie das Original."""
    out = []
    for v, straight, orig in zip(crop, straight_size(size, deg) * 2, tuple(size) * 2):
        out.append(min(max((v * straight - (straight - orig) / 2) / orig, 0.0), 1.0))
    return out
