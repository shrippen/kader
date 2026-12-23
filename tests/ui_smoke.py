#!/usr/bin/env python3
"""Browser-Smoke-Test der Companion-UI (Playwright + Chromium).

Startet den Server im Ordnermodus auf einer Filmrolle (echte Erkennung) und geht
den Ablauf durch: Galerie, Tastatur, Drag-and-drop, Crop-Editor, Fertig/Sperre,
Zurueck zur Pruefung, helles Theme. Nicht Teil von `unittest discover`, weil
Playwright kein Projekt-Requirement ist.

  python3 tests/ui_smoke.py [--shots DIR] [--n 8] [--photos ORDNER] [--chromium PFAD]

Bilder: ``--photos`` (eine Rolle, Referenzen aus review_data/reviews.json), sonst
``Testphotos/Film 27``, falls vorhanden, sonst gezeichnete Demo-Rollen (demo/rolls.py).
Ohne ``--chromium`` laeuft Playwrights eigener Browser (``playwright install chromium``).
Der Server laeuft mit ``.venv``, sonst mit dem Python des Aufrufs.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")
PY = VENV_PY if os.path.exists(VENV_PY) else sys.executable
PHOTOS = os.path.join(ROOT, "Testphotos", "Film 27")
# Nennlage des Bildfelds in den Demo-Scans (demo/rolls.py, _scan: 1200 x 1822 mittig in 1333 x 2000).
# Jedes Bild weicht davon um Versatz und Drehung ab; fuer die Pruefungen reicht das als Referenz.
DEMO_FRAME = {"x": 66, "y": 89, "width": 1200, "height": 1822}
ZOOM = 4
WHEEL_STEP = 1.0015      # companion/static/zoom.js: Faktor je Pixel Radweg
ARROW_PX = 10            # Umschalt+Pfeil im Editor, in Bildpunkten bei 1x


NEWER = {"version": "99.0.0", "url": "https://example.com/v99"}


@dataclass
class Film:
    """Die Rolle der Sitzung und ihre Referenzen."""
    folder: str          # enthaelt genau den Rollenordner
    reviews_path: str    # Schreibdatei der Sitzung
    n_refs: int
    name: str            # Rollenname, Teil der Schluessel in reviews.json
    no_ref: str          # dieses Bild hat bewusst KEINE Referenz (fuer "Akzeptieren")


@dataclass
class Ui:
    """Laufender Durchlauf: Seite, Rolle und was die Schritte einander uebergeben."""
    url: str
    film: Film
    n: int
    shots: str = None
    pg: object = None
    errors: list = field(default_factory=list)
    big: list = field(default_factory=list)      # angeforderte Grossbilder (Vorladen)
    first_id: str = None
    drag_id: str = None                          # nach Rot gezogen, dann im Editor korrigiert


def demo_source(tmp):
    """Gezeichnete Rollen anlegen; Rueckgabe: Ordner der ersten."""
    out = os.path.join(tmp, "demo")
    subprocess.run([PY, os.path.join(ROOT, "demo", "rolls.py"), "rolls", out], check=True,
                   stdout=subprocess.DEVNULL)
    return os.path.join(out, sorted(os.listdir(out))[0])


def prepare_film(tmp, photos, n):
    """``n`` Bilder einer Rolle verlinken und ihre Referenzen schreiben."""
    src = photos or (PHOTOS if os.path.isdir(PHOTOS) else None)
    is_demo = src is None
    src = os.path.abspath(src or demo_source(tmp))
    name = os.path.basename(src)
    film = os.path.join(tmp, "photos", name)
    os.makedirs(film)
    for f in sorted(os.listdir(src))[:n]:
        os.symlink(os.path.join(src, f), os.path.join(film, f))

    files = sorted(os.listdir(film))
    no_ref = files[1]
    if is_demo:
        real = {f"{name}/{f}": {"manual_crop": DEMO_FRAME} for f in files}
    else:
        with open(os.path.join(ROOT, "review_data", "reviews.json")) as fh:
            real = json.load(fh)

    # nur die Crops, ohne is_problem/confirmed: der Test soll nicht von den Markierungen abhaengen, die
    # jemand spaeter in reviews.json speichert (sonst starten Bilder schon als "rot" und der Ablauf kippt)
    keep = {f"{name}/{f}" for f in files} - {f"{name}/{no_ref}"}
    refs = {k: {"manual_crop": v["manual_crop"]} for k, v in real.items()
            if k in keep and v.get("manual_crop")}
    reviews_path = os.path.join(tmp, "reviews.json")
    with open(reviews_path, "w") as fh:
        json.dump(refs, fh)
    return Film(os.path.join(tmp, "photos"), reviews_path, len(refs), name, no_ref)


def start_server(tmp, film):
    config = os.path.join(tmp, "config")
    env = dict(os.environ, KADER_CACHE=os.path.join(tmp, "cache"), XDG_CONFIG_HOME=config, KADER_UPDATE_CHECK="1")
    # heute schon gefragt: der Hinweis erscheint, ohne dass der Test ins Netz geht
    os.makedirs(os.path.join(config, "kader"))
    with open(os.path.join(config, "kader", "updates.json"), "w") as fh:
        json.dump({"enabled": True, "checked_at": time.time(), **NEWER}, fh)
    return subprocess.Popen([PY, "-m", "companion", "serve", "--folder", film.folder,
                             "--root", os.path.join(tmp, "cache"), "--reviews", film.reviews_path],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True)


def count(pg, tier):
    return pg.locator(f'#bands .band[data-label="{tier}"] .tile').count()


def shot(ui, name):
    if ui.shots:
        os.makedirs(ui.shots, exist_ok=True)
        ui.pg.screenshot(path=os.path.join(ui.shots, name), full_page=False)


def check_csp(ui, browser):
    """Seite unter der echten CSP laden: keine Konsolenfehler (z. B. blockierte Skripte)."""
    csp = browser.new_page()
    csp.on("console", lambda m: ui.errors.append(m.text) if m.type == "error" else None)
    csp.on("pageerror", lambda e: ui.errors.append(str(e)))
    csp.goto(ui.url)
    csp.wait_for_selector("#bands .tile", timeout=30000)
    csp.close()


def open_page(ui, browser):
    """Seite fuer die Interaktion, mit umgangener CSP (Playwrights wait_for_function nutzt eval)."""
    ctx = browser.new_context(viewport={"width": 1400, "height": 1000}, bypass_csp=True)
    pg = ctx.new_page()
    pg.on("request", lambda r: ui.big.append(r.url) if "/api/thumb/" in r.url and "w=1800" in r.url else None)
    pg.on("console", lambda m: ui.errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: ui.errors.append(str(e)))
    pg.goto(ui.url)
    pg.wait_for_selector("#bands .tile", timeout=20000)
    # Analyse laeuft evtl. noch: warten, bis Phase "Pruefen"
    pg.wait_for_function("document.querySelector('#phase-pill .pill')?.dataset.state==='reviewing'", timeout=120000)
    ui.pg = pg


def check_gallery(ui):
    """Kacheln und Referenz-Test."""
    pg = ui.pg
    n = pg.locator("#bands .tile").count()
    assert n == ui.n, f"{n} Kacheln statt {ui.n}"
    print('galerie ok', flush=True)
    # Ordnermodus als Algorithmus-Test: Referenz-Test-Hinweis mit Trefferzahl und Kachel-Marken
    assert ui.film.n_refs > 0, "keine Referenzen fuer die Testbilder"
    notice = pg.locator("#notice").inner_text()
    assert "reference test" in notice.lower(), notice
    assert f"of {ui.film.n_refs}" in notice, notice
    assert pg.locator("#bands .tile .tile-badges .pill").count() >= 1
    assert pg.locator("#tb-sort option[value='ref_desc']").count() == 1
    shot(ui, "1-gallery.png")


def check_update_hint(ui):
    """Hinweis auf eine neuere Version: Link, Schalter in den Einstellungen, Ausblenden bleibt."""
    pg = ui.pg
    hint, switch = pg.locator("#update-hint .callout"), pg.locator("#st-update")
    hint.wait_for(timeout=5000)
    assert NEWER["version"] in hint.inner_text()
    assert hint.locator("a").get_attribute("href") == NEWER["url"]
    shot(ui, "1-update-hint.png")
    pg.locator("#settings-summary").click()
    switch.click()
    hint.wait_for(state="detached", timeout=5000)
    assert switch.get_attribute("aria-checked") == "false"
    shot(ui, "1-update-switch.png")
    switch.click()
    hint.wait_for(timeout=5000)
    pg.locator("#settings-summary").click()
    hint.locator(".callout-x").click()
    hint.wait_for(state="detached", timeout=5000)
    pg.reload()
    pg.wait_for_function("document.querySelector('#st-update')?.getAttribute('aria-checked') === 'true'", timeout=20000)
    assert hint.count() == 0
    print('Update-Hinweis ok', flush=True)


def check_keys_and_drag(ui):
    """Gruppe per Taste, Undo, Drag-and-drop."""
    pg = ui.pg
    print('Tastatur', flush=True)
    # Tastatur: erste Kachel auswaehlen, mit 3 nach Rot
    tile = pg.locator("#bands .tile").first
    first_id = tile.get_attribute("data-id")
    tile.click()
    assert tile.get_attribute("aria-selected") == "true"
    red0 = count(pg, "red")
    pg.keyboard.press("3")
    pg.wait_for_function(f"document.querySelector('#bands .tile[data-id=\"{first_id}\"]').closest('.band').dataset.label==='red'")
    assert count(pg, "red") == red0 + 1
    # Undo
    pg.keyboard.press("z")
    pg.wait_for_function(f"document.querySelector('#bands .tile[data-id=\"{first_id}\"]').closest('.band').dataset.label!=='red' || {red0}>0")

    print('Drag-and-drop in Rot', flush=True)
    # Drag-and-drop in Rot
    t2 = pg.locator("#bands .band[data-label='green'] .tile, #bands .band[data-label='yellow'] .tile").first
    id2 = t2.get_attribute("data-id")
    t2.drag_to(pg.locator("#bands .band[data-label='red']"))
    pg.wait_for_function(f"document.querySelector('#bands .tile[data-id=\"{id2}\"]').closest('.band').dataset.label==='red'", timeout=8000)
    ui.first_id, ui.drag_id = first_id, id2


def check_accept(ui):
    """Akzeptieren."""
    pg = ui.pg
    # Akzeptieren bestaetigt den erkannten Crop als Referenz (Taste A)
    acc = pg.locator("#bands .tile", has=pg.locator(f".tile-name:text-is('{ui.film.no_ref}')")).first
    acc_id = acc.get_attribute("data-id")
    acc.click()
    pg.keyboard.press("a")
    pg.wait_for_function(f"[...document.querySelectorAll('#bands .tile[data-id=\"{acc_id}\"] .tile-badges .pill')].some(b => b.textContent.toLowerCase().includes('accept'))", timeout=8000)


def check_editor_open(ui):
    """Editor: Reihenfolge und Vorladen."""
    pg, id2 = ui.pg, ui.drag_id
    print('Editor', flush=True)
    # Editor: oeffnen, Griff ziehen
    pg.locator(f'#bands .tile[data-id="{id2}"]').dblclick()
    pg.wait_for_selector("#editor:not([hidden]) #ed-crop")
    pg.wait_for_function("document.querySelector('#ed-img').naturalWidth>0")
    pg.wait_for_timeout(300)
    # Reihenfolge im Editor = Reihenfolge der Galerie (erst Gruppe, dann Sortierung)
    gal = pg.eval_on_selector_all("#bands .tile", "els => els.map(e => e.dataset.id)")
    strip = pg.eval_on_selector_all("#ed-strip button[data-id]", "els => els.map(e => e.dataset.id)")
    assert strip == gal, f"Editor-Reihenfolge {strip} != Galerie {gal}"
    # Vorladen: die zwei Nachbarn davor und danach werden im Hintergrund angefordert
    cur_id = strip[[i for i, x in enumerate(strip) if x == id2][0]]
    pos = strip.index(id2)
    expect = {strip[j] for j in range(pos - 2, pos + 3) if 0 <= j < len(strip)}
    pg.wait_for_timeout(1500)
    got = {u.split("/api/thumb/")[1].split("?")[0] for u in ui.big}
    assert expect <= got, f"nicht vorgeladen: {expect - got}"
    # Vorladen nutzt dieselbe Ansicht wie die Anzeige: geradegestellte Bilder tragen den Winkel im Link
    api_state = json.loads(pg.evaluate("fetch('/api/session',{headers:{'X-Token':new URLSearchParams(location.search).get('t')}}).then(r=>r.text())"))
    deg_of = {str(i["id"]): float(i.get("straighten") or 0) for i in api_state["images"]}
    for u in ui.big:
        q = u.split("/api/thumb/")[1]
        iid = q.split("?")[0]
        sval = float(dict(kv.split("=") for kv in q.split("?")[1].split("&"))["s"])
        assert abs(sval - deg_of[iid]) < 1e-6, f"Vorladen ohne Tilt: {u}"


def check_editor_side(ui):
    """Konfidenz, Schraeglage und Tilt-Schalter im Editor."""
    pg, first_id = ui.pg, ui.first_id
    # Phase 5: die vier Konfidenz-Faktoren sind im Editor sichtbar
    assert pg.locator("#ed-side .cp .progress").count() == 4, "Konfidenz-Faktoren fehlen im Editor"
    # Schraeglage: Messwert und (im Ordnermodus) nur Anzeige, kein Geradestellen-Knopf
    side = pg.inner_text("#ed-side").lower()
    assert ("tilt" in side or "schräglage" in side), "Schraeglage fehlt im Editor"
    assert pg.locator("#ed-toolbar [data-act='tilt-toggle']").count() == 1, "Tilt-Schalter fehlt"
    # Tilt-Schalter (Taste T): ist standardmaessig an, wenn ein verlaesslicher Tilt gemessen wurde
    tog = "#ed-toolbar [data-act='tilt-toggle']"
    # ohne merkliche Schraeglage (unter 0,01 Grad wertet der Server Geradestellen als aus) gibt es nichts zu schalten
    st_t = json.loads(pg.evaluate("fetch('/api/session',{headers:{'X-Token':new URLSearchParams(location.search).get('t')}}).then(r=>r.text())"))
    ed_id = pg.evaluate("document.querySelector('#ed-strip button[aria-current=\"true\"], #ed-strip button.is-current')?.dataset.id") or first_id
    ed_img = next(i for i in st_t["images"] if str(i["id"]) == str(ed_id))
    sk_deg = (ed_img.get("skew") or {}).get("deg")
    if ed_img.get("straighten") is None and (sk_deg is None or abs(sk_deg) < 0.01):
        assert pg.locator(tog).is_disabled(), f"Tilt-Schalter aktiv, obwohl Bild {ed_id} keine Schraeglage hat ({sk_deg})"
    # das Umschalten an einem Bild mit Schraeglage pruefen: mit ] weiter, bis der Schalter frei ist;
    # steht das Bild am Ende der Reihe (z. B. nach Rot gezogen), mit [ zurueck
    for key in ["]"] * ui.n + ["["] * (2 * ui.n):
        if not pg.locator(tog).is_disabled():
            break
        pg.keyboard.press(key)
        pg.wait_for_timeout(400)
    assert not pg.locator(tog).is_disabled(), "kein Bild mit Schraeglage im Film"
    if not pg.locator(tog).is_disabled():
        start = pg.get_attribute(tog, "aria-pressed")
        for want in ("false" if start == "true" else "true", start):
            pg.keyboard.press("t")
            pg.wait_for_function(f"document.querySelector(\"{tog}\").getAttribute('aria-pressed')==='{want}'", timeout=8000)
            pg.wait_for_timeout(300)
            # s = Winkel der Ansicht als Zahl ("s=0.1" enthaelt auch "s=0", daher nicht als Text vergleichen)
            s_deg = float(dict(kv.split("=", 1) for kv in pg.get_attribute("#ed-img", "src").split("?", 1)[1].split("&")).get("s", "0"))
            assert (s_deg == 0) == (want == "false"), f"Bildansicht folgt dem Schalter nicht (s={s_deg}, an={want})"
    pg.click(f"#ed-strip button[data-id='{ed_id}']")   # zurueck zum Bild, an dem die naechsten Schritte arbeiten
    pg.wait_for_timeout(400)
    assert pg.evaluate("document.querySelector('#ed-strip button[aria-current=\"true\"]')?.dataset.id") == str(ed_id), "nicht zurueck beim Ausgangsbild"


def check_crop_drag(ui):
    """Griff ziehen speichert einen Crop."""
    pg, id2 = ui.pg, ui.drag_id
    shot(ui, "2-editor.png")
    h = pg.locator("#ed-crop .handle[data-h='se']")
    box = h.bounding_box()
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pg.mouse.down()
    pg.mouse.move(box["x"] - 60, box["y"] - 40, steps=6)
    pg.mouse.up()
    pg.wait_for_function(f"document.querySelector('#bands .tile[data-id=\"{id2}\"] .tile-badges .pill[data-kind=hl]')", timeout=8000)
    st = json.loads(pg.evaluate("fetch('/api/session',{headers:{'X-Token':new URLSearchParams(location.search).get('t')}}).then(r=>r.text())"))
    img2 = next(i for i in st["images"] if str(i["id"]) == id2)
    assert img2["manual_crop"], "kein manueller Crop gespeichert"
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#editor", state="hidden")


def image_state(pg, iid):
    st = json.loads(pg.evaluate("fetch('/api/session',{headers:{'X-Token':new URLSearchParams(location.search).get('t')}}).then(r=>r.text())"))
    return next(i for i in st["images"] if str(i["id"]) == str(iid))


def new_crop(pg, iid, old):
    """Wartet, bis der Server einen anderen Crop als ``old`` hat."""
    for _ in range(50):
        crop = image_state(pg, iid)["crop"]
        if crop != old:
            return crop
        pg.wait_for_timeout(100)
    raise AssertionError(f"Crop unveraendert: {old}")


def rect(pg, selector):
    return pg.locator(selector).bounding_box()


def center(box):
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def drag(pg, start, dx, dy, button="left"):
    pg.mouse.move(*start)
    pg.mouse.down(button=button)
    pg.mouse.move(start[0] + dx, start[1] + dy, steps=4)
    pg.mouse.up(button=button)


def check_zoom_in(ui):
    """Rad zoomt um den Zeiger: Griff bleibt stehen und gleich gross, Rahmen liegt auf dem Bild."""
    pg, iid = ui.pg, ui.drag_id
    pg.locator(f'#bands .tile[data-id="{iid}"]').dblclick()
    pg.wait_for_function("document.querySelector('#ed-img')?.naturalWidth>0")
    pg.wait_for_timeout(300)
    fit = rect(pg, "#ed-frame")
    before = rect(pg, "#ed-crop .handle[data-h='se']")

    pointer = [round(v) for v in center(before)]     # Radereignisse melden ganze Pixel

    def under_pointer(box):           # Bildpunkt unter dem Zeiger, 0..1
        return (pointer[0] - box["x"]) / box["width"], (pointer[1] - box["y"]) / box["height"]

    pg.mouse.move(*pointer)
    pg.mouse.wheel(0, -math.log(ZOOM) / math.log(WHEEL_STEP))
    pg.wait_for_function("document.querySelector('#ed-stage').classList.contains('is-zoomed')")
    frame, handle = rect(pg, "#ed-frame"), rect(pg, "#ed-crop .handle[data-h='se']")
    assert abs(frame["width"] / fit["width"] - ZOOM) < 0.01, f"Zoom {frame['width'] / fit['width']}"
    drift = math.dist([a * frame["width"] for a in under_pointer(frame)],
                      [b * frame["width"] for b in under_pointer(fit)])
    assert drift <= 1, f"Punkt unter dem Zeiger wandert um {drift} px"
    assert handle["width"] == before["width"], "Griff waechst mit dem Zoom"
    assert f"{ZOOM}00 %" in pg.inner_text("#ed-zoom")

    img = image_state(pg, iid)
    box = rect(pg, "#ed-crop")
    assert abs(box["x"] - (frame["x"] + img["crop"][0] * frame["width"])) <= 1.5, "Rahmen nicht auf dem Bild"
    assert abs(box["y"] - (frame["y"] + img["crop"][1] * frame["height"])) <= 1.5, "Rahmen nicht auf dem Bild"
    full = max(img["export_size"])
    pg.wait_for_function(f"document.querySelector('#ed-img').src.includes('w={full}&')")
    shot(ui, "2b-editor-zoom.png")


def check_zoom_edit(ui):
    """Bei Zoom rechnen Griff und Pfeiltaste in Bildanteilen: ein Viertel so viel wie bei 1x."""
    pg, iid = ui.pg, ui.drag_id
    old = image_state(pg, iid)
    frame = rect(pg, "#ed-frame")
    drag(pg, center(rect(pg, "#ed-crop .handle[data-h='se']")), -80, -60)
    crop = new_crop(pg, iid, old["crop"])
    for side, moved, size in ((2, -80, frame["width"]), (3, -60, frame["height"])):
        got = crop[side] - old["crop"][side]
        assert abs(got - moved / size) <= 1 / size, f"Kante {side}: {got} statt {moved / size}"

    pg.wait_for_timeout(300)
    pg.keyboard.press("Shift+ArrowLeft")
    moved = (new_crop(pg, iid, crop)[0] - crop[0]) * old["export_size"][0]
    assert abs(moved + ARROW_PX / ZOOM) <= 1, f"Pfeilschritt bei Zoom: {moved} Bildpunkte"
    pg.wait_for_timeout(300)


def check_zoom_pan(ui):
    """Mittlere Taste, Leertaste und freie Flaeche verschieben die Ansicht, nicht den Crop."""
    pg = ui.pg
    crop = image_state(pg, ui.drag_id)["crop"]

    def panned(start, button="left"):
        old = rect(pg, "#ed-frame")
        drag(pg, start, -30, -20, button)
        new = rect(pg, "#ed-frame")
        assert abs(new["x"] - old["x"] + 30) <= 1 and abs(new["y"] - old["y"] + 20) <= 1, f"{old} -> {new}"

    handle = center(rect(pg, "#ed-crop .handle[data-h='se']"))
    panned((handle[0] - 100, handle[1] - 100), "middle")      # auf dem Crop
    handle = center(rect(pg, "#ed-crop .handle[data-h='se']"))
    panned((handle[0] + 40, handle[1] + 40))                  # freie Flaeche neben dem Crop
    handle = center(rect(pg, "#ed-crop .handle[data-h='se']"))
    pg.mouse.move(handle[0] - 100, handle[1] - 100)
    pg.keyboard.down(" ")
    panned((handle[0] - 100, handle[1] - 100))
    pg.keyboard.up(" ")
    pg.wait_for_timeout(600)
    assert image_state(pg, ui.drag_id)["crop"] == crop, "Verschieben hat den Crop geaendert"


def check_zoom_locked(ui):
    """Waehrend eine Maustaste gedrueckt ist, aendern Tasten den Zoom nicht: das Ziehen rechnet mit der alten Groesse."""
    pg = ui.pg
    width = rect(pg, "#ed-frame")["width"]
    handle = center(rect(pg, "#ed-crop .handle[data-h='se']"))
    for button, key in (("left", "+"), ("middle", "0")):
        pg.mouse.move(handle[0], handle[1])
        pg.mouse.down(button=button)
        pg.keyboard.press(key)
        pg.mouse.up(button=button)
        assert rect(pg, "#ed-frame")["width"] == width, f"{key} zoomt bei gedrueckter Taste ({button})"


def check_zoom_wheel_back(ui):
    """Das Rad fuehrt genau zum ganzen Bild zurueck; dort verschiebt die mittlere Taste nichts."""
    pg = ui.pg
    pg.keyboard.press("0")
    pg.mouse.move(*center(rect(pg, "#ed-crop")))
    for delta in [-100] * 6 + [100] * 6:
        pg.mouse.wheel(0, delta)
    pg.wait_for_timeout(200)
    assert not pg.locator("#ed-stage.is-zoomed").count(), "Rundungsfehler: das Rad fuehrt nicht zum ganzen Bild"
    crop = image_state(pg, ui.drag_id)["crop"]
    drag(pg, center(rect(pg, "#ed-crop")), -30, -20, "middle")
    pg.wait_for_timeout(600)
    assert image_state(pg, ui.drag_id)["crop"] == crop, "mittlere Taste verschiebt den Crop"


def check_angle_sent_once(ui):
    """Der Editor war schon mehrmals offen; eine Eingabe schickt trotzdem eine Anfrage."""
    pg, sent = ui.pg, []
    pg.on("request", lambda r: sent.append(r.url) if r.method == "PATCH" else None)
    for deg in ("2", "0"):
        sent.clear()
        pg.locator("#ed-side [data-deg]").first.fill(deg)
        pg.keyboard.press("Tab")
        pg.wait_for_timeout(600)
        assert len(sent) == 1, f"{len(sent)} Anfragen fuer eine Eingabe"
    pg.evaluate("document.activeElement.blur()")


def check_zoom_reset(ui):
    """0, Tasten, Knoepfe und Bildwechsel."""
    pg = ui.pg

    def width():
        return rect(pg, "#ed-frame")["width"]

    pg.keyboard.press("0")
    fit = width()
    assert not pg.locator("#ed-stage.is-zoomed").count(), "0 zeigt nicht das ganze Bild"
    for zoom_in, zoom_out in ((lambda: pg.keyboard.press("+"), lambda: pg.keyboard.press("-")),
                              (lambda: pg.click("#ed-zoom [data-zoom=in]"), lambda: pg.click("#ed-zoom [data-zoom=out]"))):
        zoom_in()
        assert width() > fit * 1.2
        zoom_out()
        assert abs(width() - fit) <= 1
    pg.keyboard.press("+")
    pg.click("#ed-zoom [data-zoom=fit]")
    assert abs(width() - fit) <= 1

    pg.keyboard.press("+")
    step = "]" if pg.locator("#ed-strip [aria-current] + button").count() else "["
    pg.keyboard.press(step)
    pg.wait_for_timeout(300)
    assert not pg.locator("#ed-stage.is-zoomed").count(), "Bildwechsel behaelt den Zoom"
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#editor", state="hidden")


def check_lock(ui):
    """Fertig sperrt."""
    pg, id2 = ui.pg, ui.drag_id
    print('Fertig -> Sperre', flush=True)
    # Fertig -> Sperre
    pg.locator("#actionbar [data-act='finish']").click()
    pg.wait_for_selector("#dialog-host .dialog")
    shot(ui, "3-finish-dialog.png")
    pg.locator("#dialog-host [data-x='yes']").click()
    # Ordnermodus: Fertig sperrt und gilt sofort als angewendet (kein darktable dahinter)
    pg.wait_for_function("['locked','applied'].includes(document.querySelector('#phase-pill .pill')?.dataset.state)", timeout=8000)
    assert pg.locator("#notice .callout-ok").count() == 1
    assert pg.locator("#bands .tile").first.get_attribute("draggable") == "false"
    shot(ui, "4-locked.png")
    code = pg.evaluate("""fetch('/api/images',{method:'PATCH',headers:{'X-Token':new URLSearchParams(location.search).get('t'),'Content-Type':'application/json'},body:JSON.stringify({ids:[%s],group:'green'})}).then(r=>r.status)""" % id2)
    assert code == 409, f"erwartet 409, war {code}"


def check_reopen(ui):
    """Zurueck zur Pruefung."""
    pg, id2 = ui.pg, ui.drag_id
    print('Zurueck zur Pruefung', flush=True)
    # Ordnermodus: "Fertig" hat Korrekturen UND bestaetigte Crops nach reviews.json geschrieben
    rv = json.load(open(ui.film.reviews_path))
    key = f"{ui.film.name}/{ui.film.no_ref}"
    assert rv.get(key, {}).get("confirmed") is True, f"{key} nicht als bestaetigt gespeichert: {rv.get(key)}"
    assert len(rv) >= ui.film.n_refs
    # Zurueck zur Pruefung
    pg.locator("#actionbar [data-act='reopen']").click()
    pg.wait_for_selector("#dialog-host .dialog")
    pg.locator("#dialog-host [data-x='yes']").click()
    pg.wait_for_function("document.querySelector('#phase-pill .pill')?.dataset.state==='reviewing'", timeout=8000)
    assert "r2" in pg.locator("#phase-pill").inner_text().lower()
    assert pg.locator("#bands .tile").first.get_attribute("draggable") == "true"
    # Korrektur blieb erhalten
    assert pg.locator(f'#bands .tile[data-id="{id2}"] .tile-badges .pill[data-kind=hl]').count() >= 1


def check_theme_and_quit(ui):
    """Helles Theme, Deutsch, Server beenden."""
    pg = ui.pg
    print('helles Theme', flush=True)
    # helles Theme + Deutsch
    pg.locator("[data-theme-set='light']").click()
    pg.locator(".lang button[data-lang='de']").click()
    pg.wait_for_timeout(300)
    shot(ui, "5-light-de.png")
    # Server beenden: die UI zeigt es sofort und erklaert, wie es weitergeht
    print('Server beenden', flush=True)
    pg.evaluate("""fetch('/api/quit',{method:'POST',headers:{'X-Token':new URLSearchParams(location.search).get('t'),'Content-Type':'application/json'},body:'{}'})""")
    pg.wait_for_selector("#notice .callout-danger", timeout=8000)
    assert "darktable" in pg.locator("#notice").inner_text()
    shot(ui, "6-server-stopped.png")


STEPS = (check_gallery, check_update_hint, check_keys_and_drag, check_accept, check_editor_open, check_editor_side,
         check_crop_drag, check_zoom_in, check_zoom_edit, check_zoom_pan, check_zoom_locked, check_zoom_wheel_back, check_angle_sent_once,
         check_zoom_reset, check_lock, check_reopen, check_theme_and_quit)


def run_browser(ui, chromium):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        check_csp(ui, browser)
        open_page(ui, browser)
        for step in STEPS:
            step(ui)
        browser.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", default=None)
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--photos", default=None, help="Ordner einer Rolle mit Referenzen in reviews.json")
    ap.add_argument("--chromium", default=None, help="Browser statt Playwrights Chromium")
    a = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        film = prepare_film(tmp, a.photos, a.n)
        srv = start_server(tmp, film)
        try:
            url = srv.stdout.readline().strip()
            print("server", url)
            ui = Ui(url, film, a.n, a.shots)
            run_browser(ui, a.chromium)
        finally:
            srv.terminate()
            srv.wait()

    # 409 = absichtlicher Schreibversuch im gesperrten Zustand
    real = [e for e in ui.errors
            if "favicon" not in e and "409" not in e and "ERR_" not in e and "EventSource" not in e]
    assert not real, f"Browser-Fehler: {real}"
    print("UI-Smoke-Test OK")


if __name__ == "__main__":
    sys.exit(main())
