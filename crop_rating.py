"""Bewertungsregeln fuer Crops, je einmal fuer Erkennung, Web-Oberflaeche und Messwerkzeuge.

Treffer: ein automatischer Crop zaehlt, wenn jede seiner vier Kanten naeher als EDGE_TOL_PX an der
Referenz liegt. Nur die Groesse zu pruefen uebersieht einen Crop richtiger Groesse an falscher Stelle:
auf den 209 Handcrops waren das 89 von 198 "Treffern" (Film 31: 12 von 12, im Median 133 px daneben).

Farbe: gruen wird uebernommen, gelb uebernommen und zur Kontrolle vorgelegt, rot nicht zugeschnitten.
Die Schwellen sucht tools/calibrate.py.
"""
EDGE_TOL_PX = 25         # gut 1 % ...
EDGE_TOL_REF = 2000      # ... bei dieser langen Bildkante

EDGES = ("left", "top", "right", "bottom")

T_GREEN = 0.5            # gleiche Vorgaben wie die Einstellungen in kader.lua (tests/test_colour_rule.py)
T_YELLOW = 0.3
FACTOR_GREEN = 0.7       # ein einzelner Faktor der Konfidenz: strenger als ihr Produkt
FACTOR_YELLOW = 0.4
GROUPS = ("green", "yellow", "red")


def edge_tolerance(size):
    """Toleranz in Pixeln eines Bildes ``(breite, hoehe)``, proportional zur langen Kante."""
    return EDGE_TOL_PX * max(size) / float(EDGE_TOL_REF)


def edge_deltas(box, ref):
    """Abweichung je Kante in Pixeln, ``box`` und ``ref`` als {x, y, width, height}."""
    dx, dy = box["x"] - ref["x"], box["y"] - ref["y"]
    return {"left": dx, "top": dy,
            "right": dx + box["width"] - ref["width"], "bottom": dy + box["height"] - ref["height"]}


def worst_edge(deltas):
    return max(abs(deltas[e]) for e in EDGES)


def is_hit(deltas, tol=EDGE_TOL_PX):
    return worst_edge(deltas) < tol


def group_of(confidence, t_green=T_GREEN, t_yellow=T_YELLOW):
    """Farbe eines Bildes: "green", "yellow" oder "red"."""
    if confidence >= t_green:
        return "green"
    if confidence >= t_yellow:
        return "yellow"
    return "red"


def factor_groups(parts):
    """Farbe je Faktor der Konfidenz: {"edge_left": 0.9} -> {"edge_left": "green"}."""
    return {name: group_of(value, FACTOR_GREEN, FACTOR_YELLOW)
            for name, value in (parts or {}).items() if isinstance(value, (int, float))}
