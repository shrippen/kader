"""Gruende hinter einem Crop, als Schluessel; die Texte stehen in der Oberflaeche."""


def reason(key, *args):
    """Ein Grund fuer die Oberflaeche: Schluessel (Text in companion/static/i18n.js als reason_<key>, Platzhalter
    {0}, {1} ...) und Argumente. Zahlen kommen fertig formatiert, Begriffe als term(), die die Oberflaeche
    uebersetzt (term_<name>)."""
    return {"key": key, "args": [a if isinstance(a, dict) else str(a) for a in args]}


def term(name):
    return {"t": name}


def reason_text(r):
    """Kurzform eines Grunds fuer Terminal und Debug-Ausgabe (ohne Uebersetzung)."""
    if isinstance(r, str):
        return r
    args = [a["t"] if isinstance(a, dict) else a for a in r.get("args", [])]
    return " ".join([r["key"], *args])
