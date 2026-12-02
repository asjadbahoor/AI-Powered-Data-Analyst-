"""
AI Data Analyst  (ANALYST.OS) - pure-Python desktop version.

Run:   python app.py
Needs: pip install -r requirements.txt   and an ANTHROPIC_API_KEY for the AI tabs.

Same features as the web version: upload CSV/TSV/JSON/XLSX, overview + column
profile, data preview, cleaning tools, charts, AI insights, "Ask your data"
chat, per-session dataset switcher, saved history, dark/light theme, and
cleaned-CSV / Markdown-report export.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from types import SimpleNamespace

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import analysis as an

try:  # optional: real drag & drop onto the upload box
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:  # pragma: no cover
    HAS_DND = False

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 1000
STATE_FILE = Path.home() / ".ai_data_analyst" / "state.json"

# ------------------------------------------------------------------ palettes
DARK = SimpleNamespace(
    name="dark", bg="#0A0D12", surface="#12161F", surface2="#1A2029", border="#262E3A",
    borderLight="#333D4B", text="#E7ECF3", muted="#8592A3", faint="#57626F",
    signal="#4FE3C1", signalDim="#2A6E60", onSignal="#04211C",
    chatUserBg="#2A6E60", chatUserText="#EAFFFA",
    amber="#F0A94E", danger="#F0684F", violet="#8B93F8",
)
LIGHT = SimpleNamespace(
    name="light", bg="#F6F7F9", surface="#FFFFFF", surface2="#F0F2F5", border="#E3E7ED",
    borderLight="#CBD2DC", text="#171B21", muted="#5B6472", faint="#98A1AC",
    signal="#0E9C82", signalDim="#D6F3EC", onSignal="#FFFFFF",
    chatUserBg="#0E9C82", chatUserText="#FFFFFF",
    amber="#B8720A", danger="#C43F2E", violet="#5B62D6",
)


def _rgb(h):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def blend(fg, bg, a):
    """Tk has no alpha, so mix fg over bg ourselves (like rgba() in the web app)."""
    f, b = _rgb(fg), _rgb(bg)
    return "#%02x%02x%02x" % tuple(round(f[i] * a + b[i] * (1 - a)) for i in range(3))


# --------------------------------------------------------------- persistence
def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


# ------------------------------------------------------------------------ AI
def ask_claude(prompt: str, api_key: str) -> str:
    try:
        import anthropic
    except ImportError:
        raise RuntimeError("The 'anthropic' package isn't installed. Run: pip install anthropic")
    client = anthropic.Anthropic(api_key=api_key)
    resp = client.messages.create(
        model=MODEL, max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": prompt}],
    )
    return "\n".join(b.text for b in resp.content if getattr(b, "type", None) == "text").strip()


def read_dotenv_key():
    for folder in (Path(__file__).parent, Path.cwd()):
        f = folder / ".env"
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("ANTHROPIC_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


# ------------------------------------------------------------------- widgets
class Btn(tk.Label):
    """Flat label-button with hover colour (looks the same on every OS)."""

    def __init__(self, master, text, command, bg, fg, hover, border=None, font=None,
                 padx=12, pady=6, **kw):
        super().__init__(
            master, text=text, bg=bg, fg=fg, font=font, padx=padx, pady=pady, cursor="hand2",
            highlightthickness=1 if border else 0, highlightbackground=border or bg, **kw,
        )
        self._cmd, self._bg, self._hover = command, bg, hover
        self.bind("<Enter>", lambda e: self.configure(bg=self._hover))
        self.bind("<Leave>", lambda e: self.configure(bg=self._bg))
        self.bind("<Button-1>", self._click)

    def _click(self, _e):
        if self._cmd:
            self.after(1, self._cmd)  # run after this event so rebuilds are safe


class ScrollFrame(tk.Frame):
    def __init__(self, master, bg, **kw):
        super().__init__(master, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))

    def scroll(self, units):
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(units, "units")


# ================================================================== the app
class App:
    NAV = [
        ("overview", "Overview", "▣"),
        ("preview", "Data Preview", "▤"),
        ("clean", "Cleaning", "✂"),
        ("charts", "Visual Analytics", "▥"),
        ("insights", "AI Insights", "✦"),
        ("ask", "Ask Your Data", "✉"),
    ]

    def __init__(self, root):
        self.root = root
        root.title("AI Data Analyst")
        root.geometry("1320x820")
        root.minsize(1040, 660)

        fams = set(tkfont.families())
        pick = lambda c: next((f for f in c if f in fams), c[-1])
        self.f_ui = pick(["Inter", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Arial"])
        self.f_display = pick(["Space Grotesk", "Segoe UI Semibold", self.f_ui])
        self.f_mono = pick(["JetBrains Mono", "Consolas", "Menlo", "DejaVu Sans Mono", "Courier New"])

        self.state = load_state()
        self.theme = self.state.get("theme", "dark") if self.state.get("theme") in ("dark", "light") else "dark"
        self.history = self.state.get("history", [])
        self.analyses = []
        self.active_id = None
        self.tab = "overview"
        self.parse_error = ""
        self.api_key = None
        self.scroll = None
        self.q = queue.Queue()

        self.hist_col = self.cat_col = self.scatter_x = self.scatter_y = None
        self.clean_col = None
        self.custom_val = tk.StringVar(value="")
        self.question = tk.StringVar(value="")

        root.bind_all("<MouseWheel>", self._on_wheel)
        root.bind_all("<Button-4>", lambda e: self._on_wheel(e, -3))
        root.bind_all("<Button-5>", lambda e: self._on_wheel(e, 3))

        self.refresh()
        self.root.after(100, self._poll)

    # ------------------------------------------------------------ properties
    @property
    def T(self):
        return DARK if self.theme == "dark" else LIGHT

    @property
    def active(self):
        return next((a for a in self.analyses if a["id"] == self.active_id), None)

    # ------------------------------------------------------------ small helpers
    def font(self, size=10, weight="normal", fam="ui"):
        name = {"ui": self.f_ui, "display": self.f_display, "mono": self.f_mono}[fam]
        return (name, size, weight)

    def lbl(self, parent, text, size=10, weight="normal", color=None, fam="ui", **kw):
        kw.setdefault("bg", parent["bg"])
        return tk.Label(parent, text=text, font=self.font(size, weight, fam),
                        fg=color or self.T.text, **kw)

    def card(self, parent, padx=18, pady=16):
        T = self.T
        return tk.Frame(parent, bg=T.surface, highlightbackground=T.border,
                        highlightthickness=1, padx=padx, pady=pady)

    def btn(self, parent, text, cmd, kind="default", size=9, weight="normal", **kw):
        T = self.T
        if kind == "primary":
            args = dict(bg=T.signal, fg=T.onSignal, hover=blend("#ffffff", T.signal, 0.15))
            weight = "bold"
        elif kind == "danger":
            args = dict(bg=blend(T.danger, T.surface, 0.1), fg=T.danger,
                        hover=blend(T.danger, T.surface, 0.22), border=T.danger)
        elif kind == "ghost":
            args = dict(bg=parent["bg"], fg=T.muted, hover=T.surface2, border=T.borderLight)
        else:
            args = dict(bg=T.surface2, fg=T.text, hover=T.border, border=T.borderLight)
        return Btn(parent, text, cmd, font=self.font(size, weight), **args, **kw)

    def title(self, parent, text, **kw):
        return self.lbl(parent, text, 15, "bold", fam="display", **kw)

    def make_tree(self, parent, columns, rows, widths=None, height=10, stretch_last=False):
        T = self.T
        wrap = tk.Frame(parent, bg=T.surface)
        tree = ttk.Treeview(wrap, columns=columns, show="headings", height=height, style="A.Treeview")
        for i, c in enumerate(columns):
            w = (widths or {}).get(c, 120)
            tree.heading(c, text=c.upper(), anchor="w")
            tree.column(c, width=w, minwidth=60, anchor="w",
                        stretch=(stretch_last and i == len(columns) - 1))
        for r in rows:
            tree.insert("", "end", values=r)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        return wrap

    # ------------------------------------------------------------ ttk styling
    def apply_style(self):
        T = self.T
        s = ttk.Style()
        s.theme_use("clam")
        s.configure("A.Treeview", background=T.surface, fieldbackground=T.surface, foreground=T.text,
                    borderwidth=0, rowheight=30, font=self.font(9, "normal", "mono"))
        s.layout("A.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.map("A.Treeview", background=[("selected", T.surface2)], foreground=[("selected", T.text)])
        s.configure("A.Treeview.Heading", background=T.surface2, foreground=T.muted, relief="flat",
                    borderwidth=0, font=self.font(8, "bold"), padding=(10, 8))
        s.map("A.Treeview.Heading", background=[("active", T.border)])
        for orient in ("Vertical", "Horizontal"):
            s.configure(f"{orient}.TScrollbar", background=T.borderLight, troughcolor=T.bg,
                        bordercolor=T.bg, arrowcolor=T.muted, lightcolor=T.borderLight,
                        darkcolor=T.borderLight, gripcount=0, relief="flat")
            s.map(f"{orient}.TScrollbar", background=[("active", T.faint)])
        s.configure("A.TCombobox", fieldbackground=T.surface2, background=T.surface2, foreground=T.text,
                    arrowcolor=T.muted, bordercolor=T.border, lightcolor=T.surface2,
                    darkcolor=T.surface2, selectbackground=T.surface2, selectforeground=T.text, padding=5)
        s.map("A.TCombobox", fieldbackground=[("readonly", T.surface2)],
              foreground=[("readonly", T.text)], selectbackground=[("readonly", T.surface2)],
              selectforeground=[("readonly", T.text)])
        r = self.root
        r.option_add("*TCombobox*Listbox.background", T.surface2)
        r.option_add("*TCombobox*Listbox.foreground", T.text)
        r.option_add("*TCombobox*Listbox.selectBackground", T.signal)
        r.option_add("*TCombobox*Listbox.selectForeground", T.onSignal)
        r.option_add("*TCombobox*Listbox.font", self.font(9))

    # ----------------------------------------------------------- mouse wheel
    def _on_wheel(self, e, units=None):
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        if units is None:
            d = e.delta
            units = -int(d / 120) * 3 if abs(d) >= 120 else -d
        while w is not None:
            if isinstance(w, ttk.Treeview):
                return  # let the table scroll itself
            if isinstance(w, ScrollFrame):
                w.scroll(units)
                return
            w = getattr(w, "master", None)

    # --------------------------------------------------------------- refresh
    def refresh(self, keep_scroll=False):
        pos = None
        if keep_scroll and self.scroll is not None:
            try:
                pos = self.scroll.canvas.yview()[0]
            except Exception:
                pos = None
        for w in self.root.winfo_children():
            w.destroy()
        self.scroll = None
        T = self.T
        self.apply_style()
        self.root.configure(bg=T.bg)
        self.build_sidebar()
        main = tk.Frame(self.root, bg=T.bg)
        main.pack(side="left", fill="both", expand=True)
        self.build_topbar(main)
        tk.Frame(main, bg=T.border, height=1).pack(fill="x")
        self.content = tk.Frame(main, bg=T.bg)
        self.content.pack(fill="both", expand=True)
        self.build_content()
        if pos:
            def restore():
                self.root.update_idletasks()
                if self.scroll is not None:
                    self.scroll.canvas.yview_moveto(pos)
            self.root.after_idle(restore)

    def new_scroll(self):
        self.scroll = ScrollFrame(self.content, self.T.bg)
        self.scroll.pack(fill="both", expand=True)
        pad = tk.Frame(self.scroll.inner, bg=self.T.bg)
        pad.pack(fill="both", expand=True, padx=28, pady=28)
        return pad

    # --------------------------------------------------------------- sidebar
    def build_sidebar(self):
        T = self.T
        side = tk.Frame(self.root, bg=T.bg, width=230)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(self.root, bg=T.border, width=1).pack(side="left", fill="y")

        head = tk.Frame(side, bg=T.bg)
        head.pack(fill="x", padx=20, pady=(20, 20))
        self.lbl(head, "◉", 13, "bold", T.signal).pack(side="left")
        self.lbl(head, " ANALYST.OS", 11, "bold", fam="display").pack(side="left")
        toggle = Btn(head, "☀" if T.name == "dark" else "☾", self.toggle_theme, bg=T.surface2,
                     fg=T.muted, hover=T.border, border=T.border, font=self.font(10), padx=6, pady=1)
        toggle.pack(side="right")

        has = self.active is not None
        for key, label, icon in self.NAV:
            self.nav_item(side, key, label, icon, enabled=has)
        n = len(self.history)
        self.nav_item(side, "history", "History", "⟲", enabled=True, badge=str(n) if n else "")

        row = tk.Frame(side, bg=T.bg)
        row.pack(fill="x", padx=16, pady=(20, 6))
        self.lbl(row, "DATASETS", 8, color=T.faint, fam="mono").pack(side="left")
        plus = Btn(row, "+", self.browse_file, bg=T.bg, fg=T.muted, hover=T.surface2,
                   border=T.borderLight, font=self.font(9, "bold"), padx=5, pady=0)
        plus.pack(side="right")

        if not self.analyses:
            self.lbl(side, "No datasets yet", 9, color=T.faint).pack(anchor="w", padx=20, pady=4)
        for a in self.analyses:
            sel = a["id"] == self.active_id
            r = tk.Frame(side, bg=T.surface2 if sel else T.bg, cursor="hand2")
            r.pack(fill="x", padx=10, pady=1)
            dot = self.lbl(r, "●", 6, color=T.signal if sel else T.faint, bg=r["bg"])
            dot.pack(side="left", padx=(8, 4), pady=7)
            name = a["file_name"] if len(a["file_name"]) <= 20 else a["file_name"][:18] + "…"
            nm = self.lbl(r, name, 9, color=T.text if sel else T.muted, bg=r["bg"])
            nm.pack(side="left")
            x = self.lbl(r, "✕", 8, color=T.faint, bg=r["bg"], cursor="hand2")
            x.pack(side="right", padx=8)
            for w in (r, dot, nm):
                w.bind("<Button-1>", lambda e, i=a["id"]: self.root.after(1, lambda: self.select_analysis(i)))
            x.bind("<Button-1>", lambda e, i=a["id"]: self.root.after(1, lambda: self.remove_analysis(i)))

    def nav_item(self, parent, key, label, icon, enabled=True, badge=""):
        T = self.T
        sel = self.tab == key
        fg = T.text if sel else (T.muted if enabled else T.faint)
        r = tk.Frame(parent, bg=T.surface2 if sel else T.bg, cursor="hand2" if enabled else "arrow")
        r.pack(fill="x", padx=12, pady=1)
        i = self.lbl(r, icon, 10, color=fg, bg=r["bg"], width=2)
        i.pack(side="left", padx=(10, 2), pady=9)
        t = self.lbl(r, label, 10, "bold" if sel else "normal", color=fg, bg=r["bg"])
        t.pack(side="left")
        if badge:
            self.lbl(r, badge, 8, color=T.faint, fam="mono", bg=r["bg"]).pack(side="right", padx=10)
        if enabled:
            def go(e, k=key):
                self.tab = k
                self.root.after(1, self.refresh)
            for w in (r, i, t):
                w.bind("<Button-1>", go)
            if not sel:
                def enter(e):
                    for w in (r, i, t):
                        w.configure(bg=T.surface2)

                def leave(e):
                    for w in (r, i, t):
                        w.configure(bg=T.bg)
                r.bind("<Enter>", enter)
                r.bind("<Leave>", leave)

    # --------------------------------------------------------------- top bar
    def build_topbar(self, parent):
        T = self.T
        a = self.active
        bar = tk.Frame(parent, bg=T.bg)
        bar.pack(fill="x", padx=28, pady=14)
        self.lbl(bar, "●", 8, color=T.signal if a else T.faint).pack(side="left")
        self.lbl(bar, "  DATA LOADED" if a else "  AWAITING INPUT", 9, color=T.muted, fam="mono").pack(side="left")
        if a:
            p = a["profile"]
            stats = tk.Frame(bar, bg=T.bg)
            stats.pack(side="left", padx=24)
            items = [
                ("ROWS", f"{p['row_count']:,}", T.signal),
                ("COLS", str(p["col_count"]), T.signal),
                ("MISSING", str(p["total_missing"]), T.amber if p["total_missing"] else T.signal),
                ("DUPES", str(p["duplicates"]), T.danger if p["duplicates"] else T.signal),
            ]
            for name, val, color in items:
                self.lbl(stats, name + " ", 9, color=T.text, fam="mono").pack(side="left")
                self.lbl(stats, val, 9, "bold", color, fam="mono").pack(side="left", padx=(0, 18))
            self.btn(bar, "⬇ Report", self.download_report, "primary", size=9).pack(side="right")
            self.btn(bar, "⬇ Cleaned CSV", self.download_cleaned).pack(side="right", padx=8)

    # --------------------------------------------------------------- content
    def build_content(self):
        if self.tab == "history":
            self.tab_history(self.new_scroll())
        elif not self.active:
            self.tab_upload(self.new_scroll())
        elif self.tab == "ask":
            self.tab_ask(tk.Frame(self.content, bg=self.T.bg))
        else:
            fn = {"overview": self.tab_overview, "preview": self.tab_preview,
                  "clean": self.tab_clean, "charts": self.tab_charts,
                  "insights": self.tab_insights}.get(self.tab, self.tab_overview)
            fn(self.new_scroll())

    # ---------------------------------------------------------- upload screen
    def tab_upload(self, p):
        T = self.T
        wrap = tk.Frame(p, bg=T.bg)
        wrap.pack(pady=30)
        self.lbl(wrap, "Bring in your data", 22, "bold", fam="display").pack(pady=(0, 6))
        self.lbl(wrap, "CSV, TSV, JSON, or Excel. Everything runs on your computer — nothing leaves "
                       "this app except when you ask for AI insights. Each upload is kept as its own "
                       "analysis you can switch back to.",
                 10, color=T.muted, wraplength=620, justify="center").pack(pady=(0, 26))

        H = 190
        cv = tk.Canvas(wrap, width=640, height=H, bg=T.surface, highlightthickness=0, cursor="hand2")
        cv.pack()

        def draw(hot=False):
            cv.delete("all")
            cv.configure(bg=blend(T.signal, T.surface, 0.08) if hot else T.surface)
            col = T.signal if hot else T.borderLight
            cv.create_rectangle(3, 3, 637, H - 3, outline=col, dash=(6, 4), width=2)
            cv.create_text(320, 56, text="☁", fill=T.signal if hot else T.muted, font=(self.f_ui, 32))
            msg = "Drop a file here, or click to browse" if HAS_DND else "Click to browse for a file"
            cv.create_text(320, 112, text=msg, fill=T.text, font=self.font(12, "bold"))
            cv.create_text(320, 142, text=".CSV · .TSV · .JSON · .XLSX · .XLS", fill=T.faint,
                           font=self.font(9, "normal", "mono"))
        draw()
        cv.bind("<Enter>", lambda e: draw(True))
        cv.bind("<Leave>", lambda e: draw(False))
        cv.bind("<Button-1>", lambda e: self.browse_file())
        if HAS_DND:
            cv.drop_target_register(DND_FILES)
            cv.dnd_bind("<<Drop>>", lambda e: self.handle_file(self.root.tk.splitlist(e.data)[0]))

        if self.parse_error:
            err = tk.Frame(wrap, bg=blend(T.danger, T.bg, 0.08), highlightbackground=T.danger,
                           highlightthickness=1)
            err.pack(fill="x", pady=16)
            self.lbl(err, "⚠  " + self.parse_error, 10, wraplength=600, justify="left").pack(
                anchor="w", padx=14, pady=12)

    # --------------------------------------------------------------- overview
    def tab_overview(self, p):
        T = self.T
        prof = self.active["profile"]
        self.title(p, "Dataset Overview").pack(anchor="w", pady=(0, 16))
        row = tk.Frame(p, bg=T.bg)
        row.pack(fill="x", pady=(0, 24))
        stats = [
            ("Rows", f"{prof['row_count']:,}", T.signal),
            ("Columns", str(prof["col_count"]), T.signal),
            ("Missing values", str(prof["total_missing"]), T.amber if prof["total_missing"] else T.signal),
            ("Duplicate rows", str(prof["duplicates"]), T.danger if prof["duplicates"] else T.signal),
        ]
        for i, (label, val, color) in enumerate(stats):
            row.columnconfigure(i, weight=1, uniform="stat")
            c = self.card(row)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0 if i == 3 else 6))
            self.lbl(c, label.upper(), 8, color=T.muted).pack(anchor="w", pady=(0, 8))
            self.lbl(c, val, 20, "bold", color, fam="mono").pack(anchor="w")

        self.lbl(p, "Column Profile", 12, "bold", fam="display").pack(anchor="w", pady=(0, 10))
        rows = []
        for c in prof["columns"]:
            if c["type"] == "numeric":
                detail = (f"μ={an.fmt(c['mean'])}  σ={an.fmt(c['std'])}  "
                          f"range=[{an.fmt(c['min'])}, {an.fmt(c['max'])}]"
                          + (f"  ·  {c['outliers']} outliers" if c["outliers"] else ""))
            elif c["type"] == "categorical":
                detail = "top: " + ", ".join(f"{v}({n})" for v, n in c["top"][:3])
            else:
                detail = "—"
            rows.append((c["name"], c["type"].upper(),
                         f"{c['missing']} ({an.fmt(c['missing_pct'])}%)", c["unique"], detail))
        cols = ("Column", "Type", "Missing", "Unique", "Detail")
        tbl = self.make_tree(p, cols, rows, {"Column": 200, "Type": 110, "Missing": 120, "Unique": 80, "Detail": 520},
                             height=min(len(rows), 16), stretch_last=True)
        tbl.pack(fill="x")

    # ---------------------------------------------------------------- preview
    def tab_preview(self, p):
        T = self.T
        df = self.active["df"]
        self.title(p, "Data Preview").pack(anchor="w", pady=(0, 4))
        self.lbl(p, f"Showing first 100 of {len(df):,} rows.", 10, color=T.muted).pack(anchor="w", pady=(0, 16))
        cols = list(df.columns)
        rows = [tuple(str(v) for v in r) for r in df.head(100).itertuples(index=False, name=None)]
        tbl = self.make_tree(p, cols, rows, {c: 130 for c in cols}, height=18)
        tbl.pack(fill="both", expand=True)

    # --------------------------------------------------------------- cleaning
    def tab_clean(self, p):
        T = self.T
        a = self.active
        prof = a["profile"]
        names = [c["name"] for c in prof["columns"]]
        if self.clean_col not in names:
            self.clean_col = names[0]
        col = next(c for c in prof["columns"] if c["name"] == self.clean_col)

        head = tk.Frame(p, bg=T.bg)
        head.pack(fill="x", pady=(0, 16))
        self.title(head, "Data Cleaning").pack(side="left")
        self.btn(head, "⟲ Reset to original", self.reset_data, "ghost").pack(side="right")

        body = tk.Frame(p, bg=T.bg)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        left = self.card(body, padx=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 18))
        left.configure(width=260)
        self.lbl(left, "SELECT COLUMN", 8, color=T.muted).pack(anchor="w", padx=6, pady=(0, 8))
        for c in prof["columns"]:
            sel = c["name"] == self.clean_col
            r = tk.Frame(left, bg=T.surface2 if sel else T.surface, cursor="hand2")
            r.pack(fill="x", pady=1)
            nm = self.lbl(r, c["name"] if len(c["name"]) <= 22 else c["name"][:20] + "…", 10, bg=r["bg"])
            nm.pack(side="left", padx=10, pady=7)
            ws = [r, nm]
            if c["missing"] > 0:
                m = self.lbl(r, str(c["missing"]), 8, color=T.amber, fam="mono", bg=r["bg"])
                m.pack(side="right", padx=10)
                ws.append(m)
            for w in ws:
                w.bind("<Button-1>", lambda e, n=c["name"]: self.root.after(1, lambda: self.set_clean_col(n)))

        right = tk.Frame(body, bg=T.bg)
        right.grid(row=0, column=1, sticky="nsew")

        c1 = self.card(right)
        c1.pack(fill="x", pady=(0, 14))
        h = tk.Frame(c1, bg=T.surface)
        h.pack(fill="x", pady=(0, 12))
        self.lbl(h, col["name"] + "   ", 11, "bold").pack(side="left")
        self.lbl(h, col["type"].upper(), 8, color=T.signal, fam="mono").pack(side="left")

        if col["missing"] > 0:
            self.lbl(c1, f"{col['missing']} missing values ({an.fmt(col['missing_pct'])}%)", 9,
                     color=T.muted).pack(anchor="w", pady=(0, 8))
            r = tk.Frame(c1, bg=T.surface)
            r.pack(anchor="w", pady=(0, 16))
            n = col["name"]
            if col["type"] == "numeric":
                self.btn(r, "Fill with mean", lambda: self.fill(n, "mean", col)).pack(side="left", padx=(0, 8))
                self.btn(r, "Fill with median", lambda: self.fill(n, "median", col)).pack(side="left", padx=(0, 8))
            else:
                self.btn(r, "Fill with most common", lambda: self.fill(n, "mode", col)).pack(side="left", padx=(0, 8))
            tk.Entry(r, textvariable=self.custom_val, width=14, bg=T.surface2, fg=T.text,
                     insertbackground=T.text, relief="flat", highlightthickness=1,
                     highlightbackground=T.border, highlightcolor=T.signal,
                     font=self.font(9)).pack(side="left", padx=(0, 8), ipady=5)
            self.btn(r, "Fill with value", lambda: self.fill(n, "custom", col)).pack(side="left", padx=(0, 8))
            self.btn(r, "Drop rows", lambda: self.drop_missing(n), "danger").pack(side="left")

        if col["type"] == "numeric" and col["outliers"] > 0:
            lo, hi = col["bounds"]
            self.lbl(c1, f"{col['outliers']} outliers detected (IQR method, outside "
                         f"[{an.fmt(lo)}, {an.fmt(hi)}])", 9, color=T.muted).pack(anchor="w", pady=(0, 8))
            self.btn(c1, "Remove outlier rows", lambda: self.remove_outliers(col), "danger").pack(anchor="w", pady=(0, 16))

        self.lbl(c1, "Convert type", 9, color=T.muted).pack(anchor="w", pady=(0, 8))
        r = tk.Frame(c1, bg=T.surface)
        r.pack(anchor="w")
        self.btn(r, "To number", lambda: self.convert(col["name"], "number")).pack(side="left", padx=(0, 8))
        self.btn(r, "To text", lambda: self.convert(col["name"], "string")).pack(side="left")

        c2 = self.card(right)
        c2.pack(fill="x", pady=(0, 14))
        self.lbl(c2, "Whole dataset", 10, "bold").pack(anchor="w", pady=(0, 10))
        d = prof["duplicates"]
        self.btn(c2, f"Remove {d} duplicate row{'' if d == 1 else 's'}", self.remove_dupes).pack(anchor="w")

        if a["log"]:
            c3 = self.card(right)
            c3.pack(fill="x")
            self.lbl(c3, "Action log", 10, "bold").pack(anchor="w", pady=(0, 10))
            for line in a["log"]:
                r = tk.Frame(c3, bg=T.surface)
                r.pack(fill="x", pady=3)
                self.lbl(r, "✔", 9, color=T.signal).pack(side="left", anchor="n")
                self.lbl(r, " " + line, 9, color=T.muted, wraplength=620, justify="left").pack(side="left")

    # ----------------------------------------------------------------- charts
    def _style_ax(self, fig, ax):
        T = self.T
        fig.patch.set_facecolor(T.surface)
        ax.set_facecolor(T.surface)
        for sp in ax.spines.values():
            sp.set_color(T.border)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.tick_params(colors=T.faint, labelsize=7)
        ax.grid(True, color=T.border, linewidth=0.6)
        ax.set_axisbelow(True)

    def _embed(self, parent, fig, height=240):
        cv = FigureCanvasTkAgg(fig, master=parent)
        w = cv.get_tk_widget()
        w.configure(width=10, height=height, bg=self.T.surface, highlightthickness=0)
        w.pack(fill="both", expand=True)
        cv.draw()

    def _combo(self, parent, value, options, placeholder, on_change, width=22):
        var = tk.StringVar(value=value or placeholder)
        cb = ttk.Combobox(parent, textvariable=var, values=options, state="readonly",
                          style="A.TCombobox", width=width, font=self.font(9))
        cb.bind("<<ComboboxSelected>>", lambda e: self.root.after(1, lambda v=var.get(): on_change(v)))
        return cb

    def _empty_chart(self, parent):
        f = tk.Frame(parent, bg=self.T.surface, height=220)
        f.pack(fill="x")
        f.pack_propagate(False)
        self.lbl(f, "Choose a column above to plot it", 9, color=self.T.faint).pack(expand=True)

    def _set(self, attr, val):
        setattr(self, attr, val)
        self.refresh(keep_scroll=True)

    def tab_charts(self, p):
        T = self.T
        a = self.active
        df, prof = a["df"], a["profile"]
        numeric = [c["name"] for c in prof["columns"] if c["type"] == "numeric"]
        categorical = [c for c in prof["columns"] if c["type"] == "categorical"]
        for attr, opts in (("hist_col", numeric), ("scatter_x", numeric), ("scatter_y", numeric),
                           ("cat_col", [c["name"] for c in categorical])):
            if getattr(self, attr) not in opts:
                setattr(self, attr, None)

        self.title(p, "Visual Analytics").pack(anchor="w", pady=(0, 16))
        grid = tk.Frame(p, bg=T.bg)
        grid.pack(fill="x", pady=(0, 16))
        grid.columnconfigure(0, weight=1, uniform="c")
        grid.columnconfigure(1, weight=1, uniform="c")

        # distribution
        c = self.card(grid)
        c.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        h = tk.Frame(c, bg=T.surface)
        h.pack(fill="x", pady=(0, 12))
        self.lbl(h, "Distribution", 10, "bold").pack(side="left")
        self._combo(h, self.hist_col, numeric, "Choose numeric column",
                    lambda v: self._set("hist_col", v)).pack(side="right")
        labels, counts = an.histogram(df, self.hist_col) if self.hist_col else ([], [])
        if counts:
            fig = Figure(figsize=(4.6, 2.4), dpi=100)
            ax = fig.add_subplot(111)
            self._style_ax(fig, ax)
            ax.grid(False, axis="x")
            ax.bar(range(len(counts)), counts, color=T.signal, width=0.85)
            ax.set_xticks(range(len(counts)))
            ax.set_xticklabels(labels, rotation=45, ha="right")
            fig.tight_layout()
            self._embed(c, fig)
        else:
            self._empty_chart(c)

        # categories
        c = self.card(grid)
        c.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        h = tk.Frame(c, bg=T.surface)
        h.pack(fill="x", pady=(0, 12))
        self.lbl(h, "Category counts", 10, "bold").pack(side="left")
        self._combo(h, self.cat_col, [x["name"] for x in categorical], "Choose category column",
                    lambda v: self._set("cat_col", v)).pack(side="right")
        top = next((x["top"] for x in categorical if x["name"] == self.cat_col), [])
        if top:
            fig = Figure(figsize=(4.6, 2.4), dpi=100)
            ax = fig.add_subplot(111)
            self._style_ax(fig, ax)
            ax.grid(False, axis="y")
            names = [str(v)[:16] for v, _ in top]
            ax.barh(range(len(top)), [n for _, n in top], color=T.violet, height=0.75)
            ax.set_yticks(range(len(top)))
            ax.set_yticklabels(names)
            ax.invert_yaxis()
            fig.tight_layout()
            self._embed(c, fig)
        else:
            self._empty_chart(c)

        # scatter
        c = self.card(p)
        c.pack(fill="x", pady=(0, 16))
        h = tk.Frame(c, bg=T.surface)
        h.pack(fill="x", pady=(0, 12))
        self.lbl(h, "Scatter — relationship between two numeric columns", 10, "bold").pack(side="left")
        self._combo(h, self.scatter_y, numeric, "Y axis", lambda v: self._set("scatter_y", v), 16).pack(side="right")
        self._combo(h, self.scatter_x, numeric, "X axis", lambda v: self._set("scatter_x", v), 16).pack(side="right", padx=8)
        xs, ys = an.scatter_points(df, self.scatter_x, self.scatter_y) if (self.scatter_x and self.scatter_y) else ([], [])
        if xs:
            fig = Figure(figsize=(9, 2.8), dpi=100)
            ax = fig.add_subplot(111)
            self._style_ax(fig, ax)
            ax.scatter(xs, ys, s=14, color=T.amber, alpha=0.85, linewidths=0)
            ax.set_xlabel(self.scatter_x, color=T.faint, fontsize=8)
            ax.set_ylabel(self.scatter_y, color=T.faint, fontsize=8)
            fig.tight_layout()
            self._embed(c, fig, 270)
        else:
            self._empty_chart(c)

        # correlation matrix
        if len(prof["numeric_cols"]) >= 2:
            c = self.card(p)
            c.pack(fill="x")
            self.lbl(c, "Correlation matrix", 10, "bold").pack(anchor="w", pady=(0, 14))
            nc = prof["numeric_cols"][:15]
            if len(prof["numeric_cols"]) > 15:
                self.lbl(c, "Showing the first 15 numeric columns.", 8, color=T.faint).pack(anchor="w", pady=(0, 8))
            g = tk.Frame(c, bg=T.surface)
            g.pack(anchor="w")
            short = lambda s: s if len(s) <= 11 else s[:10] + "…"
            for j, col in enumerate(nc):
                self.lbl(g, short(col["name"]).upper(), 7, color=T.muted, bg=T.surface).grid(
                    row=0, column=j + 1, padx=1, pady=(0, 4))
            for i, c1 in enumerate(nc):
                self.lbl(g, short(c1["name"]).upper(), 7, color=T.muted, bg=T.surface, anchor="e").grid(
                    row=i + 1, column=0, sticky="e", padx=(0, 8))
                for j in range(len(nc)):
                    v = prof["corr"][i][j]
                    tint = blend(T.signal if v >= 0 else T.danger, T.surface, min(abs(v), 1) * 0.55)
                    tk.Label(g, text=an.fmt(v), bg=tint, fg=T.text, font=self.font(8, "normal", "mono"),
                             width=9, pady=5).grid(row=i + 1, column=j + 1, padx=1, pady=1)

    # --------------------------------------------------------------- insights
    def tab_insights(self, p):
        T = self.T
        a = self.active
        head = tk.Frame(p, bg=T.bg)
        head.pack(fill="x", pady=(0, 16))
        self.title(head, "AI Insights").pack(side="left")
        if a["insights_loading"]:
            label = "Analyzing…"
        else:
            label = "✦ Regenerate" if a["insights"] else "✦ Generate insights"
        b = self.btn(head, label, None if a["insights_loading"] else self.generate_insights,
                     "primary", size=10, padx=16, pady=8)
        b.pack(side="right")

        if a["insights_err"]:
            c = self.card(p)
            c.configure(highlightbackground=T.danger)
            c.pack(fill="x", pady=(0, 16))
            self.lbl(c, "⚠  " + a["insights_err"], 10, color=T.danger, wraplength=760, justify="left").pack(anchor="w")
        bullets = [l for l in a["insights"].split("\n") if l.strip().startswith("-")]
        if not bullets and not a["insights_loading"] and not a["insights_err"]:
            c = self.card(p)
            c.pack(fill="x")
            self.lbl(c, "Generate a plain-English summary of trends, correlations, anomalies, and "
                        "data quality issues found in your dataset.", 10, color=T.muted,
                     wraplength=760, justify="left").pack(anchor="w")
        if bullets:
            c = self.card(p)
            c.pack(fill="x")
            for b_ in bullets:
                r = tk.Frame(c, bg=T.surface)
                r.pack(fill="x", pady=6)
                self.lbl(r, "›", 12, "bold", T.signal).pack(side="left", anchor="n", padx=(0, 8))
                self.lbl(r, b_.lstrip()[1:].strip(), 10, wraplength=760, justify="left").pack(side="left")

    # -------------------------------------------------------------------- ask
    def tab_ask(self, p):
        T = self.T
        a = self.active
        p.pack(fill="both", expand=True, padx=28, pady=28)
        wrap = tk.Frame(p, bg=T.bg, width=780)
        wrap.pack(side="left", fill="y")
        wrap.pack_propagate(False)
        self.title(wrap, "Ask Your Data").pack(anchor="w", pady=(0, 16))

        bottom = tk.Frame(wrap, bg=T.bg)
        bottom.pack(side="bottom", fill="x", pady=(14, 0))
        ent = tk.Entry(bottom, textvariable=self.question, bg=T.surface, fg=T.text,
                       insertbackground=T.text, relief="flat", highlightthickness=1,
                       highlightbackground=T.border, highlightcolor=T.signal, font=self.font(10))
        ent.pack(side="left", fill="x", expand=True, ipady=9)
        ent.bind("<Return>", lambda e: self.root.after(1, self.ask_question))
        send = self.btn(bottom, "➤", None if a["ask_loading"] else self.ask_question, "primary",
                        size=11, padx=18, pady=7)
        send.pack(side="left", padx=(10, 0))

        sf = ScrollFrame(wrap, T.bg)
        sf.pack(fill="both", expand=True)
        self.chat_scroll = sf
        inner = sf.inner
        if not a["chat"]:
            c = self.card(inner)
            c.pack(fill="x")
            self.lbl(c, 'Ask things like "what are the most important trends?", "which column '
                        'correlates most with X?", or "are there any anomalies?"', 10, color=T.muted,
                     wraplength=700, justify="left").pack(anchor="w")
        for m in a["chat"]:
            row = tk.Frame(inner, bg=T.bg)
            row.pack(fill="x", pady=5, padx=(0, 8))
            user = m["role"] == "user"
            bub = tk.Label(row, text=m["text"], wraplength=520, justify="left", anchor="w",
                           font=self.font(10), padx=14, pady=10,
                           bg=T.chatUserBg if user else T.surface,
                           fg=T.chatUserText if user else T.text,
                           highlightthickness=0 if user else 1, highlightbackground=T.border)
            bub.pack(side="right" if user else "left")
        if a["ask_loading"]:
            self.lbl(inner, "⏳ Thinking…", 9, color=T.muted).pack(anchor="w", pady=6)

        def finish():
            self.root.update_idletasks()
            sf.canvas.yview_moveto(1.0)
            ent.focus_set()
            ent.icursor("end")
        self.root.after_idle(finish)

    # ---------------------------------------------------------------- history
    def tab_history(self, p):
        T = self.T
        head = tk.Frame(p, bg=T.bg)
        head.pack(fill="x", pady=(0, 16))
        left = tk.Frame(head, bg=T.bg)
        left.pack(side="left")
        self.title(left, "Analysis History").pack(anchor="w")
        self.lbl(left, "Saved on this computer, across sessions. Datasets still open in this window can "
                       "be reopened directly; others need re-uploading to continue working on them.",
                 9, color=T.muted, wraplength=700, justify="left").pack(anchor="w", pady=(2, 0))
        if self.history:
            self.btn(head, "🗑 Clear all", self.clear_history, "ghost").pack(side="right", anchor="n")

        if not self.history:
            c = self.card(p)
            c.pack(fill="x")
            self.lbl(c, "No past analyses yet — upload a dataset to get started.", 10, color=T.muted).pack(anchor="w")
            return
        live = {a["id"] for a in self.analyses}
        for e in self.history:
            c = self.card(p)
            c.pack(fill="x", pady=5)
            top = tk.Frame(c, bg=T.surface)
            top.pack(fill="x", pady=(0, 8))
            info = tk.Frame(top, bg=T.surface)
            info.pack(side="left")
            self.lbl(info, e["fileName"], 11, "bold").pack(anchor="w")
            when = datetime.fromtimestamp(e["timestamp"] / 1000).strftime("%b %d · %I:%M %p")
            self.lbl(info, when, 8, color=T.faint, fam="mono").pack(anchor="w", pady=(2, 0))
            acts = tk.Frame(top, bg=T.surface)
            acts.pack(side="right")
            if e["id"] in live:
                self.btn(acts, "Reopen", lambda i=e["id"]: self.reopen(i), "primary").pack(side="left", padx=(0, 8))
            self.btn(acts, "🗑", lambda i=e["id"]: self.delete_history(i), "ghost").pack(side="left")
            stats = tk.Frame(c, bg=T.surface)
            stats.pack(anchor="w", pady=(0, 6))
            for txt, col in [(f"{e['rowCount']:,} rows", T.muted), (f"{e['colCount']} cols", T.muted),
                             (f"{e['missing']} missing", T.amber if e["missing"] else T.muted),
                             (f"{e['duplicates']} dupes", T.danger if e["duplicates"] else T.muted)]:
                self.lbl(stats, txt, 8, color=col, fam="mono").pack(side="left", padx=(0, 16))
            if e.get("log"):
                n = len(e["log"])
                self.lbl(stats, f"{n} cleaning action{'' if n == 1 else 's'}", 8, color=T.muted, fam="mono").pack(side="left")
            for b_ in [l for l in (e.get("insights") or "").split("\n") if l.strip().startswith("-")][:3]:
                r = tk.Frame(c, bg=T.surface)
                r.pack(fill="x", pady=2)
                self.lbl(r, "›", 9, color=T.signal).pack(side="left", anchor="n", padx=(0, 6))
                self.lbl(r, b_.lstrip()[1:].strip(), 9, wraplength=720, justify="left").pack(side="left")
            if e["id"] not in live:
                self.lbl(c, "Re-upload this file to continue analyzing it.", 8, color=T.faint).pack(anchor="w", pady=(6, 0))

    # ================================================================ actions
    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.state["theme"] = self.theme
        save_state(self.state)
        self.refresh(keep_scroll=True)

    def browse_file(self):
        path = filedialog.askopenfilename(
            title="Choose a dataset",
            filetypes=[("Data files", "*.csv *.tsv *.json *.xlsx *.xls"), ("All files", "*.*")],
        )
        if path:
            self.handle_file(path)

    def handle_file(self, path):
        self.parse_error = ""
        try:
            df = an.load_file(path)
        except Exception as e:  # noqa: BLE001
            self.parse_error = str(e)
            messagebox.showerror("Couldn't open file", str(e))
            self.refresh()
            return
        a = {
            "id": f"a{int(time.time() * 1000)}", "file_name": Path(path).name,
            "timestamp": int(time.time() * 1000), "orig": df, "df": df,
            "profile": an.compute_profile(df), "log": [], "insights": "", "chat": [],
            "insights_loading": False, "insights_err": "", "ask_loading": False,
        }
        self.analyses.append(a)
        self.active_id = a["id"]
        self.tab = "overview"
        self.hist_col = self.cat_col = self.scatter_x = self.scatter_y = self.clean_col = None
        self.persist(a)
        self.refresh()

    def select_analysis(self, aid):
        self.active_id = aid
        if self.tab == "history":
            self.tab = "overview"
        self.refresh()

    def remove_analysis(self, aid):
        self.analyses = [a for a in self.analyses if a["id"] != aid]
        if self.active_id == aid:
            self.active_id = self.analyses[-1]["id"] if self.analyses else None
        self.refresh()

    def reopen(self, aid):
        self.active_id = aid
        self.tab = "overview"
        self.refresh()

    # persistence of the history list
    def persist(self, a):
        p = a["profile"]
        entry = {
            "id": a["id"], "fileName": a["file_name"], "timestamp": a["timestamp"],
            "rowCount": p["row_count"], "colCount": p["col_count"], "missing": p["total_missing"],
            "duplicates": p["duplicates"], "insights": a["insights"], "log": a["log"],
        }
        self.history = ([entry] + [e for e in self.history if e["id"] != a["id"]])[:15]
        self.state["history"] = self.history
        save_state(self.state)

    def delete_history(self, hid):
        self.history = [e for e in self.history if e["id"] != hid]
        self.state["history"] = self.history
        save_state(self.state)
        self.refresh(keep_scroll=True)

    def clear_history(self):
        self.history = []
        self.state["history"] = []
        save_state(self.state)
        self.refresh()

    # cleaning operations
    def set_clean_col(self, name):
        self.clean_col = name
        self.refresh(keep_scroll=True)

    def _apply(self, msg, new_df):
        if len(new_df) == 0:
            messagebox.showwarning("Nothing left", "That would remove every row, so it was not applied.")
            return
        a = self.active
        a["df"] = new_df
        a["log"] = ([msg] + a["log"])[:30]
        a["profile"] = an.compute_profile(new_df)
        self.persist(a)
        self.refresh(keep_scroll=True)

    def fill(self, name, method, col):
        df = self.active["df"]
        self._apply(f'Filled missing values in "{name}" using {method}',
                    an.fill_missing(df, name, method, self.custom_val.get(), col))

    def drop_missing(self, name):
        self._apply(f'Dropped rows with missing "{name}"', an.drop_missing(self.active["df"], name))

    def remove_dupes(self):
        self._apply("Removed duplicate rows", an.remove_duplicates(self.active["df"]))

    def remove_outliers(self, col):
        self._apply(f'Removed outliers in "{col["name"]}" (IQR method)',
                    an.remove_outliers(self.active["df"], col["name"], col["bounds"]))

    def convert(self, name, to):
        self._apply(f'Converted "{name}" to {to}', an.convert_type(self.active["df"], name, to))

    def reset_data(self):
        a = self.active
        a["df"] = a["orig"]
        a["log"] = []
        a["profile"] = an.compute_profile(a["df"])
        self.persist(a)
        self.refresh(keep_scroll=True)

    # exports
    def _stem(self):
        return Path(self.active["file_name"]).stem or "dataset"

    def download_cleaned(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", initialfile=self._stem() + "_cleaned.csv",
            filetypes=[("CSV", "*.csv")])
        if path:
            self.active["df"].to_csv(path, index=False)

    def download_report(self):
        a = self.active
        path = filedialog.asksaveasfilename(
            defaultextension=".md", initialfile=self._stem() + "_report.md",
            filetypes=[("Markdown", "*.md")])
        if path:
            Path(path).write_text(
                an.build_report(a["profile"], a["file_name"], a["log"], a["insights"]), encoding="utf-8")

    # ------------------------------------------------------------------- AI
    def get_api_key(self):
        key = os.environ.get("ANTHROPIC_API_KEY") or read_dotenv_key() or self.api_key
        if not key:
            key = simpledialog.askstring(
                "Anthropic API key",
                "Enter your Anthropic API key (kept in memory for this session only).\n"
                "Tip: set the ANTHROPIC_API_KEY environment variable to skip this.",
                show="*", parent=self.root)
            if key:
                self.api_key = key.strip()
        return key.strip() if key else None

    def _run_ai(self, kind, aid, prompt, key):
        def work():
            try:
                self.q.put((kind, aid, ask_claude(prompt, key), None))
            except Exception as e:  # noqa: BLE001
                self.q.put((kind, aid, None, str(e) or "Request failed"))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, aid, text, err = self.q.get_nowait()
                a = next((x for x in self.analyses if x["id"] == aid), None)
                if not a:
                    continue
                if kind == "insights":
                    a["insights_loading"] = False
                    if err:
                        a["insights_err"] = err
                    else:
                        a["insights"] = text
                        self.persist(a)
                else:
                    a["ask_loading"] = False
                    a["chat"].append({"role": "assistant", "text":
                                      text if not err else "I couldn't reach the AI service: " + err})
                if self.active_id == aid and self.tab == kind:
                    self.refresh(keep_scroll=True)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def generate_insights(self):
        a = self.active
        if a["insights_loading"]:
            return
        key = self.get_api_key()
        if not key:
            return
        a["insights_loading"], a["insights_err"] = True, ""
        summary = an.build_summary(a["profile"], a["file_name"])
        prompt = (
            f"You are a data analyst. Here is a profile of a dataset:\n\n{summary}\n\n"
            "Write a concise executive summary (6-9 bullet points, each starting with \"- \") covering "
            "the most important trends, notable correlations, anomalies/outliers, and data quality "
            "issues. Be specific and reference actual column names and numbers. No preamble or "
            "closing remarks, just the bullets."
        )
        self._run_ai("insights", a["id"], prompt, key)
        self.refresh(keep_scroll=True)

    def ask_question(self):
        a = self.active
        q = self.question.get().strip()
        if not q or a["ask_loading"]:
            return
        key = self.get_api_key()
        if not key:
            return
        history = "\n".join(f"{'Q' if m['role'] == 'user' else 'A'}: {m['text']}" for m in a["chat"][-6:])
        a["chat"].append({"role": "user", "text": q})
        a["ask_loading"] = True
        self.question.set("")
        sample = a["df"].head(25).to_dict("records")
        summary = an.build_summary(a["profile"], a["file_name"])
        prompt = (
            "You are answering questions about a dataset for a non-technical user.\n\n"
            f"Dataset profile:\n{summary}\n\n"
            f"Sample rows (first {len(sample)} of {len(a['df'])}):\n{json.dumps(sample, default=str)}\n\n"
            + (f"Recent conversation:\n{history}\n\n" if history else "")
            + f"Question: {q}\n\nAnswer directly and concisely using the profile stats where possible. "
            "If the question needs the full dataset and you only have a sample, say so and give your "
            "best estimate from the stats provided."
        )
        self._run_ai("ask", a["id"], prompt, key)
        self.refresh()


def main():
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    app = App(root)  # noqa: F841 - keep a reference
    root.mainloop()


if __name__ == "__main__":
    main()
