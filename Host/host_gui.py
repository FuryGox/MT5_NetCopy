"""
MT5 Copy Trade - Host Desktop GUI (Python Tkinter).

Runs the FastAPI + WebSocket server in a background thread so Slaves
connect over LAN/VPN via ws://<HOST_IP>:<PORT>/ws/slave, while providing
a native dark Tkinter interface to configure every Slave (Lot, SL/TP in points,
Delay fixed/random, Enable/Disable, Symbol suffix).

Usage:
    python host_gui.py
    python host_gui.py --simulate
    python host_gui.py --port 8000
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Any, Dict, List, Optional

import uvicorn

import host_server
from mt5_monitor import MT5HostMonitor

# Dark trading theme palette
BG = "#0b0f14"
PANEL = "#111822"
PANEL_ALT = "#161f2c"
INPUT_BG = "#0a1017"
BORDER = "#243244"
TEXT = "#e6edf6"
MUTED = "#8ea0b5"
ACCENT = "#38bdf8"
GREEN = "#22c55e"
RED = "#ef4444"
AMBER = "#f59e0b"


def format_delay(cfg: Dict[str, Any]) -> str:
    mode = str(cfg.get("delay_mode", "none")).lower()
    if mode == "fixed":
        return f"Cố định {cfg.get('delay_fixed_ms', 0)}ms"
    if mode == "random":
        return f"Ngẫu nhiên {cfg.get('delay_min_ms', 0)}-{cfg.get('delay_max_ms', 0)}ms"
    return "Không nghỉ"


def format_points(cfg: Dict[str, Any], kind: str) -> str:
    mode = str(cfg.get(f"{kind}_mode", "fixed")).lower()
    if mode == "random":
        lo = cfg.get(f"{kind}_min_points", 0)
        hi = cfg.get(f"{kind}_max_points", 0)
        st = cfg.get(f"{kind}_step", 1)
        return f"{lo}-{hi} (/{st})"
    return str(cfg.get(f"{kind}_points", 0))


class HostGUI:
    def __init__(self, root: tk.Tk, port: int, bind_host: str, simulate: bool) -> None:
        self.root = root
        self.port = port
        self.bind_host = bind_host
        self.simulate = simulate
        self.selected_slave_id: Optional[str] = None
        self.last_test_ticket: Optional[int] = None
        self._last_log_ids: List[str] = []
        self._server: Optional[uvicorn.Server] = None
        self._server_thread: Optional[threading.Thread] = None

        # Configure host_app instance
        self.app_state = host_server.host_app
        if simulate:
            self.app_state.monitor = MT5HostMonitor(simulate=True)
        self.app_state.port = port

        self.root.title("MT5 Copy Trade — Host GUI (BEQ)")
        self.root.geometry("1220x780")
        self.root.minsize(980, 650)
        self.root.configure(bg=BG)

        self._setup_styles()
        self._build_ui()
        self._start_server()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(400, self._refresh_loop)

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")

        style.configure(".", background=PANEL, foreground=TEXT, fieldbackground=INPUT_BG, font=("Segoe UI", 9))
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Alt.TFrame", background=PANEL_ALT)
        style.configure("TLabel", background=PANEL, foreground=TEXT)
        style.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Header.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 10, "bold"))
        style.configure("Title.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 13, "bold"))
        style.configure("KpiVal.TLabel", background=PANEL, foreground=ACCENT, font=("Consolas", 15, "bold"))
        style.configure("KpiLbl.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 8))

        style.configure(
            "TButton",
            background=PANEL_ALT,
            foreground=TEXT,
            borderwidth=1,
            bordercolor=BORDER,
            padding=(10, 5),
            font=("Segoe UI", 9, "bold"),
        )
        style.map("TButton", background=[("active", "#1e2c3e")])

        style.configure("Primary.TButton", background="#0284c7", foreground="#ffffff", bordercolor="#0ea5e9")
        style.map("Primary.TButton", background=[("active", "#0369a1")])

        style.configure("Green.TButton", background="#15803d", foreground="#ffffff", bordercolor=GREEN)
        style.map("Green.TButton", background=[("active", "#166534")])

        style.configure("Red.TButton", background="#b91c1c", foreground="#ffffff", bordercolor=RED)
        style.map("Red.TButton", background=[("active", "#991b1b")])

        style.configure(
            "Treeview",
            background=INPUT_BG,
            foreground=TEXT,
            fieldbackground=INPUT_BG,
            rowheight=26,
            bordercolor=BORDER,
            font=("Consolas", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=PANEL_ALT,
            foreground=MUTED,
            bordercolor=BORDER,
            font=("Segoe UI", 8, "bold"),
            padding=(6, 5),
        )
        style.map("Treeview", background=[("selected", "#1d3550")], foreground=[("selected", "#ffffff")])

        style.configure("TEntry", fieldbackground=INPUT_BG, foreground=TEXT, bordercolor=BORDER, padding=4)
        style.configure("TCombobox", fieldbackground=INPUT_BG, background=PANEL_ALT, foreground=TEXT, padding=3)
        style.map("TCombobox", fieldbackground=[("readonly", INPUT_BG)], foreground=[("readonly", TEXT)])
        style.configure("TCheckbutton", background=PANEL, foreground=TEXT)

    def _build_ui(self) -> None:
        container = tk.Frame(self.root, bg=BG)
        container.pack(fill="both", expand=True, padx=10, pady=10)

        # ---- Top Bar ----
        topbar = tk.Frame(container, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        topbar.pack(fill="x", pady=(0, 8))

        left = tk.Frame(topbar, bg=PANEL)
        left.pack(side="left", padx=12, pady=8)

        tk.Label(
            left, text="MT5 Copy Trade — HOST (BEQ)", bg=PANEL, fg=TEXT, font=("Segoe UI", 13, "bold")
        ).pack(anchor="w")
        self.lbl_account = tk.Label(
            left, text="Đang kết nối MT5...", bg=PANEL, fg=MUTED, font=("Consolas", 9)
        )
        self.lbl_account.pack(anchor="w")

        right = tk.Frame(topbar, bg=PANEL)
        right.pack(side="right", padx=12, pady=8)

        self.lbl_mode = tk.Label(
            right, text=" --- ", bg=PANEL_ALT, fg=AMBER, font=("Segoe UI", 9, "bold"), padx=10, pady=4
        )
        self.lbl_mode.pack(side="left", padx=(0, 8))

        primary_ip = self.app_state.lan_ips[0] if self.app_state.lan_ips else "127.0.0.1"
        self.host_ip_text = f"{primary_ip}:{self.port}"
        ip_frame = tk.Frame(right, bg=INPUT_BG, highlightbackground=BORDER, highlightthickness=1)
        ip_frame.pack(side="left")
        tk.Label(ip_frame, text="Host IP: ", bg=INPUT_BG, fg=MUTED, font=("Consolas", 9)).pack(side="left", padx=(8, 0))
        tk.Label(ip_frame, text=self.host_ip_text, bg=INPUT_BG, fg=ACCENT, font=("Consolas", 10, "bold")).pack(
            side="left", padx=(0, 6), pady=4
        )
        ttk.Button(ip_frame, text="Copy IP", command=self._copy_ip).pack(side="left", padx=4, pady=2)

        # ---- KPI Row ----
        kpi_row = tk.Frame(container, bg=BG)
        kpi_row.pack(fill="x", pady=(0, 8))
        for i in range(4):
            kpi_row.columnconfigure(i, weight=1)

        self.kpi_online = self._make_kpi(kpi_row, 0, "SLAVE ONLINE", "0 / 0")
        self.kpi_enabled = self._make_kpi(kpi_row, 1, "ĐANG BẬT COPY", "0")
        self.kpi_pos = self._make_kpi(kpi_row, 2, "VỊ THẾ HOST MỞ", "0")
        self.kpi_sig = self._make_kpi(kpi_row, 3, "TÍN HIỆU ĐÃ GỬI", "0")

        # ---- Slaves Panel ----
        slaves_panel = tk.Frame(container, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        slaves_panel.pack(fill="x", pady=(0, 8))

        sp_hdr = tk.Frame(slaves_panel, bg=PANEL_ALT, height=34)
        sp_hdr.pack(fill="x")
        tk.Label(
            sp_hdr,
            text="DANH SÁCH & CẤU HÌNH TỪNG SLAVE (bấm vào một dòng để chỉnh)",
            bg=PANEL_ALT,
            fg=TEXT,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=12, pady=6)

        # Inline Host settings
        hs_box = tk.Frame(sp_hdr, bg=PANEL_ALT)
        hs_box.pack(side="right", padx=10)
        settings = self.app_state.store.get_host_settings()

        tk.Label(hs_box, text="Gửi lệnh:", bg=PANEL_ALT, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        self.var_dispatch_mode = tk.StringVar(value=str(settings.get("dispatch_mode", "all")))
        self.var_dispatch_mode.trace_add("write", lambda *_a: self._update_dispatch_inputs())
        self.cmb_dispatch = ttk.Combobox(
            hs_box,
            textvariable=self.var_dispatch_mode,
            values=("all", "random_one", "random_n"),
            state="readonly",
            width=11,
        )
        self.cmb_dispatch.pack(side="left", padx=(3, 6))

        tk.Label(hs_box, text="N:", bg=PANEL_ALT, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        self.var_dispatch_n = tk.StringVar(value=str(settings.get("dispatch_random_count", 1)))
        self.ent_dispatch_n = ttk.Entry(hs_box, textvariable=self.var_dispatch_n, width=4)
        self.ent_dispatch_n.pack(side="left", padx=(2, 8))
        self._update_dispatch_inputs()

        tk.Label(hs_box, text="Poll(ms):", bg=PANEL_ALT, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        self.var_poll = tk.StringVar(value=str(settings.get("poll_interval_ms", 150)))
        ttk.Entry(hs_box, textvariable=self.var_poll, width=5).pack(side="left", padx=(3, 8))
        tk.Label(hs_box, text="Token:", bg=PANEL_ALT, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        self.var_token = tk.StringVar(value=str(settings.get("auth_token", "")))
        ttk.Entry(hs_box, textvariable=self.var_token, width=8, show="*").pack(side="left", padx=(3, 6))
        ttk.Button(hs_box, text="Lưu Host", command=self._save_host_settings).pack(side="left")

        # Treeview of Slaves
        tree_frame = tk.Frame(slaves_panel, bg=PANEL)
        tree_frame.pack(fill="x", padx=10, pady=(8, 4))

        cols = ("status", "id", "name", "ip", "account", "ping", "enabled", "lot", "sl", "tp", "delay", "suffix")
        self.tree_slaves = ttk.Treeview(tree_frame, columns=cols, show="headings", height=6)
        headings = [
            ("status", "TT", 70),
            ("id", "Slave ID", 120),
            ("name", "Tên", 110),
            ("ip", "IP", 105),
            ("account", "Account / Bal", 130),
            ("ping", "Ping", 60),
            ("enabled", "Copy", 55),
            ("lot", "Lot", 55),
            ("sl", "SL (pt)", 110),
            ("tp", "TP (pt)", 110),
            ("delay", "Delay", 150),
            ("suffix", "Suffix", 60),
        ]
        for key, label, width in headings:
            self.tree_slaves.heading(key, text=label)
            self.tree_slaves.column(key, width=width, anchor="center" if key not in ("id", "name", "delay") else "w")

        vsb_s = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree_slaves.yview)
        self.tree_slaves.configure(yscrollcommand=vsb_s.set)
        self.tree_slaves.pack(side="left", fill="x", expand=True)
        vsb_s.pack(side="right", fill="y")
        self.tree_slaves.bind("<<TreeviewSelect>>", self._on_select_slave)

        # ---- Per-Slave Config Editor ----
        editor = tk.Frame(slaves_panel, bg=PANEL, padx=12, pady=10)
        editor.pack(fill="x")

        self.lbl_edit_target = tk.Label(
            editor,
            text="Đang chọn: (chưa chọn Slave)",
            bg=PANEL,
            fg=ACCENT,
            font=("Segoe UI", 9, "bold"),
        )
        self.lbl_edit_target.grid(row=0, column=0, columnspan=8, sticky="w", pady=(0, 6))

        self.var_name = tk.StringVar()
        self.var_enabled = tk.BooleanVar(value=True)
        self.var_lot = tk.StringVar(value="0.01")
        self.var_sl_mode = tk.StringVar(value="fixed")
        self.var_sl_mode.trace_add("write", lambda *_a: self._update_sl_tp_inputs())
        self.var_sl = tk.StringVar(value="0")
        self.var_sl_min = tk.StringVar(value="100")
        self.var_sl_max = tk.StringVar(value="300")
        self.var_sl_step = tk.StringVar(value="10")
        self.var_tp_mode = tk.StringVar(value="fixed")
        self.var_tp_mode.trace_add("write", lambda *_a: self._update_sl_tp_inputs())
        self.var_tp = tk.StringVar(value="0")
        self.var_tp_min = tk.StringVar(value="100")
        self.var_tp_max = tk.StringVar(value="500")
        self.var_tp_step = tk.StringVar(value="10")
        self.var_delay_mode = tk.StringVar(value="none")
        self.var_delay_mode.trace_add("write", lambda *_a: self._update_delay_inputs())
        self.var_delay_fixed = tk.StringVar(value="200")
        self.var_delay_min = tk.StringVar(value="100")
        self.var_delay_max = tk.StringVar(value="800")
        self.var_suffix = tk.StringVar(value="")

        # Row 1: basic trading config
        tk.Label(editor, text="Tên:", bg=PANEL, fg=MUTED).grid(row=1, column=0, sticky="w")
        ttk.Entry(editor, textvariable=self.var_name, width=16).grid(row=1, column=1, padx=(4, 12), sticky="w")

        ttk.Checkbutton(editor, text="Bật Copy", variable=self.var_enabled).grid(row=1, column=2, padx=(0, 12), sticky="w")

        tk.Label(editor, text="Lot:", bg=PANEL, fg=MUTED).grid(row=1, column=3, sticky="w")
        ttk.Entry(editor, textvariable=self.var_lot, width=9).grid(row=1, column=4, padx=(4, 12), sticky="w")

        tk.Label(editor, text="Suffix:", bg=PANEL, fg=MUTED).grid(row=1, column=5, sticky="w")
        ttk.Entry(editor, textvariable=self.var_suffix, width=8).grid(row=1, column=6, padx=(4, 0), sticky="w")

        # Row 2: SL config (fixed / random + rounding step)
        tk.Label(editor, text="SL (pt):", bg=PANEL, fg=MUTED).grid(row=2, column=0, sticky="w", pady=(8, 0))
        cmb_sl = ttk.Combobox(
            editor, textvariable=self.var_sl_mode, values=("fixed", "random"), state="readonly", width=10
        )
        cmb_sl.grid(row=2, column=1, padx=(4, 12), pady=(8, 0), sticky="w")
        cmb_sl.bind("<<ComboboxSelected>>", lambda _e: self._update_sl_tp_inputs())

        tk.Label(editor, text="Fixed:", bg=PANEL, fg=MUTED).grid(row=2, column=2, sticky="e", pady=(8, 0))
        self.ent_sl_fixed = ttk.Entry(editor, textvariable=self.var_sl, width=8)
        self.ent_sl_fixed.grid(row=2, column=3, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Min:", bg=PANEL, fg=MUTED).grid(row=2, column=4, sticky="e", pady=(8, 0))
        self.ent_sl_min = ttk.Entry(editor, textvariable=self.var_sl_min, width=8)
        self.ent_sl_min.grid(row=2, column=5, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Max:", bg=PANEL, fg=MUTED).grid(row=2, column=6, sticky="e", pady=(8, 0))
        self.ent_sl_max = ttk.Entry(editor, textvariable=self.var_sl_max, width=8)
        self.ent_sl_max.grid(row=2, column=7, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Làm tròn:", bg=PANEL, fg=MUTED).grid(row=2, column=8, sticky="e", pady=(8, 0))
        self.ent_sl_step = ttk.Entry(editor, textvariable=self.var_sl_step, width=8)
        self.ent_sl_step.grid(row=2, column=9, padx=(4, 0), pady=(8, 0), sticky="w")

        # Row 3: TP config (fixed / random + rounding step)
        tk.Label(editor, text="TP (pt):", bg=PANEL, fg=MUTED).grid(row=3, column=0, sticky="w", pady=(8, 0))
        cmb_tp = ttk.Combobox(
            editor, textvariable=self.var_tp_mode, values=("fixed", "random"), state="readonly", width=10
        )
        cmb_tp.grid(row=3, column=1, padx=(4, 12), pady=(8, 0), sticky="w")
        cmb_tp.bind("<<ComboboxSelected>>", lambda _e: self._update_sl_tp_inputs())

        tk.Label(editor, text="Fixed:", bg=PANEL, fg=MUTED).grid(row=3, column=2, sticky="e", pady=(8, 0))
        self.ent_tp_fixed = ttk.Entry(editor, textvariable=self.var_tp, width=8)
        self.ent_tp_fixed.grid(row=3, column=3, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Min:", bg=PANEL, fg=MUTED).grid(row=3, column=4, sticky="e", pady=(8, 0))
        self.ent_tp_min = ttk.Entry(editor, textvariable=self.var_tp_min, width=8)
        self.ent_tp_min.grid(row=3, column=5, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Max:", bg=PANEL, fg=MUTED).grid(row=3, column=6, sticky="e", pady=(8, 0))
        self.ent_tp_max = ttk.Entry(editor, textvariable=self.var_tp_max, width=8)
        self.ent_tp_max.grid(row=3, column=7, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Làm tròn:", bg=PANEL, fg=MUTED).grid(row=3, column=8, sticky="e", pady=(8, 0))
        self.ent_tp_step = ttk.Entry(editor, textvariable=self.var_tp_step, width=8)
        self.ent_tp_step.grid(row=3, column=9, padx=(4, 0), pady=(8, 0), sticky="w")

        # Row 4: Delay config + Buttons
        tk.Label(editor, text="Delay:", bg=PANEL, fg=MUTED).grid(row=4, column=0, sticky="w", pady=(8, 0))
        cmb_delay = ttk.Combobox(
            editor,
            textvariable=self.var_delay_mode,
            values=("none", "fixed", "random"),
            state="readonly",
            width=10,
        )
        cmb_delay.grid(row=4, column=1, padx=(4, 12), pady=(8, 0), sticky="w")
        cmb_delay.bind("<<ComboboxSelected>>", lambda _e: self._update_delay_inputs())

        tk.Label(editor, text="Fixed (ms):", bg=PANEL, fg=MUTED).grid(row=4, column=2, sticky="e", pady=(8, 0))
        self.ent_delay_fixed = ttk.Entry(editor, textvariable=self.var_delay_fixed, width=8)
        self.ent_delay_fixed.grid(row=4, column=3, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Min (ms):", bg=PANEL, fg=MUTED).grid(row=4, column=4, sticky="e", pady=(8, 0))
        self.ent_delay_min = ttk.Entry(editor, textvariable=self.var_delay_min, width=8)
        self.ent_delay_min.grid(row=4, column=5, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(editor, text="Max (ms):", bg=PANEL, fg=MUTED).grid(row=4, column=6, sticky="e", pady=(8, 0))
        self.ent_delay_max = ttk.Entry(editor, textvariable=self.var_delay_max, width=8)
        self.ent_delay_max.grid(row=4, column=7, padx=(4, 12), pady=(8, 0), sticky="w")

        btn_box = tk.Frame(editor, bg=PANEL)
        btn_box.grid(row=4, column=8, columnspan=3, sticky="e", pady=(8, 0))
        ttk.Button(btn_box, text="Lưu & Đồng bộ Slave", style="Primary.TButton", command=self._save_selected_slave).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(btn_box, text="Xóa (offline)", command=self._delete_selected_slave).pack(side="left")
        self._update_sl_tp_inputs()
        self._update_delay_inputs()

        # ---- Bottom Split: Positions/Test (left) + Live Log (right) ----
        bottom = tk.Frame(container, bg=BG)
        bottom.pack(fill="both", expand=True)
        bottom.columnconfigure(0, weight=1)
        bottom.columnconfigure(1, weight=1)
        bottom.rowconfigure(0, weight=1)

        # Left: Test Signal + Positions
        left_panel = tk.Frame(bottom, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        left_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        lp_hdr = tk.Frame(left_panel, bg=PANEL_ALT)
        lp_hdr.pack(fill="x")
        tk.Label(
            lp_hdr, text="TEST TÍN HIỆU & VỊ THẾ HOST MỞ", bg=PANEL_ALT, fg=TEXT, font=("Segoe UI", 9, "bold")
        ).pack(side="left", padx=10, pady=6)

        test_bar = tk.Frame(left_panel, bg=PANEL)
        test_bar.pack(fill="x", padx=10, pady=8)

        self.var_test_sym = tk.StringVar(value="EURUSD")
        self.var_test_side = tk.StringVar(value="BUY")
        ttk.Entry(test_bar, textvariable=self.var_test_sym, width=10).pack(side="left", padx=(0, 5))
        ttk.Combobox(test_bar, textvariable=self.var_test_side, values=("BUY", "SELL"), state="readonly", width=6).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(test_bar, text="Test Mở", style="Green.TButton", command=self._send_test_open).pack(side="left", padx=(0, 5))
        ttk.Button(test_bar, text="Test Đóng", style="Red.TButton", command=self._send_test_close).pack(side="left", padx=(0, 8))
        self.btn_sim_open = ttk.Button(test_bar, text="+ SIM Lệnh", style="Primary.TButton", command=self._sim_open)
        self.btn_sim_open.pack(side="left")

        pos_frame = tk.Frame(left_panel, bg=PANEL)
        pos_frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        p_cols = ("ticket", "symbol", "side", "lot", "open", "profit")
        self.tree_pos = ttk.Treeview(pos_frame, columns=p_cols, show="headings", height=8)
        for key, label, w in [
            ("ticket", "Ticket", 90),
            ("symbol", "Symbol", 95),
            ("side", "Side", 60),
            ("lot", "Lot", 65),
            ("open", "Open", 90),
            ("profit", "Profit", 85),
        ]:
            self.tree_pos.heading(key, text=label)
            self.tree_pos.column(key, width=w, anchor="center")
        vsb_p = ttk.Scrollbar(pos_frame, orient="vertical", command=self.tree_pos.yview)
        self.tree_pos.configure(yscrollcommand=vsb_p.set)
        self.tree_pos.pack(side="left", fill="both", expand=True)
        vsb_p.pack(side="right", fill="y")

        # Right: Live Log
        right_panel = tk.Frame(bottom, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        right_panel.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        rp_hdr = tk.Frame(right_panel, bg=PANEL_ALT)
        rp_hdr.pack(fill="x")
        tk.Label(rp_hdr, text="NHẬT KÝ HỆ THỐNG (LIVE LOG)", bg=PANEL_ALT, fg=TEXT, font=("Segoe UI", 9, "bold")).pack(
            side="left", padx=10, pady=6
        )
        ttk.Button(rp_hdr, text="Xóa hiển thị", command=self._clear_logs).pack(side="right", padx=8, pady=3)

        self.txt_log = scrolledtext.ScrolledText(
            right_panel,
            bg=INPUT_BG,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=("Consolas", 9),
            wrap="word",
            state="disabled",
        )
        self.txt_log.pack(fill="both", expand=True, padx=8, pady=8)
        self.txt_log.tag_configure("success", foreground=GREEN)
        self.txt_log.tag_configure("error", foreground=RED)
        self.txt_log.tag_configure("warn", foreground=AMBER)
        self.txt_log.tag_configure("signal", foreground=ACCENT)
        self.txt_log.tag_configure("info", foreground=TEXT)

    def _make_kpi(self, parent: tk.Frame, col: int, title: str, value: str) -> tk.Label:
        card = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        card.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 6, 0))
        tk.Label(card, text=title, bg=PANEL, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        lbl = tk.Label(card, text=value, bg=PANEL, fg=TEXT, font=("Consolas", 15, "bold"))
        lbl.pack(anchor="w", pady=(2, 0))
        return lbl

    def _update_sl_tp_inputs(self) -> None:
        if not hasattr(self, "ent_sl_fixed"):
            return
        sl_m = self.var_sl_mode.get()
        self.ent_sl_fixed.configure(state="normal" if sl_m == "fixed" else "disabled")
        for w in (self.ent_sl_min, self.ent_sl_max, self.ent_sl_step):
            w.configure(state="normal" if sl_m == "random" else "disabled")

        tp_m = self.var_tp_mode.get()
        self.ent_tp_fixed.configure(state="normal" if tp_m == "fixed" else "disabled")
        for w in (self.ent_tp_min, self.ent_tp_max, self.ent_tp_step):
            w.configure(state="normal" if tp_m == "random" else "disabled")

    def _update_delay_inputs(self) -> None:
        if not hasattr(self, "ent_delay_fixed"):
            return
        mode = self.var_delay_mode.get()
        self.ent_delay_fixed.configure(state="normal" if mode == "fixed" else "disabled")
        self.ent_delay_min.configure(state="normal" if mode == "random" else "disabled")
        self.ent_delay_max.configure(state="normal" if mode == "random" else "disabled")

    def _start_server(self) -> None:
        uvicorn_kwargs: Dict[str, Any] = {
            "host": self.bind_host,
            "port": self.port,
            "log_level": "warning",
            "access_log": False,
        }
        # In PyInstaller --windowed mode, sys.stdout/sys.stderr are None,
        # which breaks uvicorn's default log formatter (isatty check).
        if sys.stdout is None or sys.stderr is None:
            uvicorn_kwargs["log_config"] = None
        config = uvicorn.Config(host_server.app, **uvicorn_kwargs)
        self._server = uvicorn.Server(config)

        def _run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._server.serve())

        self._server_thread = threading.Thread(target=_run, daemon=True)
        self._server_thread.start()

    def _schedule(self, coro: Any) -> None:
        loop = self.app_state._loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, loop)

    def _copy_ip(self) -> None:
        primary_ip = self.app_state.lan_ips[0] if self.app_state.lan_ips else "127.0.0.1"
        self.root.clipboard_clear()
        self.root.clipboard_append(primary_ip)
        self.app_state.add_log("info", f"Đã copy Host IP: {primary_ip}")

    def _update_dispatch_inputs(self) -> None:
        if not hasattr(self, "ent_dispatch_n"):
            return
        mode = self.var_dispatch_mode.get()
        self.ent_dispatch_n.configure(state="normal" if mode == "random_n" else "disabled")

    def _save_host_settings(self) -> None:
        try:
            poll = int(self.var_poll.get().strip() or 150)
            rcnt = max(1, int(float(self.var_dispatch_n.get().strip() or 1)))
        except ValueError:
            messagebox.showwarning("Lỗi", "Poll (ms) và N phải là số nguyên.")
            return
        mode = self.var_dispatch_mode.get().strip() or "all"
        saved = self.app_state.store.update_host_settings({
            "poll_interval_ms": poll,
            "auth_token": self.var_token.get().strip(),
            "dispatch_mode": mode,
            "dispatch_random_count": rcnt,
        })
        self.var_dispatch_n.set(str(saved["dispatch_random_count"]))
        mode_txt = (
            "Tất cả Slave"
            if mode == "all"
            else "Random 1 Slave"
            if mode == "random_one"
            else f"Random {saved['dispatch_random_count']} Slave"
        )
        self._schedule(
            self.app_state.emit_log("info", f"Đã lưu cài đặt Host (phân phối={mode_txt}, poll={saved['poll_interval_ms']}ms).")
        )

    def _on_select_slave(self, _event: Any) -> None:
        sel = self.tree_slaves.selection()
        if not sel:
            return
        sid = sel[0]
        if sid == self.selected_slave_id:
            return
        self.selected_slave_id = sid
        self._load_slave_into_form(sid)

    def _load_slave_into_form(self, sid: str) -> None:
        cfg = self.app_state.store.get_slave_config(sid)
        self.lbl_edit_target.configure(text=f"Đang chỉnh Slave: {cfg.get('name') or sid} ({sid})")
        self.var_name.set(cfg.get("name", sid))
        self.var_enabled.set(bool(cfg.get("enabled", True)))
        self.var_lot.set(str(cfg.get("lot", 0.01)))
        self.var_sl_mode.set(cfg.get("sl_mode", "fixed"))
        self.var_sl.set(str(cfg.get("sl_points", 0)))
        self.var_sl_min.set(str(cfg.get("sl_min_points", 100)))
        self.var_sl_max.set(str(cfg.get("sl_max_points", 300)))
        self.var_sl_step.set(str(cfg.get("sl_step", 10)))
        self.var_tp_mode.set(cfg.get("tp_mode", "fixed"))
        self.var_tp.set(str(cfg.get("tp_points", 0)))
        self.var_tp_min.set(str(cfg.get("tp_min_points", 100)))
        self.var_tp_max.set(str(cfg.get("tp_max_points", 500)))
        self.var_tp_step.set(str(cfg.get("tp_step", 10)))
        self.var_delay_mode.set(cfg.get("delay_mode", "none"))
        self.var_delay_fixed.set(str(cfg.get("delay_fixed_ms", 200)))
        self.var_delay_min.set(str(cfg.get("delay_min_ms", 100)))
        self.var_delay_max.set(str(cfg.get("delay_max_ms", 800)))
        self.var_suffix.set(cfg.get("symbol_suffix", ""))
        self._update_sl_tp_inputs()
        self._update_delay_inputs()

    def _save_selected_slave(self) -> None:
        sid = self.selected_slave_id
        if not sid:
            messagebox.showinfo("Thông báo", "Hãy chọn một Slave trong bảng trước.")
            return
        try:
            updates = {
                "name": self.var_name.get().strip() or sid,
                "enabled": bool(self.var_enabled.get()),
                "lot": float(self.var_lot.get().strip() or 0.01),
                "sl_mode": self.var_sl_mode.get().strip() or "fixed",
                "sl_points": int(float(self.var_sl.get().strip() or 0)),
                "sl_min_points": int(float(self.var_sl_min.get().strip() or 0)),
                "sl_max_points": int(float(self.var_sl_max.get().strip() or 0)),
                "sl_step": max(1, int(float(self.var_sl_step.get().strip() or 1))),
                "tp_mode": self.var_tp_mode.get().strip() or "fixed",
                "tp_points": int(float(self.var_tp.get().strip() or 0)),
                "tp_min_points": int(float(self.var_tp_min.get().strip() or 0)),
                "tp_max_points": int(float(self.var_tp_max.get().strip() or 0)),
                "tp_step": max(1, int(float(self.var_tp_step.get().strip() or 1))),
                "delay_mode": self.var_delay_mode.get().strip() or "none",
                "delay_fixed_ms": int(float(self.var_delay_fixed.get().strip() or 0)),
                "delay_min_ms": int(float(self.var_delay_min.get().strip() or 0)),
                "delay_max_ms": int(float(self.var_delay_max.get().strip() or 0)),
                "symbol_suffix": self.var_suffix.get().strip(),
            }
        except ValueError:
            messagebox.showwarning("Lỗi nhập liệu", "Lot, SL, TP, Delay phải là số hợp lệ.")
            return

        cfg = self.app_state.store.update_slave_config(sid, updates)
        # Keep editor normalized values in sync (e.g. if max < min)
        self.var_sl.set(str(cfg["sl_points"]))
        self.var_sl_min.set(str(cfg["sl_min_points"]))
        self.var_sl_max.set(str(cfg["sl_max_points"]))
        self.var_sl_step.set(str(cfg["sl_step"]))
        self.var_tp.set(str(cfg["tp_points"]))
        self.var_tp_min.set(str(cfg["tp_min_points"]))
        self.var_tp_max.set(str(cfg["tp_max_points"]))
        self.var_tp_step.set(str(cfg["tp_step"]))
        self.var_delay_fixed.set(str(cfg["delay_fixed_ms"]))
        self.var_delay_min.set(str(cfg["delay_min_ms"]))
        self.var_delay_max.set(str(cfg["delay_max_ms"]))

        async def _push_and_log() -> None:
            pushed = await self.app_state.push_config_to_slave(sid)
            note = "đã đồng bộ xuống Slave" if pushed else "đã lưu (Slave offline)"
            await self.app_state.emit_log(
                "success",
                f"Cấu hình [{cfg['name']}]: Lot={cfg['lot']}, SL={format_points(cfg, 'sl')}pt, TP={format_points(cfg, 'tp')}pt, Delay={format_delay(cfg)} ({note}).",
            )

        self._schedule(_push_and_log())

    def _delete_selected_slave(self) -> None:
        sid = self.selected_slave_id
        if not sid:
            return
        if sid in self.app_state.slaves:
            messagebox.showwarning("Không thể xóa", "Không thể xóa Slave đang online.")
            return
        if self.app_state.store.delete_slave_config(sid):
            self.selected_slave_id = None
            self.lbl_edit_target.configure(text="Đang chọn: (chưa chọn Slave)")
            self._schedule(self.app_state.emit_log("info", f"Đã xóa cấu hình Slave [{sid}]."))

    def _send_test_open(self) -> None:
        sym = self.var_test_sym.get().strip().upper() or "EURUSD"
        side = self.var_test_side.get().upper()
        ticket = int(time.time()) % 1000000
        self.last_test_ticket = ticket
        event = {
            "action": "OPEN",
            "host_ticket": ticket,
            "symbol": sym,
            "side": side,
            "host_volume": 0.01,
            "host_price": 0.0,
            "is_test": True,
        }
        self._schedule(self.app_state.broadcast_signal(event))

    def _send_test_close(self) -> None:
        if not self.last_test_ticket:
            messagebox.showinfo("Thông báo", "Hãy bấm 'Test Mở' trước!")
            return
        sym = self.var_test_sym.get().strip().upper() or "EURUSD"
        side = self.var_test_side.get().upper()
        event = {
            "action": "CLOSE",
            "host_ticket": self.last_test_ticket,
            "symbol": sym,
            "side": side,
            "host_volume": 0.01,
            "host_price": 0.0,
            "is_test": True,
        }
        self._schedule(self.app_state.broadcast_signal(event))

    def _sim_open(self) -> None:
        if not self.app_state.monitor.simulate:
            messagebox.showinfo("Thông báo", "Chỉ dùng được ở chế độ Simulation (--simulate).")
            return
        sym = self.var_test_sym.get().strip().upper() or "EURUSD"
        side = self.var_test_side.get().upper()
        self.app_state.monitor.sim_open_position(symbol=sym, side=side, volume=0.01)

    def _clear_logs(self) -> None:
        self.app_state.logs.clear()
        self._last_log_ids = []
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    def _refresh_loop(self) -> None:
        try:
            acc = self.app_state.monitor.get_account_info()
            is_sim = acc.get("mode") == "SIMULATION"
            if acc.get("connected"):
                self.lbl_mode.configure(
                    text=f" {'SIMULATION' if is_sim else 'MT5 LIVE'} ",
                    fg=AMBER if is_sim else GREEN,
                )
                self.lbl_account.configure(
                    text=f"Account: {acc.get('login')} ({acc.get('server')}) | Balance: {acc.get('balance', 0):.2f} {acc.get('currency', 'USD')}"
                )
            else:
                self.lbl_mode.configure(text=" MT5 OFFLINE ", fg=RED)
                self.lbl_account.configure(text=f"Chưa kết nối MT5: {acc.get('error', '')}")

            if is_sim:
                self.btn_sim_open.configure(state="normal")
            else:
                self.btn_sim_open.configure(state="disabled")

            slaves = self.app_state.build_slaves_snapshot()
            online_cnt = sum(1 for s in slaves if s["online"])
            enabled_cnt = sum(1 for s in slaves if s["config"].get("enabled", True))
            self.kpi_online.configure(text=f"{online_cnt} / {len(slaves)}")
            self.kpi_enabled.configure(text=str(enabled_cnt))
            self.kpi_pos.configure(text=str(len(self.app_state.positions)))
            self.kpi_sig.configure(text=str(self.app_state.signals_sent))

            # Update Slaves treeview without re-triggering <<TreeviewSelect>>
            existing_ids = set(self.tree_slaves.get_children())
            new_ids = set()
            for s in slaves:
                sid = s["slave_id"]
                new_ids.add(sid)
                cfg = s["config"]
                acc_s = s.get("account") or {}
                acc_txt = f"#{acc_s['login']} ${acc_s.get('balance', 0):.0f}" if (s["online"] and acc_s.get("login")) else "-"
                vals = (
                    "ONLINE" if s["online"] else "offline",
                    sid,
                    cfg.get("name") or sid,
                    s.get("ip") or "-",
                    acc_txt,
                    f"{s['ping_ms']}ms" if s.get("ping_ms") is not None else "-",
                    "BẬT" if cfg.get("enabled", True) else "TẮT",
                    cfg.get("lot", 0.01),
                    format_points(cfg, "sl"),
                    format_points(cfg, "tp"),
                    format_delay(cfg),
                    cfg.get("symbol_suffix", ""),
                )
                if sid in existing_ids:
                    self.tree_slaves.item(sid, values=vals)
                else:
                    self.tree_slaves.insert("", "end", iid=sid, values=vals)
            for old_id in existing_ids - new_ids:
                self.tree_slaves.delete(old_id)

            # Update Positions treeview
            for item in self.tree_pos.get_children():
                self.tree_pos.delete(item)
            for p in self.app_state.positions:
                self.tree_pos.insert(
                    "",
                    "end",
                    values=(p["ticket"], p["symbol"], p["side"], p["volume"], p["price_open"], f"{p['profit']:.2f}"),
                )

            # Update Logs if changed
            logs = list(self.app_state.logs)
            log_ids = [l["id"] for l in logs]
            if log_ids != self._last_log_ids:
                self._last_log_ids = log_ids
                self.txt_log.configure(state="normal")
                self.txt_log.delete("1.0", "end")
                for entry in reversed(logs[:120]):
                    lvl = entry.get("level", "info")
                    self.txt_log.insert("end", f"[{entry['time']}] {entry['message']}\n", lvl)
                self.txt_log.see("end")
                self.txt_log.configure(state="disabled")
        except Exception:
            pass
        finally:
            self.root.after(450, self._refresh_loop)

    def _on_close(self) -> None:
        if self._server:
            self._server.should_exit = True
        self.root.destroy()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MT5 Copy Trade - Host Tkinter GUI")
    parser.add_argument("--host", default=None, help="Bind IP (mặc định 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="Port server (mặc định 8000)")
    parser.add_argument("--simulate", action="store_true", help="Chạy chế độ mô phỏng (không cần MT5)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    settings = host_server.host_app.store.get_host_settings()
    bind_host = args.host or settings["host"]
    bind_port = args.port or settings["port"]

    root = tk.Tk()
    HostGUI(root=root, port=bind_port, bind_host=bind_host, simulate=args.simulate)
    root.mainloop()
