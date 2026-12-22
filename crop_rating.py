"""Bewertungsregeln fuer Crops, je einmal fuer Erkennung, Web-Oberflaeche und Messwerkzeuge.

Treffer: ein automatischer Crop zaehlt, wenn jede seiner vier Kanten naeher als EDGE_TOL_PX an der
Referenz liegt. Nur die Groesse zu pruefen uebersieht einen Crop richtiger Groesse an falscher Stelle:
auf den 209 Handcrops waren das 89 von 198 "Treffern" (Film 31: 12 von 12, im Median 133 px daneben).
"""
EDGE_TOL_PX = 25         # gut 1 % ...
EDGE_TOL_REF = 2000      # ... bei dieser langen Bildkante

EDGES = ("left", "top", "right", "bottom")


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
