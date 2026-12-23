"""Crops zwischen Bruchteilen ``[links, oben, rechts, unten]`` (0..1) und Pixeln. Drehung: straight.py."""
from .messages import SessionError


def clamp_crop(crop):
    """Prueft/normalisiert ``[l, t, r, b]``; wirft SessionError bei Unsinn."""
    try:
        l, t, r, b = (float(v) for v in crop)
    except (TypeError, ValueError):
        raise SessionError("err_crop_numbers")
    l, r = max(0.0, min(1.0, l)), max(0.0, min(1.0, r))
    t, b = max(0.0, min(1.0, t)), max(0.0, min(1.0, b))
    if r - l < 0.02 or b - t < 0.02:
        raise SessionError("err_crop_small")
    return [round(l, 5), round(t, 5), round(r, 5), round(b, 5)]


def crop_from_pixels(x, y, w, h, img_w, img_h):
    return clamp_crop([x / img_w, y / img_h, (x + w) / img_w, (y + h) / img_h])


def crop_to_pixels(crop, img_w, img_h):
    l, t, r, b = crop
    x, y = int(round(l * img_w)), int(round(t * img_h))
    return {"x": x, "y": y, "width": int(round(r * img_w)) - x,
            "height": int(round(b * img_h)) - y}
