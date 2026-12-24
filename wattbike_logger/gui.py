"""Interfaccia grafica Tkinter per registratore Wattbike ANT+ / BLE con Analisi Sportiva."""

from __future__ import annotations

import csv
from collections import deque
from datetime import datetime
import json
import math
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import __version__
from .analysis import (
    MultiPeakAnalysis,
    PeakMetrics,
    SinglePeakAnalysis,
    analyze_session,
    deduplicate_session_rows,
)
from .excel_export import write_csv, write_xlsx
from .live_session import LiveSession
from .prefs import (
    get_athlete_weight_pref,
    get_device_id_pref,
    get_tabata_prefs,
    get_test_mode_pref,
    set_athlete_weight_pref,
    set_device_id_pref,
    set_tabata_prefs,
    set_test_mode_pref,
)
from .recorder import timing_stats
from .updater import apply_update, check_latest_release, frozen_executable

_UI_FONT = ("Segoe UI", 10) if sys.platform.startswith("win") else ("Helvetica Neue", 10)
_UI_FONT_BOLD = (_UI_FONT[0], 10, "bold")
_UI_FONT_BIG = (_UI_FONT[0], 24, "bold")
_UI_FONT_METRIC = (_UI_FONT[0], 23, "bold")
_UI_FONT_CARD = (_UI_FONT[0], 19, "bold")
_UI_FONT_SMALL = (_UI_FONT[0], 9)
_UI_FONT_SMALL_BOLD = (_UI_FONT[0], 9, "bold")
_UI_FONT_AXIS = (_UI_FONT[0], 9)

# Shared visual language: paper, ink and a single performance accent.
_WIN_BG = "#f4f5f2"
_PANEL_BG = "#ffffff"
_INK = "#202b29"
_MUTED = "#53645f"
_ACCENT = "#146c5e"
_CHART_BG = _PANEL_BG
_CHART_PLOT = _PANEL_BG
_CHART_GRID = "#e4e9e6"
_CHART_AXIS = _MUTED
_CHART_BORDER = "#d4ddd7"
_POWER_COLOR = _ACCENT
_CAD_COLOR = "#526c85"
_DANGER = "#a23f36"


class WattbikeApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"Wattbike ANT+ / BLE Analyzer & Logger — v{__version__}")
        self.geometry("1080x820")
        self.minsize(960, 760)

        # Su macOS forza tema Light a livello di finestra Cocoa (evita dark mode ibrido illegibile)
        if sys.platform == "darwin":
            try:
                from AppKit import NSApplication, NSAppearance, NSAppearanceNameAqua

                app = NSApplication.sharedApplication()
                aqua = NSAppearance.appearanceNamed_(NSAppearanceNameAqua)
                app.setAppearance_(aqua)
                for win in app.windows():
                    win.setAppearance_(aqua)
            except Exception:
                pass

        self.configure(bg=_WIN_BG)

        self._row_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._status_queue: queue.Queue[str] = queue.Queue()
        self._ui_queue: queue.Queue[Any] = queue.Queue()
        self._arming = False
        self._armed = False
        self._close_after_stop = False
        self._tabata_job: str | None = None
        self._tabata_config: tuple[bool, int, int, int] | None = None
        self._session: LiveSession | None = None
        self._recording = False
        self._countdown_job: str | None = None
        self._power_hist: deque[tuple[float, float]] = deque(maxlen=360)
        self._cad_hist: deque[tuple[float, float]] = deque(maxlen=360)
        self._power_peak_markers: list[tuple[float, float, str]] = []
        self._cad_peak_markers: list[tuple[float, float, str]] = []
        self._peak_markers = self._power_peak_markers
        self._last_rows: list[dict[str, Any]] = []
        self._last_analysis: SinglePeakAnalysis | MultiPeakAnalysis | None = None
        self._redraw_job: str | None = None
        self._chart_anim_job: str | None = None
        self._chart_reveal = 1.0
        self._chart_anim_target = 1.0

        self._pkt_count = 0
        self._power_sum = 0.0
        self._t0: float | None = None
        self._stick_ready = False
        self._ble_ready = False
        self._busy = False
        self._last_stick_present = False
        self._ant_polling = False
        self._ant_probing = True
        self._driver_logging = False
        self._ble_poll_tick = 0
        self._session_saved = False

        self.var_test_mode = tk.StringVar(value=get_test_mode_pref("single"))
        self.var_multi_sort = tk.StringVar(value="cronologico")
        self.var_weight = tk.StringVar(value=f"{get_athlete_weight_pref(75.0):.1f}")
        self.var_weight.trace_add("write", lambda *_: self._on_weight_changed())

        tab_en, tab_w, tab_r, tab_n = get_tabata_prefs()
        self.var_tabata_enabled = tk.BooleanVar(value=tab_en)
        self.var_tabata_work = tk.StringVar(value=str(tab_w))
        self.var_tabata_rest = tk.StringVar(value=str(tab_r))
        self.var_tabata_rounds = tk.StringVar(value=str(tab_n))
        self._tabata_active = False
        self._tabata_t0: float | None = None
        self._tabata_intervals: list[tuple[float, float]] | None = None
        self._tabata_last_phase: str | None = None

        self._build_style()
        self._build_menu()
        self._build_ui()
        self._init_plots()

        self.after(100, self._poll_queues)
        self.after(150, self._bootstrap_drivers_async)
        self.after(1000, self._poll_stick_presence)
        self.after(2500, self._check_updates_async)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_style(self) -> None:
        style = ttk.Style(self)
        theme = "clam"
        try:
            style.theme_use(theme)
        except tk.TclError:
            pass

        self.configure(bg=_WIN_BG)

        style.configure(".", font=_UI_FONT, background=_WIN_BG, foreground=_INK,
                        bordercolor=_CHART_BORDER, lightcolor=_CHART_BORDER, darkcolor=_CHART_BORDER)
        style.configure("TFrame", background=_WIN_BG)
        style.configure("TLabel", background=_WIN_BG, foreground=_INK, font=_UI_FONT)
        style.configure("Title.TLabel", font=(_UI_FONT[0], 23, "bold"), foreground=_INK)
        style.configure("Big.TLabel", font=_UI_FONT_BIG, foreground=_ACCENT)
        style.configure("Status.TLabel", font=_UI_FONT_SMALL, foreground=_MUTED)
        style.configure("Header.TLabel", font=(_UI_FONT[0], 17, "bold"), foreground=_INK)
        style.configure("MetricCap.TLabel", font=(_UI_FONT[0], 11, "bold"), foreground=_INK)
        style.configure("TEntry", fieldbackground=_PANEL_BG, padding=(5, 3), insertcolor=_INK)
        style.map("TEntry", bordercolor=[("focus", _ACCENT)], fieldbackground=[("disabled", _WIN_BG)])
        style.configure("TSeparator", background=_CHART_BORDER)

        style.configure("TLabelframe", background=_WIN_BG, borderwidth=0, relief=tk.FLAT)
        style.configure("TLabelframe.Label", background=_WIN_BG, foreground=_MUTED, font=_UI_FONT_BOLD)

        style.configure("TButton", background=_PANEL_BG, foreground=_INK,
                        padding=(12, 7), borderwidth=1, relief=tk.FLAT)
        style.map("TButton", background=[("disabled", _WIN_BG), ("pressed", "#dce7e1"), ("active", "#e8eeea")],
                  foreground=[("disabled", "#86938e")], bordercolor=[("focus", _ACCENT)],
                  relief=[("!disabled", tk.FLAT)])
        for name, color, hover in (("Start", _ACCENT, "#0d5549"), ("Stop", _DANGER, "#85322b")):
            button_style = f"{name}.TButton"
            style.configure(button_style, font=_UI_FONT_BOLD, background=color, foreground="white",
                            padding=(18, 8), borderwidth=0, relief=tk.FLAT)
            style.map(button_style, background=[("disabled", "#e2e8e3"), ("pressed", hover), ("active", hover)],
                      foreground=[("disabled", "#77857e"), ("!disabled", "white")])

        style.configure("Toolbar.TButton", font=_UI_FONT, padding=(8, 4))

        style.configure("TNotebook", background=_WIN_BG, tabmargins=(0, 0, 0, 0), borderwidth=0)
        style.configure("TNotebook.Tab", background=_ACCENT, foreground="white",
                        font=_UI_FONT_BOLD, padding=(18, 8), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", _PANEL_BG), ("active", "#0d5549")],
                  foreground=[("selected", _INK)])

        # Controlli Radio / Check
        style.configure("TRadiobutton", background=_WIN_BG, foreground="#000000", font=_UI_FONT)
        style.configure("TCheckbutton", background=_WIN_BG, foreground="#000000", font=_UI_FONT)

        style.configure("Treeview", background=_PANEL_BG, foreground=_INK,
                        fieldbackground=_PANEL_BG, font=_UI_FONT, rowheight=28, borderwidth=0)
        style.configure("Treeview.Heading", background="#e4ebe5", foreground=_INK,
                        font=_UI_FONT_BOLD, relief=tk.FLAT, padding=(4, 6))
        style.map("Treeview", background=[("selected", _ACCENT)], foreground=[("selected", "white")])

    def _build_menu(self) -> None:
        menubar = tk.Menu(self)
        self.config(menu=menubar)

        # File
        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=file_menu)
        file_menu.add_command(label="Apri sessione CSV/Excel…", accelerator="Ctrl+O", command=self._on_open_file)
        file_menu.add_command(label="Salva analisi Excel (.xlsx)…", accelerator="Ctrl+S", command=self._on_export_excel)
        file_menu.add_separator()
        file_menu.add_command(label="Esci", command=self._on_close)

        # Modalità Test
        self.test_menu = test_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Modalità Test", menu=test_menu)
        test_menu.add_radiobutton(
            label="Picco Singolo",
            value="single",
            variable=self.var_test_mode,
            command=self._on_change_test_mode,
        )
        test_menu.add_radiobutton(
            label="Picco Multiplo",
            value="multi",
            variable=self.var_test_mode,
            command=self._on_change_test_mode,
        )

        # Strumenti
        tools_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Strumenti", menu=tools_menu)
        tools_menu.add_command(label="Setup / Ripristino Driver ANT+…", command=self._on_repair_drivers)

        # Aiuto
        help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Aiuto", menu=help_menu)
        help_menu.add_command(label="Informazioni su Wattbike Logger", command=self._on_about)

        self.bind("<Control-o>", lambda _e: self._on_open_file())
        self.bind("<Control-s>", lambda _e: self._on_export_excel())

    def _build_ui(self) -> None:
        masthead = ttk.Frame(self, padding=(20, 6, 20, 4))
        masthead.pack(fill=tk.X)
        ttk.Label(masthead, text="Wattbike", style="Title.TLabel").pack(side=tk.LEFT)
        ttk.Label(masthead, text=" /  Analisi sprint", style="Status.TLabel").pack(side=tk.LEFT, padx=8)
        ttk.Label(masthead, text=f"ANT+ / BLE   ·   v{__version__}", style="Status.TLabel").pack(side=tk.RIGHT)
        top_bar = ttk.Frame(self, padding=(20, 0, 20, 8))
        top_bar.pack(fill=tk.X)

        self.btn_start = ttk.Button(
            top_bar,
            text="Avvia test",
            style="Start.TButton",
            command=self._on_start,
            state=tk.DISABLED,
        )
        self.btn_start.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_stop = ttk.Button(
            top_bar,
            text="Termina test",
            style="Stop.TButton",
            command=self._on_stop,
            state=tk.DISABLED,
        )
        self.btn_stop.pack(side=tk.LEFT, padx=(0, 10))

        ttk.Separator(top_bar, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=6)

        self.btn_open = ttk.Button(
            top_bar,
            text="Apri CSV/Excel…",
            style="Toolbar.TButton",
            command=self._on_open_file,
        )
        self.btn_open.pack(side=tk.LEFT, padx=(2, 6))

        self.btn_export = ttk.Button(
            top_bar,
            text="Salva Excel…",
            style="Toolbar.TButton",
            command=self._on_export_excel,
        )
        self.btn_export.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_clear = ttk.Button(
            top_bar,
            text="Pulisci",
            style="Toolbar.TButton",
            command=self._on_clear_session,
        )
        self.btn_clear.pack(side=tk.LEFT, padx=(0, 10))

        radio_lights = tk.Frame(top_bar, bg=_WIN_BG)
        radio_lights.pack(side=tk.LEFT, padx=(4, 6))
        self._ant_light, self.lbl_ant_light = self._make_status_light(radio_lights, "ANT+")
        self._ble_light, self.lbl_ble_light = self._make_status_light(radio_lights, "BLE")

        self.btn_drivers = ttk.Button(
            top_bar,
            text="Driver ANT+",
            style="Toolbar.TButton",
            command=self._on_repair_drivers,
        )
        self.btn_drivers.pack(side=tk.RIGHT)

        ttk.Separator(self).pack(fill=tk.X, padx=20)

        opts_box = ttk.LabelFrame(self, text="CONFIGURAZIONE SESSIONE", padding=(0, 5))
        opts_box.pack(fill=tk.X, padx=20, pady=(8, 6))
        opts_radio = ttk.Frame(opts_box)
        opts_radio.pack(fill=tk.X, pady=(5, 0), side=tk.BOTTOM)

        ttk.Label(opts_box, text="Modalità:", font=_UI_FONT_BOLD).pack(side=tk.LEFT, padx=(4, 6))
        self.rb_single = ttk.Radiobutton(
            opts_box,
            text="Picco Singolo",
            value="single",
            variable=self.var_test_mode,
            command=self._on_change_test_mode,
        )
        self.rb_single.pack(side=tk.LEFT, padx=(0, 8))

        self.rb_multi = ttk.Radiobutton(
            opts_box,
            text="Picco Multiplo",
            value="multi",
            variable=self.var_test_mode,
            command=self._on_change_test_mode,
        )
        self.rb_multi.pack(side=tk.LEFT, padx=(0, 16))

        ttk.Separator(opts_box, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)

        ttk.Label(opts_box, text="Device ID:").pack(side=tk.LEFT, padx=(4, 4))
        self.var_device = tk.StringVar(value=str(get_device_id_pref(0)))
        self.ent_device = ttk.Entry(opts_box, textvariable=self.var_device, width=8)
        self.ent_device.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(opts_box, text="(0 = auto)").pack(side=tk.LEFT)

        ttk.Separator(opts_box, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8)

        ttk.Label(opts_box, text="Peso (kg):", font=_UI_FONT_BOLD).pack(side=tk.LEFT, padx=(4, 4))
        self.ent_weight_top = ttk.Entry(opts_box, textvariable=self.var_weight, width=6)
        self.ent_weight_top.pack(side=tk.LEFT, padx=(0, 4))

        self.var_ble = tk.BooleanVar(value=True)
        self.chk_ble = ttk.Checkbutton(
            opts_radio,
            text="Abilita Bluetooth LE (CPS)",
            variable=self.var_ble,
            command=self._update_start_enabled,
        )
        self.chk_ble.pack(side=tk.LEFT, padx=(4, 12))

        self.lbl_detected = ttk.Label(opts_radio, text="", style="Status.TLabel")
        self.lbl_detected.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)

        # 2b. Barra Timer Tabata (visibile in modalità Picco Multiplo)
        self.tabata_bar = ttk.LabelFrame(self, text="TIMER TABATA", padding=(0, 3))
        self.chk_tabata = ttk.Checkbutton(
            self.tabata_bar,
            text="Usa Timer Tabata",
            variable=self.var_tabata_enabled,
            command=self._on_tabata_cfg_changed,
        )
        self.chk_tabata.pack(side=tk.LEFT, padx=(4, 12))

        ttk.Label(self.tabata_bar, text="Lavoro (s):", font=_UI_FONT_BOLD).pack(side=tk.LEFT, padx=(0, 4))
        self.ent_tab_work = ttk.Entry(self.tabata_bar, textvariable=self.var_tabata_work, width=5)
        self.ent_tab_work.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(self.tabata_bar, text="Riposo (s):", font=_UI_FONT_BOLD).pack(side=tk.LEFT, padx=(0, 4))
        self.ent_tab_rest = ttk.Entry(self.tabata_bar, textvariable=self.var_tabata_rest, width=5)
        self.ent_tab_rest.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(self.tabata_bar, text="Ripetizioni:", font=_UI_FONT_BOLD).pack(side=tk.LEFT, padx=(0, 4))
        self.ent_tab_rounds = ttk.Entry(self.tabata_bar, textvariable=self.var_tabata_rounds, width=5)
        self.ent_tab_rounds.pack(side=tk.LEFT, padx=(0, 12))

        self.lbl_tabata_total = ttk.Label(self.tabata_bar, text="", style="Status.TLabel")
        self.lbl_tabata_total.pack(side=tk.LEFT, padx=6)

        for v in (self.var_tabata_work, self.var_tabata_rest, self.var_tabata_rounds):
            v.trace_add("write", lambda *_: self._on_tabata_cfg_changed())

        # 3. Metriche live (6 riquadri beveled incassati ad alto contrasto)
        # 4. Barra di stato inferiore incassata
        status_bar = tk.Frame(self, bg=_WIN_BG, height=24)
        status_bar.pack(fill=tk.X, side=tk.BOTTOM, padx=4, pady=(2, 2))

        self.lbl_status = tk.Label(status_bar, text="Preparazione radio ANT+ / BLE…", bg=_WIN_BG, fg=_MUTED, font=_UI_FONT_SMALL, anchor=tk.W)
        self.lbl_status.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        self.lbl_stats_status = tk.Label(status_bar, text="Modalità: Picco Singolo", bg=_WIN_BG, fg="#444444", font=_UI_FONT_SMALL, width=24, anchor=tk.E)
        self.lbl_stats_status.pack(side=tk.RIGHT, padx=4)

        # 5. Notebook a schede pulito stile Windows
        self.notebook = ttk.Notebook(self, padding=4)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 4))
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        # --- Tab 1: Monitor Live & Grafici ---
        self.tab_live = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(self.tab_live, text="Monitor live")

        live_header = ttk.Frame(self.tab_live)
        live_header.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(live_header, text="Andamento della sessione", style="Header.TLabel").pack(side=tk.LEFT)
        self.lbl_countdown = ttk.Label(live_header, text="", style="Header.TLabel", anchor=tk.E)
        self.lbl_countdown.pack(side=tk.RIGHT)

        # Banner live Tabata (nascosto finché non parte una sessione Tabata)
        self.tabata_live_frame = tk.Frame(
            self.tab_live,
            bg=_PANEL_BG,
            relief=tk.SUNKEN,
            bd=2,
            highlightthickness=1,
            highlightbackground=_CHART_BORDER,
        )
        self.lbl_tabata_phase = tk.Label(
            self.tabata_live_frame,
            text="LAVORO",
            bg="#1e8449",
            fg="#ffffff",
            font=(_UI_FONT[0], 14, "bold"),
            width=12,
            pady=4,
        )
        self.lbl_tabata_phase.pack(side=tk.LEFT, padx=8, pady=6)
        self.lbl_tabata_timer = tk.Label(
            self.tabata_live_frame,
            text="00:06",
            bg=_PANEL_BG,
            fg="#000000",
            font=(_UI_FONT[0], 22, "bold"),
        )
        self.lbl_tabata_timer.pack(side=tk.LEFT, padx=16, pady=4)
        self.lbl_tabata_round = tk.Label(
            self.tabata_live_frame,
            text="Round 1 / 7",
            bg=_PANEL_BG,
            fg="#222222",
            font=(_UI_FONT[0], 13, "bold"),
        )
        self.lbl_tabata_round.pack(side=tk.RIGHT, padx=14, pady=4)

        self.metrics_wrap = ttk.Frame(self.tab_live)
        self.metrics_wrap.pack(fill=tk.X, pady=(0, 6))
        self.lbl_power = self._metric_box(self.metrics_wrap, "POTENZA", "— W", 0)
        self.lbl_power.configure(fg=_ACCENT)
        self.lbl_cadence = self._metric_box(self.metrics_wrap, "CADENZA", "— rpm", 1)
        self.lbl_torque = self._metric_box(self.metrics_wrap, "COPPIA", "— Nm", 2)
        self.lbl_elapsed = self._metric_box(self.metrics_wrap, "TEMPO", "00:00", 3)
        self.lbl_avg = self._metric_box(self.metrics_wrap, "MEDIA W", "—", 4)
        self.lbl_packets = self._metric_box(self.metrics_wrap, "PACCHETTI", "0", 5)

        self.plot_frame = ttk.Frame(self.tab_live)
        self.plot_frame.pack(fill=tk.BOTH, expand=True)

        # Log driver
        self.driver_log_frame = ttk.LabelFrame(self.tab_live, text="Installazione driver ANT+", padding=6)
        log_wrap = ttk.Frame(self.driver_log_frame)
        log_wrap.pack(fill=tk.BOTH, expand=True)
        self.txt_driver_log = tk.Text(
            log_wrap,
            height=6,
            wrap=tk.WORD,
            font=_UI_FONT_SMALL,
            bg=_PANEL_BG,
            fg="#222222",
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            state=tk.DISABLED,
        )
        scroll = ttk.Scrollbar(log_wrap, command=self.txt_driver_log.yview)
        self.txt_driver_log.configure(yscrollcommand=scroll.set)
        self.txt_driver_log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._driver_log_visible = False

        # --- Tab 2: Report Analisi Risultati ---
        self.tab_report = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(self.tab_report, text="Report e analisi")
        self._build_report_tab(self.tab_report)

    def _metric_box(self, parent: ttk.Frame, caption: str, value: str, col: int) -> tk.Label:
        box = tk.Frame(
            parent,
            bg=_PANEL_BG,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
        )
        box.grid(row=0, column=col, sticky="nsew", padx=3, pady=2)
        parent.columnconfigure(col, weight=1)
        tk.Label(
            box,
            text=caption,
            bg=_PANEL_BG,
            fg="#555555",
            font=_UI_FONT_SMALL_BOLD,
            anchor=tk.W,
        ).pack(fill=tk.X, padx=6, pady=(4, 0))
        lbl = tk.Label(
            box,
            text=value,
            bg=_PANEL_BG,
            fg="#000000",
            font=_UI_FONT_METRIC,
            anchor=tk.W,
        )
        lbl.pack(fill=tk.X, padx=6, pady=(0, 4))
        return lbl

    def _build_report_tab(self, parent: ttk.Frame) -> None:
        """Costruisce i controlli della vista report (Picco Singolo e Multiplo)."""
        top_rep = ttk.Frame(parent)
        top_rep.pack(fill=tk.X, pady=(0, 6))

        self.lbl_report_title = ttk.Label(
            top_rep, text="Nessun dato analizzato. Registra una sessione o apri un file CSV.", style="Header.TLabel"
        )
        ttk.Label(top_rep, text="Risultati della sessione", style="Header.TLabel").pack(side=tk.LEFT)
        self.lbl_report_title.configure(style="Status.TLabel")
        btn_box = ttk.Frame(top_rep)
        btn_box.pack(side=tk.RIGHT)
        self.lbl_report_title.pack(anchor=tk.W, pady=(3, 0), side=tk.BOTTOM, fill=tk.X)
        ttk.Button(
            btn_box,
            text="Salva Excel…",
            command=self._on_export_excel,
            style="Toolbar.TButton",
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            btn_box,
            text="Salva CSV…",
            command=self._on_export_csv,
            style="Toolbar.TButton",
        ).pack(side=tk.LEFT, padx=4)

        # Contenitore a sovrapposizione istantanea (tkraise, nessun lag di reflow)
        self.report_container = ttk.Frame(parent)
        self.report_container.pack(fill=tk.BOTH, expand=True)
        self.report_container.rowconfigure(0, weight=1)
        self.report_container.columnconfigure(0, weight=1)

        self.frame_single_report = ttk.Frame(self.report_container)
        self.frame_single_report.grid(row=0, column=0, sticky="nsew")

        self.frame_multi_report = ttk.Frame(self.report_container)
        self.frame_multi_report.grid(row=0, column=0, sticky="nsew")

        # --- LAYOUT PICCO SINGOLO ---
        cards_frame = ttk.LabelFrame(self.frame_single_report, text=" Parametri Chiave Sprint — Picco Singolo ", padding=10)
        cards_frame.pack(fill=tk.X, pady=(0, 10))

        self.card_p_peak = self._report_card(cards_frame, "POTENZA DI PICCO (P_peak)", "—", "Massimo istantaneo", 0, 0)
        self.card_w_kg = self._report_card(cards_frame, "POTENZA W/KG", "—", "P_peak / Peso atleta", 0, 1)
        self.card_t_app = self._report_card(cards_frame, "TEMPO DI APPLICAZIONE (t_app)", "—", "Time to Peak", 0, 2)
        self.card_weight_single = self._report_entry_card(cards_frame, "PESO ATLETA", self.var_weight, "Parametro W/kg (modificabile)", 0, 3)

        self.card_cad_peak = self._report_card(cards_frame, "CADENZA AL PICCO", "—", "Cadenza corrispondente al picco", 1, 0)
        self.card_cad_max = self._report_card(cards_frame, "CADENZA MASSIMA", "—", "Picco di cadenza assoluto", 1, 1)
        self.card_torque_peak = self._report_card(cards_frame, "COPPIA AL PICCO", "—", "Coppia al picco: P / ω", 1, 2)
        self.card_torque_max = self._report_card(cards_frame, "COPPIA MASSIMA", "—", "Picco massimo di coppia", 1, 3)

        details_box = ttk.LabelFrame(self.frame_single_report, text=" Dettagli Sessione ", padding=8)
        details_box.pack(fill=tk.X)
        self.lbl_single_details = ttk.Label(details_box, text="In attesa di registrazione…", font=_UI_FONT)
        self.lbl_single_details.pack(anchor=tk.W)

        # --- LAYOUT PICCO MULTIPLO ---
        multi_summary = ttk.LabelFrame(self.frame_multi_report, text="RIEPILOGO SPRINT", padding=2)
        multi_summary.pack(fill=tk.X, pady=(0, 6))

        self.lbl_m_peaks_count = self._report_card(multi_summary, "PICCHI TOTALI", "0", "Separati da zeri", 0, 0)
        self.lbl_m_max_p = self._report_card(multi_summary, "PICCO POTENZA", "—", "Miglior sprint", 0, 1)
        self.lbl_m_w_kg = self._report_card(multi_summary, "POTENZA W/KG", "—", "Media picchi / Peso atleta", 0, 2)
        self.card_weight_multi = self._report_entry_card(multi_summary, "PESO ATLETA", self.var_weight, "Parametro W/kg (modificabile)", 0, 3)

        self.lbl_m_max_cad = self._report_card(multi_summary, "CADENZA MAX", "—", "Massimo assoluto", 1, 0)
        self.lbl_m_best_app = self._report_card(multi_summary, "MIGLIOR T_APP", "—", "Minimo tempo spinta", 1, 1)
        self.lbl_m_avg_decay_p = self._report_card(multi_summary, "DECADENZA W", "—", "Tenuta & Decadenza W", 1, 2)
        self.lbl_m_avg_decay_c = self._report_card(multi_summary, "DECADENZA CAD", "—", "Tenuta & Decadenza Cad", 1, 3)

        sort_bar = ttk.Frame(self.frame_multi_report)
        sort_bar.pack(fill=tk.X, pady=(4, 4))
        ttk.Label(sort_bar, text="Ordina per:", font=_UI_FONT_BOLD).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Radiobutton(
            sort_bar,
            text="Cronologico",
            value="cronologico",
            variable=self.var_multi_sort,
            command=self._refresh_multi_table,
        ).pack(side=tk.LEFT, padx=6)

        ttk.Radiobutton(
            sort_bar,
            text="Ranking Potenza (Decadenza)",
            value="potenza",
            variable=self.var_multi_sort,
            command=self._refresh_multi_table,
        ).pack(side=tk.LEFT, padx=6)

        ttk.Radiobutton(
            sort_bar,
            text="Ranking Cadenza",
            value="cadenza",
            variable=self.var_multi_sort,
            command=self._refresh_multi_table,
        ).pack(side=tk.LEFT, padx=6)

        tbl_frame = ttk.Frame(self.frame_multi_report)
        tbl_frame.pack(fill=tk.BOTH, expand=True)

        cols = (
            "index",
            "t_app",
            "p_peak",
            "w_kg",
            "cad_peak",
            "cad_max",
            "torque_peak",
            "decay_p_w",
            "decay_p_pct",
            "decay_c_rpm",
            "decay_c_pct",
        )
        self.tree_peaks = ttk.Treeview(tbl_frame, columns=cols, show="headings", height=9)

        col_defs = [
            ("index", "#", 45, "center"),
            ("t_app", "t_app (s)", 70, "center"),
            ("p_peak", "Picco (W)", 85, "center"),
            ("w_kg", "W/kg", 65, "center"),
            ("cad_peak", "Cad Picco", 80, "center"),
            ("cad_max", "Cad Max", 75, "center"),
            ("torque_peak", "Coppia (Nm)", 85, "center"),
            ("decay_p_w", "Δ Watt", 75, "center"),
            ("decay_p_pct", "Decad. %", 75, "center"),
            ("decay_c_rpm", "Δ Cad", 75, "center"),
            ("decay_c_pct", "Decad. Cad %", 85, "center"),
        ]
        for cid, text, width, anchor in col_defs:
            self.tree_peaks.heading(cid, text=text)
            self.tree_peaks.column(cid, width=width, anchor=anchor)

        sb_y = ttk.Scrollbar(tbl_frame, orient=tk.VERTICAL, command=self.tree_peaks.yview)
        sb_x = ttk.Scrollbar(tbl_frame, orient=tk.HORIZONTAL, command=self.tree_peaks.xview)
        self.tree_peaks.configure(yscrollcommand=sb_y.set, xscrollcommand=sb_x.set)

        tbl_frame.columnconfigure(0, weight=1)
        tbl_frame.rowconfigure(0, weight=1)
        self.tree_peaks.grid(row=0, column=0, sticky="nsew")
        sb_y.grid(row=0, column=1, sticky="ns")
        sb_x.grid(row=1, column=0, sticky="ew")
        self.tree_peaks.tag_configure("alternate", background="#f0f4f1")

        self._on_change_test_mode()

    def _report_card(
        self, parent: ttk.Frame, title: str, value: str, subtitle: str, row: int, col: int
    ) -> tuple[tk.Label, tk.Label]:
        card = tk.Frame(
            parent,
            bg=_PANEL_BG,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
        )
        card.grid(row=row, column=col, sticky="nsew", padx=3, pady=2)
        parent.columnconfigure(col, weight=1, uniform="report")

        tk.Label(
            card,
            text=title,
            bg=_PANEL_BG,
            fg="#555555",
            font=_UI_FONT_SMALL_BOLD,
            anchor=tk.W,
        ).pack(fill=tk.X, padx=6, pady=(4, 0))
        lbl_val = tk.Label(
            card,
            text=value,
            bg=_PANEL_BG,
            fg="#000000",
            font=_UI_FONT_CARD,
            anchor=tk.W,
        )
        lbl_val.pack(fill=tk.X, padx=6, pady=(1, 1))
        lbl_sub = tk.Label(
            card,
            text=subtitle,
            bg=_PANEL_BG,
            fg="#777777",
            font=_UI_FONT_SMALL,
            anchor=tk.W,
        )
        lbl_sub.pack(fill=tk.X, padx=6, pady=(0, 4))
        return lbl_val, lbl_sub

    def _report_entry_card(
        self, parent: ttk.Frame, title: str, textvariable: tk.StringVar, subtitle: str, row: int, col: int
    ) -> tuple[ttk.Entry, tk.Label]:
        card = tk.Frame(
            parent,
            bg=_PANEL_BG,
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
        )
        card.grid(row=row, column=col, sticky="nsew", padx=3, pady=2)
        parent.columnconfigure(col, weight=1, uniform="report")

        tk.Label(
            card,
            text=title,
            bg=_PANEL_BG,
            fg="#555555",
            font=_UI_FONT_SMALL_BOLD,
            anchor=tk.W,
        ).pack(fill=tk.X, padx=6, pady=(4, 0))

        val_frame = tk.Frame(card, bg=_PANEL_BG)
        val_frame.pack(fill=tk.X, padx=6, pady=(1, 1))

        ent = ttk.Entry(
            val_frame,
            textvariable=textvariable,
            font=_UI_FONT_CARD,
            width=5,
        )
        ent.pack(side=tk.LEFT)

        tk.Label(
            val_frame,
            text="kg",
            bg=_PANEL_BG,
            fg="#000000",
            font=_UI_FONT_CARD,
        ).pack(side=tk.LEFT, padx=(4, 0))

        lbl_sub = tk.Label(
            card,
            text=subtitle,
            bg=_PANEL_BG,
            fg="#777777",
            font=_UI_FONT_SMALL,
            anchor=tk.W,
        )
        lbl_sub.pack(fill=tk.X, padx=6, pady=(0, 4))
        return ent, lbl_sub

    def _get_athlete_weight(self) -> float | None:
        try:
            val = float(self.var_weight.get().replace(",", ".").strip())
            return val if math.isfinite(val) and val > 0 else None
        except (AttributeError, ValueError):
            return None

    def _on_weight_changed(self) -> None:
        w = self._get_athlete_weight()
        if w is not None:
            set_athlete_weight_pref(w)
        self._update_w_kg_display()
        self._refresh_multi_table()

    def _update_w_kg_display(self) -> None:
        w = self._get_athlete_weight()
        w_str = f"{w:.1f} kg" if w else "— kg"

        if hasattr(self, "card_w_kg"):
            if isinstance(self._last_analysis, SinglePeakAnalysis) and self._last_analysis.peak:
                p_max = self._last_analysis.peak.power_peak
                if w and w > 0 and p_max > 0:
                    val = p_max / w
                    self.card_w_kg[0].configure(text=f"{val:.1f} W/kg")
                    self.card_w_kg[1].configure(text=f"P_max ({p_max} W) / {w_str}")
                else:
                    self.card_w_kg[0].configure(text="— W/kg")
                    self.card_w_kg[1].configure(text="P_max / Peso atleta")
            else:
                self.card_w_kg[0].configure(text="— W/kg")
                self.card_w_kg[1].configure(text="P_max / Peso atleta")

        if hasattr(self, "lbl_m_w_kg"):
            if isinstance(self._last_analysis, MultiPeakAnalysis) and self._last_analysis.total_peaks > 0:
                p_avg = self._last_analysis.average_power_peak
                if w and w > 0 and p_avg > 0:
                    val = p_avg / w
                    self.lbl_m_w_kg[0].configure(text=f"{val:.1f} W/kg")
                    self.lbl_m_w_kg[1].configure(text=f"P_media ({p_avg:.0f} W) / {w_str}")
                else:
                    self.lbl_m_w_kg[0].configure(text="— W/kg")
                    self.lbl_m_w_kg[1].configure(text="Media picchi / Peso atleta")
            else:
                self.lbl_m_w_kg[0].configure(text="— W/kg")
                self.lbl_m_w_kg[1].configure(text="Media picchi / Peso atleta")

    def _on_tab_changed(self, _event: Any = None) -> None:
        """Cambio scheda immediato senza lag."""
        try:
            selected = self.notebook.select()
        except tk.TclError:
            return

        if selected == str(self.tab_report):
            rows = self._last_rows
            if not rows and self._session and self._session.rows:
                rows = self._session.snapshot_rows()
            if rows:
                self._update_analysis(rows)
        elif selected == str(self.tab_live):
            self._redraw_plots()
        self.update_idletasks()

    def _on_change_test_mode(self) -> None:
        """Cambio modalità Picco Singolo / Multiplo (senza parentesi nei testi)."""
        mode = self.var_test_mode.get()
        set_test_mode_pref(mode)
        mode_text = "Picco Singolo" if mode == "single" else "Picco Multiplo"
        if hasattr(self, "lbl_stats_status"):
            self.lbl_stats_status.configure(text=f"Modalità: {mode_text}")

        # tkraise è istantaneo e azzera il tempo di layout
        if hasattr(self, "frame_single_report") and hasattr(self, "frame_multi_report"):
            if mode == "single":
                self.frame_single_report.tkraise()
            else:
                self.frame_multi_report.tkraise()

        if hasattr(self, "tabata_bar") and hasattr(self, "notebook"):
            if mode == "multi":
                self.tabata_bar.pack(fill=tk.X, padx=20, pady=(0, 6), before=self.notebook)
                self._on_tabata_cfg_changed()
            else:
                self.tabata_bar.pack_forget()

        if self._last_rows:
            self._update_analysis(self._last_rows)
        self.update_idletasks()

    def _init_plots(self) -> None:
        wrap = ttk.Frame(self.plot_frame)
        wrap.pack(fill=tk.BOTH, expand=True)
        self.canvas_power = self._make_chart(
            wrap, "Potenza Istantanea & Picchi", "W", _POWER_COLOR, y_default=(0.0, 400.0), show_xlabel=False
        )
        self.canvas_power._show_peaks = True  # type: ignore[attr-defined]

        self.canvas_cad = self._make_chart(
            wrap, "Cadenza Istantanea", "rpm", _CAD_COLOR, y_default=(0.0, 120.0), show_xlabel=True
        )
        self.canvas_cad._show_peaks = True  # type: ignore[attr-defined]
        self._redraw_plots()

    def _make_chart(
        self,
        parent: ttk.Frame,
        title: str,
        ylabel: str,
        color: str,
        *,
        y_default: tuple[float, float],
        show_xlabel: bool,
    ) -> tk.Canvas:
        frame = ttk.Frame(parent)
        frame.grid(row=len(parent.winfo_children()) - 1, column=0, sticky="nsew", pady=3)
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(len(parent.winfo_children()) - 1, weight=1, uniform="charts")
        ttk.Label(frame, text=title, style="MetricCap.TLabel").pack(anchor=tk.W)
        canvas = tk.Canvas(
            frame,
            height=100,
            bg=_CHART_BG,
            highlightthickness=1,
            highlightbackground=_CHART_BORDER,
        )
        canvas.pack(fill=tk.BOTH, expand=True)
        canvas._line_color = color  # type: ignore[attr-defined]
        canvas._ylabel = ylabel  # type: ignore[attr-defined]
        canvas._y_default = y_default  # type: ignore[attr-defined]
        canvas._show_xlabel = show_xlabel  # type: ignore[attr-defined]
        canvas._show_peaks = False  # type: ignore[attr-defined]
        canvas.bind("<Configure>", lambda _e: self._schedule_redraw_plots())
        return canvas

    def _schedule_redraw_plots(self) -> None:
        """Evita redraw ripetuti durante il resize o cambio tab."""
        if self._redraw_job is not None:
            return
        self._redraw_job = self.after(24, self._do_scheduled_redraw)

    def _do_scheduled_redraw(self) -> None:
        self._redraw_job = None
        self._redraw_plots()

    def _cancel_chart_animation(self) -> None:
        if self._chart_anim_job is not None:
            try:
                self.after_cancel(self._chart_anim_job)
            except Exception:
                pass
            self._chart_anim_job = None

    def _animate_chart_reveal(self, duration_ms: int = 900) -> None:
        """Disegna la curva con un reveal fluido (ease-out)."""
        self._cancel_chart_animation()
        self._chart_reveal = 0.0
        self._chart_anim_target = 1.0
        started = time.perf_counter()
        dur = max(0.12, duration_ms / 1000.0)

        def tick() -> None:
            t = min(1.0, (time.perf_counter() - started) / dur)
            # ease-out cubic
            self._chart_reveal = 1.0 - (1.0 - t) ** 3
            self._redraw_plots()
            if t < 1.0:
                self._chart_anim_job = self.after(16, tick)
            else:
                self._chart_reveal = 1.0
                self._chart_anim_job = None
                self._redraw_plots()

        self._chart_anim_job = self.after(16, tick)

    @staticmethod
    def _catmull_rom_segment(
        p0: tuple[float, float],
        p1: tuple[float, float],
        p2: tuple[float, float],
        p3: tuple[float, float],
        t: float,
    ) -> tuple[float, float]:
        t2 = t * t
        t3 = t2 * t
        x = 0.5 * (
            (2.0 * p1[0])
            + (-p0[0] + p2[0]) * t
            + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
            + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
        )
        y = 0.5 * (
            (2.0 * p1[1])
            + (-p0[1] + p2[1]) * t
            + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
            + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
        )
        return (x, y)

    @classmethod
    def _smooth_series(
        cls,
        series: list[tuple[float, float]],
        *,
        samples_per_seg: int = 24,
        plot_width_px: float | None = None,
    ) -> list[tuple[float, float]]:
        """Interpolazione Catmull-Rom ad alta densità (solo visualizzazione)."""
        if len(series) <= 1:
            return list(series)
        n_pts = len(series)
        dens = samples_per_seg
        if plot_width_px is not None and n_pts > 1:
            # ~1.5 campioni per pixel: curva densa senza soffocare Tk.
            dens = max(dens, int(math.ceil((plot_width_px * 1.5) / (n_pts - 1))))
            dens = min(dens, 56)
        if len(series) == 2:
            (x0, y0), (x1, y1) = series
            n = max(16, dens)
            return [
                (x0 + (x1 - x0) * (i / n), y0 + (y1 - y0) * (i / n))
                for i in range(n + 1)
            ]

        pts = list(series)
        padded = [pts[0], *pts, pts[-1]]
        out: list[tuple[float, float]] = []
        for i in range(1, len(padded) - 2):
            p0, p1, p2, p3 = padded[i - 1], padded[i], padded[i + 1], padded[i + 2]
            for j in range(dens):
                t = j / dens
                out.append(cls._catmull_rom_segment(p0, p1, p2, p3, t))
        out.append(pts[-1])
        return out

    @staticmethod
    def _polyline_coords(
        points: list[tuple[float, float]],
        sx,
        sy,
        *,
        dx: float = 0.0,
        dy: float = 0.0,
    ) -> list[float]:
        coords: list[float] = []
        for x, y in points:
            coords.extend([sx(x) + dx, sy(y) + dy])
        return coords

    @staticmethod
    def _draw_hires_line(canvas: tk.Canvas, coords: list[float], color: str) -> None:
        """Linea fine con alone soft multi-pass (anti-aliasing simulato su Tk)."""
        if len(coords) < 4:
            return
        # Alone soft: tratti leggermente offset e più chiari.
        soft = {
            _POWER_COLOR: "#b7d7cf",
            _ACCENT: "#b7d7cf",
            _CAD_COLOR: "#b7c6d4",
        }.get(color, "#c5ccc9")
        mid = {
            _POWER_COLOR: "#6fa89b",
            _ACCENT: "#6fa89b",
            _CAD_COLOR: "#7e93a8",
        }.get(color, "#8a9692")
        for dx, dy in ((0.5, 0.0), (-0.5, 0.0), (0.0, 0.5), (0.0, -0.5)):
            shifted: list[float] = []
            for i in range(0, len(coords), 2):
                shifted.extend([coords[i] + dx, coords[i + 1] + dy])
            canvas.create_line(*shifted, fill=soft, width=3, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        canvas.create_line(*coords, fill=mid, width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND)
        canvas.create_line(*coords, fill=color, width=2, capstyle=tk.ROUND, joinstyle=tk.ROUND)

    @staticmethod
    def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
        if hi <= lo:
            hi = lo + 1.0
        span = hi - lo
        raw = span / max(n - 1, 1)
        exp = math.floor(math.log10(raw)) if raw > 0 else 0
        mag = 10.0**exp
        step = mag
        for candidate in (1.0, 2.0, 2.5, 5.0, 10.0):
            if candidate * mag >= raw * 0.9:
                step = candidate * mag
                break
        start = math.floor(lo / step) * step
        ticks: list[float] = []
        v = start
        for _ in range(n + 8):
            if v >= lo - step * 1e-6 and v <= hi + step * 1e-6:
                ticks.append(round(v, 8))
            v += step
            if v > hi + step:
                break
        return ticks or [lo, hi]

    def _draw_series(
        self,
        canvas: tk.Canvas,
        series: deque[tuple[float, float]],
        *,
        markers: list[tuple[float, float, str]] | None = None,
    ) -> None:
        # Non ridisegnare se la canvas non è mappata a schermo (es. tab nascosto)
        if not canvas.winfo_ismapped():
            return

        canvas.delete("all")
        w = max(int(canvas.winfo_width()), 40)
        h = max(int(canvas.winfo_height()), 40)
        left, right, top = 58, 28, 12
        bottom = 37 if getattr(canvas, "_show_xlabel", False) else 23
        plot_w = max(w - left - right, 10)
        plot_h = max(h - top - bottom, 10)
        x0, y0 = left, top
        x1, y1 = left + plot_w, top + plot_h

        y_def = getattr(canvas, "_y_default", (0.0, 1.0))
        color = getattr(canvas, "_line_color", "#333333")
        ylabel = getattr(canvas, "_ylabel", "")

        if len(series) >= 1:
            xs = [p[0] for p in series]
            ys = [p[1] for p in series]
            xmin, xmax = min(xs), max(xs)
            ymin, ymax = min(ys), max(ys)
            if xmax - xmin < 5:
                xmax = xmin + 5
            pad_x = (xmax - xmin) * 0.04
            xmax = xmax + pad_x
            ymin = min(ymin, y_def[0])
            ymax = max(ymax, y_def[1] * 0.25, ymin + 1)
            pad_y = (ymax - ymin) * 0.1
            ymin = max(0.0, ymin - pad_y) if ymin >= 0 else ymin - pad_y
            ymax = ymax + pad_y
        else:
            xmin, xmax = 0.0, 60.0
            ymin, ymax = y_def

        canvas.create_rectangle(x0, y0, x1, y1, fill=_CHART_PLOT, outline=_CHART_BORDER)

        y_ticks = self._nice_ticks(ymin, ymax, 5)
        x_ticks = self._nice_ticks(xmin, xmax, 6)

        def sx(x: float) -> float:
            span = xmax - xmin if xmax > xmin else 1.0
            return x0 + (x - xmin) / span * plot_w

        def sy(y: float) -> float:
            span = ymax - ymin if ymax > ymin else 1.0
            return y1 - (y - ymin) / span * plot_h

        for yt in y_ticks:
            py = sy(yt)
            if py < y0 - 1 or py > y1 + 1:
                continue
            canvas.create_line(x0, py, x1, py, fill=_CHART_GRID, width=1)
            label = f"{yt:.0f}" if abs(yt) >= 10 or abs(yt - round(yt)) < 1e-6 else f"{yt:.1f}"
            canvas.create_text(x0 - 6, py, text=label, anchor=tk.E, fill=_CHART_AXIS, font=_UI_FONT_AXIS)

        for xt in x_ticks:
            px = sx(xt)
            if px < x0 - 1 or px > x1 + 1:
                continue
            canvas.create_line(px, y0, px, y1, fill=_CHART_GRID, width=1)
            label = f"{xt:.0f}" if abs(xt) >= 10 or abs(xt - round(xt)) < 1e-6 else f"{xt:.1f}"
            canvas.create_text(px, y1 + 4, text=label, anchor=tk.N, fill=_CHART_AXIS, font=_UI_FONT_AXIS)

        canvas.create_line(x0, y0, x0, y1, fill=_CHART_AXIS, width=1)
        canvas.create_line(x0, y1, x1, y1, fill=_CHART_AXIS, width=1)

        canvas.create_text(12, (y0 + y1) / 2, text=ylabel, angle=90, fill=_CHART_AXIS, font=_UI_FONT_SMALL)
        if getattr(canvas, "_show_xlabel", False):
            canvas.create_text((x0 + x1) / 2, h - 3, text="tempo (s)", anchor=tk.S, fill=_CHART_AXIS, font=_UI_FONT_SMALL)

        if not series:
            canvas.create_text((x0 + x1) / 2, (y0 + y1) / 2,
                               text="Avvia un test o apri una sessione", fill=_MUTED, font=_UI_FONT_SMALL)
            return
        if len(series) == 1:
            px, py = sx(series[0][0]), sy(series[0][1])
            canvas.create_oval(px - 4, py - 4, px + 4, py + 4, fill=color, outline="")
            return

        raw_pts = list(series)
        smooth = self._smooth_series(raw_pts, plot_width_px=float(plot_w))
        reveal = max(0.0, min(1.0, float(getattr(self, "_chart_reveal", 1.0))))
        if reveal < 1.0 and len(smooth) > 2:
            cut = max(2, int(round((len(smooth) - 1) * reveal)) + 1)
            smooth = smooth[:cut]

        coords = self._polyline_coords(smooth, sx, sy)
        self._draw_hires_line(canvas, coords, color)

        # Pallini piccoli sui campioni reali (non sulla spline)
        last_idx = int((len(raw_pts) - 1) * reveal) if reveal < 1.0 else len(raw_pts) - 1
        step = 1 if len(raw_pts) <= 90 else 2
        for i, (x, y) in enumerate(raw_pts):
            if i > last_idx or (i % step) != 0:
                continue
            px, py = sx(x), sy(y)
            canvas.create_oval(px - 1.4, py - 1.4, px + 1.4, py + 1.4, fill=color, outline="", width=0)

        tip = smooth[-1]
        lx, ly = sx(tip[0]), sy(tip[1])
        canvas.create_oval(lx - 3.2, ly - 3.2, lx + 3.2, ly + 3.2, fill=color, outline=_PANEL_BG, width=1)
        canvas.create_text(
            min(lx + 8, x1 - 4),
            max(ly - 8, y0 + 4),
            text=f"{tip[1]:.0f}",
            anchor=tk.W,
            fill=color,
            font=_UI_FONT_SMALL_BOLD,
        )

        active_markers = markers if markers is not None else self._peak_markers
        if getattr(canvas, "_show_peaks", False) and active_markers and reveal > 0.92:
            for p_time, p_val, p_lbl in active_markers:
                if xmin <= p_time <= xmax and p_time <= tip[0] + 1e-6:
                    cx = sx(p_time)
                    cy = sy(p_val)
                    canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, fill="#f39c12", outline="#b03a2e", width=2)
                    canvas.create_text(
                        cx,
                        max(cy - 12, y0 + 6),
                        text=p_lbl,
                        fill="#b03a2e",
                        font=(_UI_FONT[0], 9, "bold"),
                        anchor=tk.S,
                    )

    def _set_status(self, text: str) -> None:
        self.lbl_status.configure(text=text)

    def _set_status_and_driver_log(self, text: str) -> None:
        self._set_status(text)
        self._append_driver_log(text)

    def _make_status_light(self, parent: tk.Misc, label: str) -> tuple[tk.Canvas, tk.Label]:
        wrap = tk.Frame(parent, bg=_WIN_BG)
        wrap.pack(side=tk.LEFT, padx=(0, 10))
        canvas = tk.Canvas(wrap, width=12, height=12, bg=_WIN_BG, highlightthickness=0, bd=0)
        canvas.pack(side=tk.LEFT, padx=(0, 4))
        canvas.create_oval(1, 1, 11, 11, fill="#9a9590", outline="#6e6a66", tags=("lamp",))
        lbl = tk.Label(wrap, text=label, bg=_WIN_BG, fg="#222222", font=_UI_FONT_SMALL)
        lbl.pack(side=tk.LEFT)
        return canvas, lbl

    def _set_light(self, canvas: tk.Canvas, on: bool) -> None:
        if on:
            canvas.itemconfigure("lamp", fill="#2ecc71", outline="#1e8449")
        else:
            canvas.itemconfigure("lamp", fill="#9a9590", outline="#6e6a66")

    def _show_driver_log(self, *, clear: bool = False) -> None:
        if clear:
            self.txt_driver_log.configure(state=tk.NORMAL)
            self.txt_driver_log.delete("1.0", tk.END)
            self.txt_driver_log.configure(state=tk.DISABLED)
        if not self._driver_log_visible:
            self.driver_log_frame.pack(fill=tk.X, padx=4, pady=4)
            self._driver_log_visible = True

    def _hide_driver_log(self, *, delay_ms: int = 0) -> None:
        def _do() -> None:
            if self._driver_log_visible:
                self.driver_log_frame.pack_forget()
                self._driver_log_visible = False

        if delay_ms > 0:
            self.after(delay_ms, _do)
        else:
            _do()

    def _append_driver_log(self, text: str) -> None:
        if not text:
            return
        self.txt_driver_log.configure(state=tk.NORMAL)
        self.txt_driver_log.insert(tk.END, text.rstrip() + "\n")
        self.txt_driver_log.see(tk.END)
        self.txt_driver_log.configure(state=tk.DISABLED)

    def _update_radio_status_label(self) -> None:
        ble_on = bool(self.var_ble.get()) and self._ble_ready
        if hasattr(self, "_ant_light"):
            self._set_light(self._ant_light, self._stick_ready)
            self._set_light(self._ble_light, ble_on)

    def _update_start_enabled(self) -> None:
        can = self._stick_ready or (bool(self.var_ble.get()) and self._ble_ready)
        idle = not self._busy and not self._recording
        self.btn_start.configure(
            text="VIA!" if self._armed else "Avvia test",
            state=tk.NORMAL if (self._armed or (can and idle and not self._ant_probing)) else tk.DISABLED,
        )
        for control in (self.btn_open, self.btn_export, self.btn_drivers, self.rb_single, self.rb_multi, self.chk_ble):
            control.configure(state=tk.NORMAL if idle else tk.DISABLED)
        self.test_menu.entryconfigure(0, state=tk.NORMAL if idle else tk.DISABLED)
        self.test_menu.entryconfigure(1, state=tk.NORMAL if idle else tk.DISABLED)
        self._on_tabata_cfg_changed(save=False)
        if hasattr(self, "btn_clear"):
            self.btn_clear.configure(state=tk.NORMAL if (not self._busy and not self._recording) else tk.DISABLED)
        if hasattr(self, "_ant_light"):
            self._update_radio_status_label()

    def _poll_queues(self) -> None:
        try:
            while True:
                msg = self._status_queue.get_nowait()
                self._set_status(msg)
                if self._driver_logging:
                    self._append_driver_log(msg)
        except queue.Empty:
            pass

        try:
            while True:
                row = self._row_queue.get_nowait()
                self._on_live_row(row)
        except queue.Empty:
            pass
        # Worker threads never schedule Tcl callbacks directly.
        try:
            while True:
                callback = self._ui_queue.get_nowait()
                callback()
        except queue.Empty:
            pass
        finally:
            self.after(80, self._poll_queues)

    def _on_live_row(self, row: dict[str, Any]) -> None:
        pwr = row.get("instantaneous_power_w")
        cad = row.get("cadence_rpm")
        tq = row.get("torque_nm")
        elapsed = float(row.get("elapsed_s") or 0)
        if self._t0 is None:
            self._t0 = elapsed
        self._pkt_count += 1
        if pwr is not None:
            self._power_sum += float(pwr)
            self.lbl_power.configure(text=f"{int(pwr)} W")
            self._power_hist.append((elapsed, float(pwr)))
        if cad is not None:
            self.lbl_cadence.configure(text=f"{int(cad)} rpm")
            self._cad_hist.append((elapsed, float(cad)))
        if tq is not None and str(tq).strip() != "":
            self.lbl_torque.configure(text=f"{float(tq):.1f} Nm")
        mins = int(elapsed) // 60
        secs = int(elapsed) % 60
        self.lbl_elapsed.configure(text=f"{mins:02d}:{secs:02d}")
        avg = self._power_sum / self._pkt_count if self._pkt_count else 0
        self.lbl_avg.configure(text=f"{avg:.0f}")
        self.lbl_packets.configure(text=str(self._pkt_count))
        self._chart_reveal = 1.0
        self._schedule_redraw_plots()

    def _series_with_live_trail(
        self,
        hist: deque[tuple[float, float]],
        field: str,
    ) -> deque[tuple[float, float]] | list[tuple[float, float]]:
        """Tra un campione e il successivo, estende la punta con interpolazione temporale."""
        rows = getattr(self, "_demo_rows", None)
        idx = getattr(self, "_demo_idx", None)
        t0 = getattr(self, "_demo_t0", None)
        speed = getattr(self, "_demo_speed", None)
        if not rows or idx is None or t0 is None or speed is None:
            return hist
        if idx <= 0 or idx >= len(rows) or not hist:
            return hist
        wall = (time.perf_counter() - t0) * speed
        prev = rows[idx - 1]
        nxt = rows[idx]
        t0s = float(prev.get("elapsed_s") or 0.0)
        t1s = float(nxt.get("elapsed_s") or 0.0)
        if t1s <= t0s or wall <= t0s:
            return hist
        alpha = min(1.0, max(0.0, (wall - t0s) / (t1s - t0s)))
        # ease-in-out per la punta
        alpha = alpha * alpha * (3.0 - 2.0 * alpha)
        v0 = prev.get(field)
        v1 = nxt.get(field)
        if v0 is None or v1 is None or str(v0).strip() == "" or str(v1).strip() == "":
            return hist
        t = t0s + (t1s - t0s) * alpha
        v = float(v0) + (float(v1) - float(v0)) * alpha
        out = list(hist)
        out.append((t, v))
        return out

    def _redraw_plots(self) -> None:
        if getattr(self, "canvas_power", None) is not None:
            self._draw_series(
                self.canvas_power,
                self._series_with_live_trail(self._power_hist, "instantaneous_power_w"),  # type: ignore[arg-type]
                markers=self._power_peak_markers,
            )
        if getattr(self, "canvas_cad", None) is not None:
            self._draw_series(
                self.canvas_cad,
                self._series_with_live_trail(self._cad_hist, "cadence_rpm"),  # type: ignore[arg-type]
                markers=self._cad_peak_markers,
            )

    def _clear_previous_test(self) -> None:
        """Pulisce i dati e i report del test precedente prima di avviare una nuova sessione."""
        self._cancel_chart_animation()
        self._chart_reveal = 1.0
        self._last_rows = []
        self._last_analysis = None

        if hasattr(self, "lbl_report_title"):
            self.lbl_report_title.configure(
                text="Nessun dato analizzato. Registra una sessione o apri un file CSV."
            )

        # Reset card Picco Singolo
        for card_attr in (
            "card_p_peak",
            "card_w_kg",
            "card_t_app",
            "card_cad_peak",
            "card_cad_max",
            "card_torque_peak",
            "card_torque_max",
        ):
            card = getattr(self, card_attr, None)
            if card:
                card[0].configure(text="—")
        if hasattr(self, "card_w_kg"):
            self.card_w_kg[1].configure(text="P_peak / Peso atleta")
        if hasattr(self, "lbl_single_details"):
            self.lbl_single_details.configure(text="In attesa di registrazione…")

        # Reset card Picco Multiplo
        if hasattr(self, "lbl_m_peaks_count"):
            self.lbl_m_peaks_count[0].configure(text="0")
        for card_attr in (
            "lbl_m_max_p",
            "lbl_m_w_kg",
            "lbl_m_max_cad",
            "lbl_m_best_app",
            "lbl_m_avg_decay_p",
            "lbl_m_avg_decay_c",
        ):
            card = getattr(self, card_attr, None)
            if card:
                card[0].configure(text="—")
        if hasattr(self, "lbl_m_w_kg"):
            self.lbl_m_w_kg[1].configure(text="Media picchi / Peso atleta")
        if hasattr(self, "lbl_m_avg_decay_p"):
            self.lbl_m_avg_decay_p[1].configure(text="Tenuta & Decadenza W")
        if hasattr(self, "lbl_m_avg_decay_c"):
            self.lbl_m_avg_decay_c[1].configure(text="Tenuta & Decadenza Cad")

        if hasattr(self, "tree_peaks"):
            for item in self.tree_peaks.get_children():
                self.tree_peaks.delete(item)

    def _on_clear_session(self) -> None:
        """Pulisce grafici e dati della sessione corrente (solo a sessione ferma)."""
        if self._recording or self._busy:
            return

        has_data = bool(self._last_rows or self._power_hist or self._cad_hist)
        if has_data and not self._session_saved:
            ok = messagebox.askyesno(
                "Pulisci sessione",
                "I dati della sessione corrente non sono stati salvati (né Excel né CSV).\n"
                "Sei sicuro di voler pulire i grafici e i risultati?",
            )
            if not ok:
                return

        self._reset_session_display()
        self._set_status("Grafici e sessione puliti — pronto.")

    def _reset_session_display(self) -> None:
        self._power_hist.clear()
        self._cad_hist.clear()
        self._power_peak_markers.clear()
        self._cad_peak_markers.clear()
        self._pkt_count = 0
        self._power_sum = 0.0
        self._t0 = None
        self._session_saved = False
        self._tabata_intervals = None

        self.lbl_power.configure(text="— W")
        self.lbl_cadence.configure(text="— rpm")
        self.lbl_torque.configure(text="— Nm")
        self.lbl_elapsed.configure(text="00:00")
        self.lbl_avg.configure(text="—")
        self.lbl_packets.configure(text="0")

        self._clear_previous_test()
        self._redraw_plots()

    def _on_start(self) -> None:
        if self._armed:
            self._begin_recording()
            return
        if self._recording or self._busy or self._ant_probing:
            return
        raw_dev = self.var_device.get().strip()
        try:
            device_id = int(raw_dev) if raw_dev else 0
        except ValueError:
            messagebox.showerror("Device ID", "Il Device ID deve essere un numero intero (0 = qualsiasi).")
            return

        if not 0 <= device_id <= 65535:
            messagebox.showerror("Device ID", "Il Device ID deve essere compreso tra 0 e 65535.")
            return
        if self._last_rows and not self._session_saved and not messagebox.askyesno(
            "Nuova sessione", "La sessione corrente non è salvata. Sostituirla?", parent=self
        ):
            return
        set_device_id_pref(device_id)
        self._busy = True
        self._update_start_enabled()
        self.btn_start.configure(state=tk.DISABLED)
        self.btn_stop.configure(state=tk.DISABLED)
        self.btn_clear.configure(state=tk.DISABLED)
        self.ent_device.configure(state=tk.DISABLED)
        self.lbl_detected.configure(text="")
        self.lbl_countdown.configure(text="Preparazione radio…")
        self._set_status("Attendi il VIA prima di partire.")
        self._arming = True

        self.notebook.select(self.tab_live)

        def on_device(dev_id: int, type_name: str) -> None:
            self._ui_queue.put(lambda: self._on_device_found(dev_id, type_name))

        self._tabata_config = self._get_tabata_cfg()
        self._session = session = LiveSession(
            device_id=device_id,
            mode="scan",
            on_row=lambda r: self._row_queue.put(r),
            on_status=lambda s: self._status_queue.put(s),
            on_device=on_device,
            use_ble=bool(self.var_ble.get()),
        )

        def prep() -> None:
            error = None
            try:
                session.open_stick()
            except Exception as exc:
                error = str(exc) or type(exc).__name__
            self._ui_queue.put(lambda: self._after_radio_open(error))

        threading.Thread(target=prep, daemon=True, name="ant-prep").start()

    def _after_radio_open(self, error: str | None) -> None:
        if error:
            self._abort_start(error)
            return
        self.btn_stop.configure(text="Annulla", state=tk.NORMAL)
        self._signal_deadline = time.monotonic() + 15
        self._wait_for_signal()

    def _abort_start(self, err: str) -> None:
        self._arming = False
        self.lbl_countdown.configure(text="")
        self.ent_device.configure(state=tk.NORMAL)
        self.btn_stop.configure(text="Termina test", state=tk.DISABLED)
        self._session = None
        self._busy = False
        self._update_start_enabled()
        self._set_status(f"Radio: {err}")
        messagebox.showerror(
            "Radio ANT+ / Bluetooth",
            f"Impossibile aprire la chiavetta o il Bluetooth:\n{err}\n\n"
            "Controlla che la chiavetta sia inserita, chiudi altre app e riprova.",
        )

    def _wait_for_signal(self) -> None:
        self._countdown_job = None
        session = self._session
        if not session or not session.is_ready or time.monotonic() >= self._signal_deadline:
            self._stop_session(error=(session.last_error if session else None) or "Nessun segnale Wattbike ricevuto.")
        elif session.signal_age > 3:
            self.lbl_countdown.configure(text="In attesa della Wattbike — pedala piano")
            self._countdown_job = self.after(150, self._wait_for_signal)
        elif self.var_test_mode.get() == "multi":
            self._armed = True
            self.lbl_countdown.configure(text="Pronto — attendi il VIA dell’allenatore")
            self._update_start_enabled()
        else:
            self._tick_countdown(3)

    def _tick_countdown(self, left: int) -> None:
        if left:
            self.lbl_countdown.configure(text=str(left))
            self._countdown_job = self.after(1000, lambda: self._tick_countdown(left - 1))
        elif self._session and self._session.is_ready and self._session.signal_age > 3:
            self._signal_deadline = time.monotonic() + 15
            self._wait_for_signal()
        else:
            self._begin_recording()

    def _begin_recording(self) -> None:
        self._countdown_job = None
        session = self._session
        if not session or not session.is_ready:
            self._stop_session(error=(session.last_error if session else None) or "Radio non disponibile")
            return
        try:
            self._tabata_t0 = session.begin_capture()
        except Exception as exc:
            self._stop_session(error=str(exc) or type(exc).__name__)
            return
        self._arming = self._armed = False
        self._reset_session_display()
        self._recording = True
        self._busy = False
        self._update_start_enabled()
        self.btn_stop.configure(text="Termina test", state=tk.NORMAL)
        self.lbl_countdown.configure(text="VIA! — Registrazione in corso")
        self._start_tabata_timer()
        self._watch_recording_signal()

    def _watch_recording_signal(self) -> None:
        self._countdown_job = None
        session = self._session
        if not self._recording or session is None:
            return
        if not session.is_ready:
            self._stop_session(error=session.last_error or "Radio disconnessa durante il test.")
            return
        if session.signal_age > 3:
            self.lbl_countdown.configure(text="Registrazione attiva — segnale Wattbike assente")
        else:
            self.lbl_countdown.configure(text="VIA! — Registrazione in corso")
        self._countdown_job = self.after(500, self._watch_recording_signal)

    def _get_tabata_cfg(self) -> tuple[bool, int, int, int]:
        enabled = bool(self.var_tabata_enabled.get()) and self.var_test_mode.get() == "multi"
        try:
            w = max(1, int(self.var_tabata_work.get().strip()))
        except (ValueError, AttributeError):
            w = 6
        try:
            r = max(1, int(self.var_tabata_rest.get().strip()))
        except (ValueError, AttributeError):
            r = 24
        try:
            n = max(1, int(self.var_tabata_rounds.get().strip()))
        except (ValueError, AttributeError):
            n = 7
        return enabled, w, r, n

    def _on_tabata_cfg_changed(self, *, save: bool = True) -> None:
        _, w, r, n = self._get_tabata_cfg()
        enabled = bool(self.var_tabata_enabled.get())
        if save:
            set_tabata_prefs(enabled, w, r, n)
        idle = not self._busy and not self._recording
        self.chk_tabata.configure(state=tk.NORMAL if idle else tk.DISABLED)
        total_s = n * w + max(0, n - 1) * r
        if hasattr(self, "lbl_tabata_total"):
            self.lbl_tabata_total.configure(
                text=f"Totale: {total_s // 60:02d}:{total_s % 60:02d} ({n} picchi)"
            )
        state = tk.NORMAL if enabled and idle else tk.DISABLED
        for ent in ("ent_tab_work", "ent_tab_rest", "ent_tab_rounds"):
            w_ent = getattr(self, ent, None)
            if w_ent:
                w_ent.configure(state=state)

    def _start_tabata_timer(self) -> None:
        enabled, w, r, n = self._tabata_config or self._get_tabata_cfg()
        if not enabled:
            self._tabata_active = False
            self._tabata_intervals = None
            return

        self._tabata_active = True
        self._tabata_last_phase = None
        self._tabata_intervals = [
            (float(i * (w + r)), float(i * (w + r) + w)) for i in range(n)
        ]
        self.tabata_live_frame.pack(fill=tk.X, pady=(0, 4), before=self.plot_frame)
        self._tick_tabata()

    def _tick_tabata(self) -> None:
        if not self._tabata_active or not self._recording or self._tabata_t0 is None:
            return

        self._tabata_job = None
        _, w, r, n = self._tabata_config or self._get_tabata_cfg()
        elapsed = time.monotonic() - self._tabata_t0
        cycle = w + r
        total_s = n * w + max(0, n - 1) * r

        if elapsed >= total_s:
            self.lbl_tabata_phase.configure(text="COMPLETATO", bg="#2c3e50")
            self.lbl_tabata_timer.configure(text="00:00")
            self.lbl_tabata_round.configure(text=f"Round {n} / {n}")
            try:
                self.bell()
            except Exception:
                pass
            self._tabata_active = False
            self._tabata_job = self.after(200, self._on_stop)
            return

        round_idx = min(n - 1, int(elapsed // cycle))
        in_cycle = elapsed - round_idx * cycle
        if in_cycle < w:
            phase = "WORK"
            rem = max(0, int(math.ceil(w - in_cycle)))
            self.lbl_tabata_phase.configure(text="LAVORO", bg="#1e8449")
        else:
            phase = "REST"
            rem = max(0, int(math.ceil(cycle - in_cycle)))
            self.lbl_tabata_phase.configure(text="RIPOSO", bg="#2874a6")

        self.lbl_tabata_timer.configure(text=f"{rem // 60:02d}:{rem % 60:02d}")
        self.lbl_tabata_round.configure(text=f"Round {round_idx + 1} / {n}")

        phase_key = f"{round_idx}:{phase}"
        if phase_key != self._tabata_last_phase:
            self._tabata_last_phase = phase_key
            try:
                self.bell()
            except Exception:
                pass

        self._tabata_job = self.after(200, self._tick_tabata)

    def _stop_tabata_timer(self) -> None:
        if self._tabata_job is not None:
            self.after_cancel(self._tabata_job)
            self._tabata_job = None
        self._tabata_active = False
        if hasattr(self, "tabata_live_frame"):
            self.tabata_live_frame.pack_forget()

    def _on_stop(self) -> None:
        if self._recording or self._arming:
            self._stop_session()

    def _stop_session(self, *, error: str | None = None) -> None:
        was_recording = self._recording
        self._arming = self._armed = False
        if self._countdown_job is not None:
            self.after_cancel(self._countdown_job)
            self._countdown_job = None
        self._stop_tabata_timer()
        self._recording = False
        self._busy = True
        self._update_start_enabled()
        self.btn_stop.configure(state=tk.DISABLED)
        self.lbl_countdown.configure(text="Arresto radio…")
        session = self._session
        self._session = None

        def worker() -> None:
            rows: list[dict[str, Any]] = []
            stop_error = None
            if session is not None:
                try:
                    rows = session.stop()
                except Exception as exc:
                    rows = session.snapshot_rows()
                    stop_error = str(exc) or type(exc).__name__
            self._ui_queue.put(lambda: self._after_stop(rows, was_recording, error or stop_error))

        threading.Thread(target=worker, daemon=True, name="ant-stop").start()

    def _after_stop(self, rows: list[dict[str, Any]], was_recording: bool, error: str | None) -> None:
        self.ent_device.configure(state=tk.NORMAL)
        self.lbl_countdown.configure(text="")
        self.btn_stop.configure(text="Termina test")
        try:
            if error:
                self._set_status(f"Radio: {error}")
                messagebox.showwarning("Radio", error, parent=self)
            if not was_recording:
                if not error:
                    self._set_status("Test annullato.")
                return
            if not rows:
                self._set_status("Nessun dato registrato")
                messagebox.showinfo("Sessione", "Nessun pacchetto ricevuto: file non creato.")
                return

            clean = deduplicate_session_rows(rows)
            self._last_rows = clean
            self._session_saved = False
            self._update_analysis(clean)
            self.notebook.select(self.tab_report)
            self._prompt_save_session(clean)
        finally:
            self._busy = False
            self._update_start_enabled()
            if self._close_after_stop:
                self._close_after_stop = False
                self.after_idle(self._on_close)

    def _prompt_save_session(self, rows: list[dict[str, Any]]) -> None:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        mode = self.var_test_mode.get()
        prefix = "wattbike_sprint_single" if mode == "single" else "wattbike_sprint_multi"
        path = filedialog.asksaveasfilename(
            title="Salva sessione con Analisi",
            defaultextension=".xlsx",
            initialfile=f"{prefix}_{stamp}.xlsx",
            filetypes=[
                ("Excel con Analisi (*.xlsx)", "*.xlsx"),
                ("CSV (*.csv)", "*.csv"),
                ("Tutti i file", "*.*"),
            ],
        )
        if not path:
            self._set_status(f"Non salvato su disco — {len(rows)} righe caricate in memoria")
            return

        out = Path(path)
        stats = timing_stats(rows)
        w = self._get_athlete_weight()
        meta = {
            "mode": f"gui/live_{mode}",
            "found_device_id": rows[-1].get("device_id") if rows else None,
            "rows": len(rows),
            "app_version": __version__,
            "athlete_weight_kg": w,
            "timing_stats_json": json.dumps(stats, ensure_ascii=False),
            "power_hz": (stats.get("standard_power") or {}).get("hz"),
        }

        try:
            if out.suffix.lower() == ".csv":
                write_csv(out, rows)
                msg = f"Salvato CSV:\n{out.resolve()}"
            else:
                if out.suffix.lower() != ".xlsx":
                    out = out.with_suffix(".xlsx")
                if self._tabata_intervals is not None:
                    meta["tabata_intervals_json"] = json.dumps(self._tabata_intervals)
                write_xlsx(out, rows, meta=meta, mode=mode, athlete_weight_kg=w, tabata_intervals=self._tabata_intervals)
                self._session_saved = True
                csv_path = out.with_suffix(".csv")
                if messagebox.askyesno("CSV", "Vuoi salvare anche il file CSV accanto al file Excel?"):
                    write_csv(csv_path, rows)
                    msg = f"Salvati:\n{out.resolve()}\n{csv_path.resolve()}"
                else:
                    msg = f"Salvato Excel con Analisi:\n{out.resolve()}"

            self._session_saved = True
            self._set_status(f"Salvate {len(rows)} righe in {out.name}")
            messagebox.showinfo("Salvataggio", msg)
        except Exception as exc:
            messagebox.showerror("Errore salvataggio", f"Impossibile salvare il file:\n{exc}")

    def _update_analysis(self, rows: list[dict[str, Any]]) -> None:
        """Esegue l'analisi sportiva e popola l'interfaccia (scheda Report e grafici)."""
        clean = deduplicate_session_rows(rows)
        self._last_rows = clean
        mode = self.var_test_mode.get()
        w = self._get_athlete_weight()
        analysis = analyze_session(
            clean,
            mode=mode,
            athlete_weight_kg=w,
            tabata_intervals=self._tabata_intervals if mode == "multi" else None,
        )
        self._last_analysis = analysis

        self._power_peak_markers.clear()
        self._cad_peak_markers.clear()

        if isinstance(analysis, SinglePeakAnalysis):
            pk = analysis.peak
            self.lbl_report_title.configure(
                text=f"Analisi Picco Singolo — {analysis.rows_count} righe, durata {analysis.session_duration:.1f} s"
            )
            if pk:
                self.card_p_peak[0].configure(text=f"{pk.power_peak} W")
                self.card_t_app[0].configure(text=f"{pk.t_app:.3f} s")
                self.card_cad_peak[0].configure(text=f"{pk.cadence_at_peak or '—'} rpm")
                self.card_cad_max[0].configure(text=f"{pk.cadence_max or '—'} rpm")
                self.card_torque_peak[0].configure(text=f"{pk.torque_at_peak or '—'} Nm")
                self.card_torque_max[0].configure(text=f"{pk.torque_max or '—'} Nm")

                self.lbl_single_details.configure(
                    text=f"Potenza media sprint: {pk.power_avg or '—'} W  |  "
                    f"Durata sforzo: {pk.duration:.2f} s  |  "
                    f"Istante cadenza max: {pk.t_cad_max or '—'} s"
                )
                self._power_peak_markers.append((pk.t_peak, float(pk.power_peak), f"{pk.power_peak}W @ {pk.t_peak:.1f}s"))
                c_val = float(pk.cadence_at_peak or 0)
                if c_val > 0:
                    self._cad_peak_markers.append(
                        (pk.t_peak, c_val, f"{int(c_val)} rpm @ {pk.t_peak:.1f}s")
                    )
            else:
                self.lbl_single_details.configure(text="Nessun picco significativo rilevato.")

        elif isinstance(analysis, MultiPeakAnalysis):
            self.lbl_report_title.configure(
                text=f"Analisi Picco Multiplo — {analysis.total_peaks} picchi rilevati"
            )
            self.lbl_m_peaks_count[0].configure(text=str(analysis.total_peaks))
            self.lbl_m_max_p[0].configure(text=f"{analysis.max_power_peak} W")
            self.lbl_m_max_cad[0].configure(text=f"{analysis.max_cadence_peak} rpm")
            self.lbl_m_best_app[0].configure(text=f"{analysis.min_app_time:.3f} s")
            self.lbl_m_avg_decay_p[0].configure(text=f"{analysis.average_decay_power_pct:.1f}%")
            self.lbl_m_avg_decay_p[1].configure(
                text=f"Tenuta: {analysis.power_ratio_pct:.1f}%  (Media: {analysis.average_power_peak:.0f} W)"
            )
            self.lbl_m_avg_decay_c[0].configure(text=f"{analysis.average_decay_cad_pct:.1f}%")
            self.lbl_m_avg_decay_c[1].configure(
                text=f"Tenuta: {analysis.cad_ratio_pct:.1f}%  (Media: {analysis.average_cadence_peak:.0f} rpm)"
            )

            for pk in analysis.peaks:
                self._power_peak_markers.append((pk.t_peak, float(pk.power_peak), f"#{pk.index}: {pk.power_peak}W"))
                c_val = float(pk.cadence_at_peak or 0)
                if c_val > 0:
                    self._cad_peak_markers.append((pk.t_peak, c_val, f"#{pk.index}: {int(c_val)} rpm"))

            self._refresh_multi_table()

        self._update_w_kg_display()
        self._schedule_redraw_plots()

    def _refresh_multi_table(self) -> None:
        """Aggiorna le righe del Treeview in base all'ordinamento selezionato."""
        if not isinstance(self._last_analysis, MultiPeakAnalysis):
            return

        for item in self.tree_peaks.get_children():
            self.tree_peaks.delete(item)

        sort_by = self.var_multi_sort.get()
        if sort_by == "potenza":
            peaks = self._last_analysis.peaks_by_power
        elif sort_by == "cadenza":
            peaks = self._last_analysis.peaks_by_cadence
        else:
            peaks = self._last_analysis.peaks

        w = self._get_athlete_weight()
        for row_index, pk in enumerate(peaks):
            if pk.index == 1:
                dec_p_w_str = "— (Base)"
                dec_p_pct_str = "—"
                dec_c_rpm_str = "—"
                dec_c_pct_str = "—"
            else:
                dec_p_w_str = f"{pk.decay_power_w:+.1f} W"
                dec_p_pct_str = f"{pk.decay_power_pct:.1f}%"
                dec_c_rpm_str = f"{pk.decay_cad_rpm:+.1f} rpm"
                dec_c_pct_str = f"{pk.decay_cad_pct:.1f}%"

            w_kg_str = f"{(pk.power_peak / w):.1f}" if w and w > 0 else "—"

            self.tree_peaks.insert(
                "",
                tk.END,
                tags=("alternate",) if row_index % 2 else (),
                values=(
                    f"#{pk.index}",
                    f"{pk.t_app:.3f}",
                    f"{pk.power_peak} W",
                    w_kg_str,
                    f"{pk.cadence_at_peak or '—'} rpm",
                    f"{pk.cadence_max or '—'} rpm",
                    f"{pk.torque_at_peak or '—'} Nm",
                    dec_p_w_str,
                    dec_p_pct_str,
                    dec_c_rpm_str,
                    dec_c_pct_str,
                ),
            )

    def _on_open_file(self) -> None:
        """Carica un file CSV o Excel precedentemente registrato per visualizzarne l'analisi."""
        if self._busy or self._recording:
            return
        if self._last_rows and not self._session_saved and not messagebox.askyesno(
            "Apri sessione", "La sessione corrente non è salvata. Sostituirla?", parent=self
        ):
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Apri file dati Wattbike",
            filetypes=[
                ("File dati", ("*.csv", "*.xlsx")),
                ("CSV", "*.csv"),
                ("Excel", "*.xlsx"),
                ("Tutti i file", "*"),
            ],
        )
        if not path:
            return

        file_path = Path(path)
        rows: list[dict[str, Any]] = []
        intervals = None

        try:
            if file_path.suffix.lower() == ".csv":
                with file_path.open("r", encoding="utf-8", errors="replace") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        if r.get("elapsed_s") is not None and str(r.get("elapsed_s")).strip() != "":
                            rows.append(r)
            else:
                import openpyxl

                wb = openpyxl.load_workbook(file_path, data_only=True)
                try:
                    sheet_name = "raw" if "raw" in wb.sheetnames else wb.sheetnames[0]
                    ws = wb[sheet_name]
                    header = [str(c.value) for c in ws[1]]
                    for row_cells in ws.iter_rows(min_row=2, values_only=True):
                        r_dict = {header[i]: row_cells[i] for i in range(min(len(header), len(row_cells)))}
                        if r_dict.get("elapsed_s") is not None:
                            rows.append(r_dict)
                    if "meta" in wb.sheetnames:
                        for key, value in wb["meta"].iter_rows(min_row=2, max_col=2, values_only=True):
                            if key == "tabata_intervals_json":
                                try:
                                    parsed = [(float(a), float(b)) for a, b in json.loads(value)]
                                    if all(math.isfinite(a) and math.isfinite(b) and 0 <= a < b for a, b in parsed):
                                        intervals = parsed
                                except (TypeError, ValueError, OverflowError):
                                    pass
                finally:
                    wb.close()

            if not rows:
                messagebox.showwarning("File vuoto", "Nessun dato valido trovato nel file.")
                return

            self.load_rows(rows, filename=file_path.name, tabata_intervals=intervals)
        except Exception as exc:
            messagebox.showerror("Errore apertura", f"Impossibile leggere il file:\n{exc}")

    def load_rows(self, rows: list[dict[str, Any]], filename: str = "", *, tabata_intervals: list[tuple[float, float]] | None = None) -> None:
        """Carica un set di record di sessione, popolando grafici, metriche e report."""
        clean = deduplicate_session_rows(rows)
        self._clear_previous_test()
        self._tabata_intervals = tabata_intervals
        self._last_rows = clean

        self._power_hist.clear()
        self._cad_hist.clear()
        self._pkt_count = len(clean)

        p_sum = 0.0
        for r in clean:
            t = float(r.get("elapsed_s") or 0.0)
            p = r.get("instantaneous_power_w")
            c = r.get("cadence_rpm")
            if p is not None and str(p).strip() != "":
                p_val = float(p)
                self._power_hist.append((t, p_val))
                p_sum += p_val
            if c is not None and str(c).strip() != "":
                self._cad_hist.append((t, float(c)))

        self._power_sum = p_sum
        if clean:
            last_r = clean[-1]
            self.lbl_power.configure(text=f"{last_r.get('instantaneous_power_w', '—')} W")
            self.lbl_cadence.configure(text=f"{last_r.get('cadence_rpm', '—')} rpm")
            self.lbl_torque.configure(text=f"{last_r.get('torque_nm', '—')} Nm")
            dur = float(last_r.get("elapsed_s") or 0)
            self.lbl_elapsed.configure(text=f"{int(dur)//60:02d}:{int(dur)%60:02d}")
            avg_p = p_sum / len(clean) if clean else 0
            self.lbl_avg.configure(text=f"{avg_p:.0f}")
            self.lbl_packets.configure(text=str(len(clean)))

        self._update_analysis(clean)
        self._session_saved = True
        self.notebook.select(self.tab_live)
        self._animate_chart_reveal(1100)
        if filename:
            self._set_status(f"Aperto {filename} ({len(clean)} righe deduplicate)")

    def play_smooth_demo(self, *, seconds: float = 24.0, hz: float = 1.5, speed: float = 1.15) -> None:
        """Demo live: pochi campioni reali, curva visualizzata ultra-smooth in tempo reale."""
        from .demo import generate_demo_rows

        self._cancel_chart_animation()
        self._clear_previous_test()
        self._tabata_intervals = None
        self._session_saved = True
        self.notebook.select(self.tab_live)
        self._set_status("Demo smooth in corso…")

        # Pochi punti (es. 1.5 Hz) ma interpolati densamente a video.
        rows = generate_demo_rows(seconds=seconds, hz=hz)
        self._demo_rows = rows
        self._demo_idx = 0
        self._demo_t0 = time.perf_counter()
        self._demo_speed = max(0.4, float(speed))
        self._power_hist.clear()
        self._cad_hist.clear()
        self._pkt_count = 0
        self._power_sum = 0.0
        self._chart_reveal = 1.0
        self._power_peak_markers.clear()
        self._cad_peak_markers.clear()

        def step() -> None:
            if not hasattr(self, "_demo_rows"):
                return
            wall = (time.perf_counter() - self._demo_t0) * self._demo_speed
            while self._demo_idx < len(self._demo_rows):
                row = self._demo_rows[self._demo_idx]
                if float(row.get("elapsed_s") or 0) > wall:
                    break
                self._demo_idx += 1
                self._on_live_row(row)
            # Ridisegno continuo ~60fps: la spline “scorre” anche tra un campione e l’altro
            self._chart_reveal = 1.0
            self._redraw_plots()
            if self._demo_idx >= len(self._demo_rows):
                self._last_rows = list(self._demo_rows)
                self._update_analysis(self._last_rows)
                self._animate_chart_reveal(750)
                self._set_status(
                    f"Demo completata — {len(self._demo_rows)} campioni grezzi @ {hz:.1f} Hz, curva interpolata"
                )
                return
            self.after(16, step)

        self.after(60, step)

    def _on_export_excel(self) -> None:
        if self._busy or self._recording:
            return
        if not self._last_rows:
            messagebox.showinfo("Esporta", "Nessuna sessione in memoria da salvare.")
            return
        self._prompt_save_session(self._last_rows)

    def _on_export_csv(self) -> None:
        if self._busy or self._recording:
            return
        if not self._last_rows:
            messagebox.showinfo("Esporta", "Nessuna sessione in memoria da salvare.")
            return
        path = filedialog.asksaveasfilename(
            title="Salva CSV",
            defaultextension=".csv",
            filetypes=[("CSV (*.csv)", "*.csv")],
        )
        if not path:
            return
        try:
            write_csv(Path(path), self._last_rows)
        except Exception as exc:
            messagebox.showerror("Errore salvataggio", str(exc))
            return
        self._session_saved = True
        messagebox.showinfo("Salvataggio", f"CSV salvato:\n{path}")

    def _on_about(self) -> None:
        messagebox.showinfo(
            "Informazioni",
            f"Wattbike ANT+ / BLE Analyzer & Logger\n"
            f"Versione: {__version__}\n\n"
            "Analisi sportiva di picco singolo (Time to Peak) e picco multiplo con decadenza.\n"
            "Supporto ANT+ e Bluetooth LE CPS con calcolo matematico della coppia.",
        )

    def _on_device_found(self, device_id: int, type_name: str) -> None:
        self.lbl_detected.configure(text=f"Rilevato: #{device_id} ({type_name})")
        self._set_status(f"Device: #{device_id} ({type_name})")

    def _apply_driver_status(self, st: Any, *, announce: bool = True) -> None:
        present = bool(getattr(st, "stick_present", False))
        accessible = bool(getattr(st, "stick_accessible", False) or st.accessible)
        self._stick_ready = present and accessible
        self._update_start_enabled()
        self._update_radio_status_label()

        if announce:
            if self._ble_ready and not self._stick_ready:
                self._set_status("Bluetooth Wattbike rilevato (CPS) — pronto.")
            elif self._ble_ready and self._stick_ready:
                self._set_status("ANT+ e Bluetooth pronti.")
            elif self._stick_ready:
                self._set_status("Chiavetta ANT+ pronta — premi Start.")
            elif present and not accessible:
                self._set_status(st.detail or "Driver ANT non configurati")
            else:
                self._set_status("In attesa chiavetta ANT+ o Bluetooth Wattbike…")

    def _bootstrap_drivers_async(self) -> None:
        def worker() -> None:
            from .drivers import open_zadig_fallback, prepare_plug_and_play

            self._status_queue.put("Preparazione driver ANT+…")
            try:
                st = prepare_plug_and_play(on_status=lambda s: self._status_queue.put(s))
            except Exception as exc:
                self._status_queue.put(f"Diagnostica ANT+: {exc}")
                self._ui_queue.put(self._finish_ant_probe)
            else:
                self._ui_queue.put(lambda: self._after_bootstrap(st, open_zadig_fallback))

        threading.Thread(target=worker, daemon=True, name="ant-boot").start()

    def _finish_ant_probe(self) -> None:
        self._ant_probing = False
        self._update_start_enabled()

    def _after_bootstrap(self, st: Any, open_zadig_fallback: Any) -> None:
        self._ant_probing = False
        self._last_stick_present = bool(st.stick_present)
        self._apply_driver_status(st, announce=True)
        if st.stick_present and not (st.ok or st.accessible) and st.can_auto_install:
            self._run_driver_repair(open_zadig_fallback, silent=True)

    def _on_repair_drivers(self) -> None:
        from .drivers import open_zadig_fallback

        self._run_driver_repair(open_zadig_fallback, silent=False)

    def _run_driver_repair(self, open_zadig_fallback: Any, *, silent: bool) -> None:
        if self._busy or self._recording or self._ant_probing:
            return
        self._show_driver_log(clear=True)
        self._driver_logging = True
        self._busy = True
        self._update_start_enabled()
        self._set_status_and_driver_log("Configurazione driver in corso…")

        def worker() -> None:
            from .drivers import ensure_drivers

            res = ensure_drivers(on_status=lambda s: self._status_queue.put(s))
            self._ui_queue.put(lambda: self._after_driver_install(res, open_zadig_fallback, silent=silent))

        threading.Thread(target=worker, daemon=True, name="driver-repair").start()

    def _poll_stick_presence(self) -> None:
        if not self._busy and not self._recording:
            if not self._ant_polling and not self._ant_probing:
                self._poll_ant_presence()

            self._poll_ble_presence()

        self.after(1000, self._poll_stick_presence)

    def _poll_ant_presence(self) -> None:
        self._ant_polling = True

        def worker() -> None:
            from .drivers import list_ant_sticks, windows_stick_present

            try:
                present = bool(list_ant_sticks())
                if not present and sys.platform == "win32":
                    present = windows_stick_present()[0]
            except Exception as exc:
                self._status_queue.put(f"Rilevamento ANT+: {exc}")
                self._ui_queue.put(lambda: setattr(self, "_ant_polling", False))
            else:
                self._ui_queue.put(lambda: self._after_ant_presence(present))

        threading.Thread(target=worker, daemon=True, name="ant-poll").start()

    def _after_ant_presence(self, present: bool) -> None:
        self._ant_polling = False
        if self._busy or self._recording or present == self._last_stick_present:
            return
        self._last_stick_present = present
        if not present:
            self._stick_ready = False
            self._update_start_enabled()
        else:
            self._ant_probing = True
            self._update_start_enabled()
            self._bootstrap_drivers_async()

    def _poll_ble_presence(self) -> None:
        self._ble_poll_tick += 1
        if not self.var_ble.get():
            if self._ble_ready:
                self._ble_ready = False
                self._update_start_enabled()
        elif self._ble_poll_tick % 6 == 1:
            def ble_worker() -> None:
                try:
                    from .ble_wattbike import bleak_available, discover_wattbikes_sync

                    if not bleak_available():
                        return
                    found = discover_wattbikes_sync(timeout_s=2.0)

                    def apply_ble() -> None:
                        if self._busy or self._recording or not self.var_ble.get():
                            return
                        self._ble_ready = bool(found)
                        self._update_start_enabled()
                        if found and not self.lbl_detected.cget("text"):
                            self.lbl_detected.configure(text=f"BLE: {found[0].name}")

                    self._ui_queue.put(apply_ble)
                except Exception:
                    pass

            threading.Thread(target=ble_worker, daemon=True, name="ble-poll").start()

    def _after_driver_install(self, result: Any, open_zadig_fallback: Any, *, silent: bool = False) -> None:
        self._busy = False
        self._apply_driver_status(result)
        self._append_driver_log(result.detail)
        if result.stick_present and (result.ok or result.accessible):
            self._set_status("Chiavetta ANT+ pronta.")
            self._hide_driver_log(delay_ms=3000)
            if not silent:
                messagebox.showinfo("Driver", "Setup completato.\n" + result.detail)
            return
        if result.backend_ready and not result.stick_present:
            self._set_status("Driver pronti. Collega la chiavetta USB ANT+.")
            self._hide_driver_log(delay_ms=5000)
            return
        self._set_status(result.detail)

    def _check_updates_async(self) -> None:
        def worker() -> None:
            info = check_latest_release()
            if info:
                self._ui_queue.put(lambda: self._prompt_update(info))

        threading.Thread(target=worker, daemon=True, name="update-check").start()

    def _prompt_update(self, info: Any) -> None:
        if self._busy or self._recording or (self._last_rows and not self._session_saved):
            return
        if frozen_executable() is None:
            return
        if not messagebox.askyesno(
            "Aggiornamento",
            f"È disponibile la versione {info.version} (ora hai {__version__}).\n\nScaricare e installare ora?",
            parent=self,
        ):
            return
        self._set_status("Download aggiornamento…")
        self._busy = True
        self._update_start_enabled()

        def worker() -> None:
            try:
                apply_update(info, on_status=lambda s: self._status_queue.put(s))
            except Exception as exc:
                def fail(err: str = str(exc)) -> None:
                    messagebox.showerror("Aggiornamento", f"Aggiornamento fallito:\n{err}")
                    self._busy = False
                    self._update_start_enabled()

                self._ui_queue.put(fail)

        threading.Thread(target=worker, daemon=True, name="update-apply").start()

    def _on_close(self) -> None:
        if self._busy:
            messagebox.showinfo("Esci", "Attendi la conclusione dell'operazione in corso.", parent=self)
            return
        if self._recording:
            if messagebox.askyesno("Esci", "Registrazione in corso. Fermare e salvare la sessione?", parent=self):
                self._close_after_stop = True
                self._on_stop()
            return
        if self._last_rows and not self._session_saved and not messagebox.askyesno(
            "Esci", "La sessione corrente non è salvata. Uscire comunque?", parent=self
        ):
            return
        self._stop_tabata_timer()
        self.destroy()


def run_gui() -> int:
    app = WattbikeApp()
    app.mainloop()
    return 0
