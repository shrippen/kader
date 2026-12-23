"""Kleines Statusfenster (tkinter) fuer den Doppelklick-Start ohne Terminal.

Gleicher Vertrag wie ``tui.run``: blockiert im Hauptthread, bis der Server endet (Knopf
Beenden, Fenster schliessen, "Server beenden" in der Web-UI, Leerlauf). Waehrend der Analyse
zeigt es einen Filmstreifen als Ladeleiste, danach die Kennzahlen (Farben wie die Web-UI).
"""
import os
import subprocess
import sys
import threading
import webbrowser

from . import kante_tokens, programs, updates
from .messages import msg, say, show
from .files import read_json

POLL_MS = 500
MAX_CELLS = 60                 # mehr Bilder: ein Feld steht fuer mehrere

_K = kante_tokens.DARK
COL = {  # Kante roles (generated tokens); primary action = yellow fill, info = cyan
    "bg": _K["bg0"], "bar": _K["bg_hard"], "line": _K["bg1"], "border": _K["bg2"],
    "fg0": _K["fg0"], "fg1": _K["fg1"], "fg2": _K["fg2"], "fg3": _K["fg3"],
    "info": _K["cyan"], "primary": _K["primary"],
    "primary_h": _K["yellow_hi"], "aqua": _K["aqua"], "yellow": _K["yellow"], "red": _K["danger"],
}
STAGE_TEXT = {"export": msg("win_stage_export"), "detect": msg("stage_detect"), "skew": msg("win_stage_skew")}
STOP_TEXT = {"quit": msg("stopped"), "idle": msg("stopped_idle"), "signal": msg("stopped")}
# Ziele, deren Ergebnis ein Programm beim Oeffnen des Ordners liest: Knopf "In ... oeffnen"
EDITORS = {"darktable_xmp": (programs.DARKTABLE, "darktable"),
           "rawtherapee": (programs.RAWTHERAPEE, "RawTherapee")}
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "vendor", "fonts")


def unavailable_reason():
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return "tkinter fehlt (unter Linux meist das Paket python3-tk)"
    return None


def snapshot(app):
    """Was das Fenster zeigt, ohne Tk: ``mode`` analysis | ready | done | failed."""
    s = app.session
    prog = dict(app.analyzer.progress)
    with s.lock:
        groups = [s.group_of(img) for img in s.state["images"].values()]
        phase = s.phase
    total = len(groups)
    snap = {"total": total, "folder": (s.state.get("source") or {}).get("folder") or ""}
    if prog.get("busy") or phase == "analyzing":
        stage = prog.get("stage") or ""
        frac = prog["done"] / prog["total"] if prog.get("total") else (1.0 if stage == "skew" else 0.0)
        frac = max(0.0, min(1.0, frac))
        snap.update(mode="analysis", stage=stage, frac=frac, images_done=round(frac * total))
        return snap
    if phase in ("applied", "apply_failed"):
        res = read_json(s.path("result.json"), {}) or {}
        st = [i.get("status") for i in (res.get("images") or {}).values()]
        out = s.target.describe(s).get("out") or snap["folder"]
        snap.update(mode="done" if phase == "applied" else "failed", out=out, message=res.get("message"),
                    target=s.target.name,
                    ok=st.count("ok"), skipped=st.count("skipped"), error=st.count("error"))
        return snap
    snap.update(mode="ready", **{g: groups.count(g) for g in ("green", "yellow", "red")})
    return snap


def editor_for(target, find_gui=None):
    """(Knopftext, argv) fuer das Programm, das das Ergebnis dieses Ziels liest, oder None."""
    if target not in EDITORS:
        return None
    name, app_name = EDITORS[target]
    argv = (find_gui or programs.find_gui)(name)
    return (say("win_open_app", app_name), argv) if argv else None


def strip_cells(snap):
    """Felder des Filmstreifens: True = schon verarbeitet."""
    n = max(1, min(snap["total"], MAX_CELLS))
    filled = int(snap.get("frac", 1.0) * n + 1e-9)
    return [i < filled for i in range(n)]


def analysis_view(snap):
    """(Zeile zum Schritt, Zahl der Bilder) waehrend der Analyse."""
    total = snap["total"]
    stage = show(STAGE_TEXT.get(snap["stage"], msg("win_analysis")))
    if snap["stage"] != "skew":
        stage = say("win_of", stage, snap["images_done"], total)
    return stage, say("win_pictures_one" if total == 1 else "win_pictures_many", total)


def ready_view(snap):
    """(Plakette, Kennzahlen [(Wert, Name, Farbe)], Hinweis) nach der Analyse."""
    look = snap["yellow"] + snap["red"]
    hint = say("win_look_one" if look == 1 else "win_look_many", look) if look else say("win_all_sure")

    def tone(n, color):
        return color if n else COL["fg3"]                     # Null ist kein Signal
    facts = [(snap["green"], say("green"), tone(snap["green"], COL["aqua"])),
             (snap["yellow"], say("yellow"), tone(snap["yellow"], COL["yellow"])),
             (snap["red"], say("red"), tone(snap["red"], COL["red"])),
             (snap["total"], say("total"), COL["fg0"])]
    return say("ready"), facts, hint


def result_view(snap):
    """(Plakette, Kennzahlen, Hinweis) nach "Fertig"."""
    failed = snap["mode"] == "failed" or bool(snap["error"])
    facts = [(snap["ok"], say("win_written"), COL["aqua"]),
             (snap["skipped"], say("skipped"), COL["red"] if snap["skipped"] else COL["fg3"]),
             (snap["error"], say("errors").capitalize(), COL["red"] if snap["error"] else COL["fg3"]),
             (snap["total"], say("total"), COL["fg0"])]
    hint = show(snap.get("message")) or (say("win_details") if failed else "")
    return say("win_error" if failed else "win_done"), facts, hint


def _register_fonts():
    """Rajdhani/JetBrains Mono aus dem Designsystem fuer Tk verfuegbar machen (vor ``Tk()``)."""
    try:
        files = [os.path.join(FONT_DIR, f) for f in os.listdir(FONT_DIR) if f.endswith(".ttf")]
    except OSError:
        return
    try:
        import ctypes
        if sys.platform == "win32":
            for f in files:
                ctypes.windll.gdi32.AddFontResourceExW(f, 0x10, 0)      # FR_PRIVATE
        else:
            import ctypes.util
            lib = ctypes.CDLL(ctypes.util.find_library("fontconfig") or "libfontconfig.so.1")
            lib.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            for f in files:
                lib.FcConfigAppFontAddFile(None, f.encode())
    except (OSError, AttributeError):
        pass                    # dann eben die Systemschrift


def _dark_titlebar(root):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))
    except (OSError, AttributeError):
        pass


def open_folder(path):
    if sys.platform == "win32":
        os.startfile(path)      # noqa: S606
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path], env=programs.clean_env())


class Window:
    def __init__(self, app):
        import tkinter as tk
        from tkinter import font as tkfont

        self.app, self.tk = app, tk
        _register_fonts()
        self.root = root = tk.Tk()
        root.title("Kader")
        root.configure(bg=COL["bg"])
        root.resizable(False, False)
        fams = set(tkfont.families(root))
        head = "Rajdhani" if "Rajdhani" in fams else tkfont.nametofont("TkDefaultFont").actual()["family"]
        mono = "JetBrains Mono" if "JetBrains Mono" in fams else tkfont.nametofont("TkFixedFont").actual()["family"]
        body = tkfont.nametofont("TkDefaultFont").actual()["family"]
        self.f = {
            "name": (head, 17, "bold"), "num": (head, 26, "bold"), "btn": (head, 12, "bold"),
            "badge": (mono, 8), "mono": (mono, 8), "cap": (mono, 7), "body": (body, 10),
        }
        self.unit = tkfont.Font(root, font=self.f["body"]).measure("0")
        self.width = self.unit * 50
        self.mode = None
        self.update = None          # Antwort von updates.check(), aus dem Hintergrund
        self.update_changes, self.update_lock = [], threading.Lock()

        body_f = tk.Frame(root, bg=COL["bg"], padx=self.unit * 3, pady=self.unit * 2)
        body_f.pack(fill="both", expand=True)
        tk.Frame(body_f, width=self.width, height=0, bg=COL["bg"]).pack()   # feste Breite fuer alle Zustaende
        top = tk.Frame(body_f, bg=COL["bg"])
        top.pack(fill="x")
        folder = (app.session.state.get("source") or {}).get("folder") or ""
        tk.Label(top, text=os.path.basename(folder.rstrip("\\/")) or folder, font=self.f["name"],
                 bg=COL["bg"], fg=COL["fg0"]).pack(side="left")
        self.badge = tk.Label(top, font=self.f["badge"], bg=COL["bg"], padx=6, pady=1)
        self.path = tk.Label(body_f, font=self.f["mono"], bg=COL["bg"], fg=COL["fg3"], justify="left",
                             anchor="w", wraplength=self.width)
        self.path.pack(fill="x", pady=(2, self.unit * 2))

        self.content = tk.Frame(body_f, bg=COL["bg"])
        self.content.pack(fill="x")
        self._build_strip()
        self._build_facts()
        if not app.loopback_only:
            tk.Label(body_f, text=say("win_network", app.bind),
                     font=self.f["body"], bg=COL["bg"], fg=COL["red"], wraplength=self.width,
                     justify="left").pack(fill="x", pady=(self.unit, 0))

        self.update_row = tk.Frame(body_f, bg=COL["bg"])
        self.btns = btns = tk.Frame(body_f, bg=COL["bg"])
        btns.pack(fill="x", pady=(self.unit * 3, 0))
        self.primary = tk.Button(btns, font=self.f["btn"], relief="flat", bd=0, highlightthickness=0,
                                 padx=self.unit * 2, pady=self.unit // 2, cursor="hand2", fg=COL["bar"],
                                 activeforeground=COL["bar"])
        self.primary.pack(side="left")
        self.quit_btn = self._outline(btns, say("win_quit"), self.quit)
        self.quit_btn.pack(side="right")
        self.browser_btn = self._outline(btns, say("win_browser"), self.open_browser)
        self.editor = None
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.update_idletasks()
        _dark_titlebar(root)

    def _outline(self, parent, text, cmd):
        tk = self.tk
        wrap = tk.Frame(parent, bg=COL["border"], padx=1, pady=1)
        tk.Button(wrap, text=text, command=cmd, font=self.f["btn"], relief="flat", bd=0, highlightthickness=0,
                  padx=self.unit * 2 - 1, pady=self.unit // 2 - 1, cursor="hand2", bg=COL["bg"], fg=COL["fg1"],
                  activebackground=COL["line"], activeforeground=COL["fg0"]).pack()
        return wrap

    # -- Variante Filmstreifen (Analyse) --------------------------------------

    def _build_strip(self):
        tk = self.tk
        u = self.unit
        self.strip = tk.Frame(self.content, bg=COL["bg"])
        self.canvas = tk.Canvas(self.strip, width=self.width, height=int(u * 5.2), bg=COL["bar"],
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="x")
        row = tk.Frame(self.strip, bg=COL["bg"])
        row.pack(fill="x", pady=(int(u * 1.5), 0))
        self.stage = tk.Label(row, font=self.f["body"], bg=COL["bg"], fg=COL["fg1"])
        self.stage.pack(side="left")
        self.count = tk.Label(row, font=self.f["mono"], bg=COL["bg"], fg=COL["fg3"])
        self.count.pack(side="right")

    def _draw_strip(self, cells):
        c, u, w = self.canvas, self.unit, self.width
        c.delete("all")
        pad, gap = u, max(1, u // 4)
        ph, cell_h = max(2, int(u * 0.7)), int(u * 2.6)
        holes = 22
        hole_w = (w - 2 * pad) / (holes * 1.9)
        step = (w - 2 * pad - hole_w) / (holes - 1)
        for y in (pad * 0.6, pad * 0.6 + ph + gap * 2 + cell_h + gap * 2):
            for i in range(holes):
                x = pad + i * step
                c.create_rectangle(x, y, x + hole_w, y + ph, fill=COL["line"], outline="")
        y0 = pad * 0.6 + ph + gap * 2
        cw = (w - 2 * pad - gap * (len(cells) - 1)) / len(cells)
        for i, done in enumerate(cells):
            x = pad + i * (cw + gap)
            c.create_rectangle(x, y0, x + cw, y0 + cell_h, fill=COL["yellow"] if done else COL["line"], outline="")

    # -- Variante Kennzahlen (Bereit, Fertig) ---------------------------------

    def _build_facts(self):
        tk = self.tk
        self.facts = tk.Frame(self.content, bg=COL["bg"])
        grid = tk.Frame(self.facts, bg=COL["bg"])
        grid.pack(fill="x")
        self.fact_w = []
        for i in range(4):
            grid.columnconfigure(i, weight=1, uniform="fact")
            cell = tk.Frame(grid, bg=COL["bg"])
            cell.grid(row=0, column=i, sticky="we", padx=(0 if i == 0 else self.unit, 0))
            rule = tk.Frame(cell, height=2, bg=COL["border"])
            rule.pack(fill="x")
            num = tk.Label(cell, font=self.f["num"], bg=COL["bg"], anchor="w")
            num.pack(fill="x")
            cap = tk.Label(cell, font=self.f["cap"], bg=COL["bg"], fg=COL["fg3"], anchor="w")
            cap.pack(fill="x")
            self.fact_w.append((rule, num, cap))
        self.hint = tk.Label(self.facts, font=self.f["body"], bg=COL["bg"], fg=COL["fg2"], anchor="w",
                             justify="left", wraplength=self.width)

    def _set_facts(self, facts, hint, hint_color=COL["fg2"]):
        for (rule, num, cap), (value, label, color) in zip(self.fact_w, facts):
            rule.configure(bg=COL["border"] if color == COL["fg0"] else color)
            num.configure(text=str(value), fg=color)
            cap.configure(text=label.upper())
        self.hint.configure(text=hint, fg=hint_color)
        if hint:
            self.hint.pack(fill="x", pady=(int(self.unit * 1.5), 0))
        else:
            self.hint.pack_forget()

    # -- Zustand --------------------------------------------------------------

    def _switch(self, mode):
        if mode == self.mode:
            return
        self.mode = mode
        analysis = mode == "analysis"
        (self.facts if analysis else self.strip).pack_forget()
        (self.strip if analysis else self.facts).pack(fill="x")
        if analysis:
            self.badge.pack_forget()
        else:
            self.badge.pack(side="right")
        if mode == "done":
            self.editor = editor_for(snapshot(self.app).get("target"))
            if self.editor:
                self.primary.configure(text=self.editor[0], bg=COL["primary"], activebackground=COL["primary_h"],
                                       command=self.open_editor)
            else:
                self.primary.configure(text=say("win_open_out"), bg=COL["primary"],
                                       activebackground=COL["primary_h"], command=self.open_out)
            self.browser_btn.pack(side="right", padx=(0, self.unit))
        else:
            self.primary.configure(text=say("win_open_browser"), bg=COL["primary"], activebackground=COL["primary_h"],
                                   command=self.open_browser)
            self.browser_btn.pack_forget()

    def _badge(self, text, color):
        self.badge.configure(text=text.upper(), fg=color, highlightbackground=color,
                             highlightcolor=color, highlightthickness=1, bd=0)

    def show(self, snap):
        self._switch(snap["mode"])
        mode = snap["mode"]
        if mode == "analysis":
            self.path.configure(text=snap["folder"])
            stage, count = analysis_view(snap)
            self.stage.configure(text=stage)
            self.count.configure(text=count)
            self._draw_strip(strip_cells(snap))
        elif mode == "ready":
            self.path.configure(text=snap["folder"])
            badge, facts, hint = ready_view(snap)
            self._badge(badge, COL["info"])
            self._set_facts(facts, hint)
        else:
            self.path.configure(text="→ " + snap["out"])
            failed = mode == "failed" or bool(snap["error"])
            badge, facts, hint = result_view(snap)
            self._badge(badge, COL["red"] if failed else COL["aqua"])
            self._set_facts(facts, hint, COL["red"] if failed else COL["fg2"])

    # -- Update-Hinweis ---------------------------------------------------------

    def ask_update(self, change=None):
        """Aendert auf Wunsch und fragt nach, beides im Hintergrund (Netz); poll() zeigt das Ergebnis, denn Tk gehoert
        dem Hauptthread."""
        self.update_changes.append(change)

        def ask():
            with self.update_lock:          # der Reihe nach: der letzte Klick gilt
                due = self.update_changes.pop(0)
                if due:
                    due()
                self.update = updates.check()
        threading.Thread(target=ask, daemon=True).start()

    def show_update(self):
        state, self.update = self.update, None
        if not state or not state["allowed"]:
            return
        tk = self.tk
        for old in self.update_row.winfo_children():
            old.destroy()
        if state["hint"]:
            self._show_hint(**state["hint"])
        self.update_on = tk.BooleanVar(self.root, state["enabled"])
        tk.Checkbutton(self.update_row, text=say("win_update_check"), variable=self.update_on, font=self.f["body"],
                       bg=COL["bg"], fg=COL["fg2"], activebackground=COL["bg"], activeforeground=COL["fg0"],
                       selectcolor=COL["bg"], highlightthickness=0, bd=0,
                       command=lambda: self.ask_update(lambda on=self.update_on.get(): updates.set_enabled(on)),
                       ).pack(side="bottom", anchor="w")
        self.update_row.pack(fill="x", pady=(self.unit * 2, 0), before=self.btns)

    def _show_hint(self, version, url):
        row = self.tk.Frame(self.update_row, bg=COL["bg"])
        row.pack(fill="x", pady=(0, self.unit))
        self.tk.Label(row, text=say("win_update", version), font=self.f["body"], bg=COL["bg"],
                      fg=COL["info"]).pack(side="left")
        self._outline(row, say("win_update_hide"),
                      lambda: self.ask_update(lambda: updates.hide(version))).pack(side="right")
        self._outline(row, say("win_update_open"),
                      lambda: webbrowser.open(url)).pack(side="right", padx=(0, self.unit))

    # -- Aktionen -------------------------------------------------------------

    def open_browser(self):
        webbrowser.open(self.app.url)

    def open_out(self):
        snap = snapshot(self.app)
        path = snap.get("out") or snap["folder"]
        try:
            open_folder(path if os.path.isdir(path) else snap["folder"])
        except OSError:
            self.open_browser()

    def open_editor(self):
        folder = snapshot(self.app)["folder"]
        try:
            programs.launch(self.editor[1] + [folder])
        except OSError:
            self.open_out()

    def quit(self):
        self.app.stop("quit")

    def poll(self):
        if self.app.stop_reason is not None:
            text = show(STOP_TEXT.get(self.app.stop_reason, msg("stopped")))
            self.hint.configure(text=text)
            self.hint.pack(fill="x", pady=(int(self.unit * 1.5), 0))
            self.stage.configure(text=text)
            self.root.after(600, self.root.destroy)
            return
        try:
            self.show(snapshot(self.app))
            self.show_update()
        except Exception:       # noqa: BLE001 - Anzeige darf den Server nie mitreissen
            pass
        self.root.after(POLL_MS, self.poll)


def run(app):
    w = Window(app)
    w.ask_update()
    w.poll()
    w.root.mainloop()
