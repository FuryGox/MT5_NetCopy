"""
MT5 Copy Trade - Slave Desktop GUI (Python Tkinter).

Allows entering the Host IP, Port, Slave Name, Slave ID, and optional Token,
displays live config pushed from Host (Lot, SL/TP in points, Delay, Suffix),
and streams colored execution logs in real time.

Usage:
    python slave_gui.py
    python slave_gui.py --simulate
"""

from __future__ import annotations

import argparse
import asyncio
import json
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk
from typing import Any, Dict, Optional

import websockets

from mt5_executor import MT5SlaveExecutor
from slave_client import compute_delay_ms, compute_sl_tp_points, format_points_desc, load_saved_config, save_config

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)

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


class SlaveGUI:
    def __init__(self, root: tk.Tk, simulate: bool = False) -> None:
        self.root = root
        self.simulate = simulate
        self.saved = load_saved_config()
        self.ui_queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._connected_flag = False

        self.root.title("MT5 Copy Trade — Slave Client (BEQ)")
        self.root.geometry("760x580")
        self.root.minsize(640, 480)
        self.root.configure(bg=BG)

        self._setup_styles()
        self._build_ui()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._drain_queue)

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=PANEL, foreground=TEXT, fieldbackground=INPUT_BG, font=("Segoe UI", 9))
        style.configure("TLabel", background=PANEL, foreground=TEXT)
        style.configure("TEntry", fieldbackground=INPUT_BG, foreground=TEXT, bordercolor=BORDER, padding=4)
        style.configure(
            "TButton",
            background=PANEL_ALT,
            foreground=TEXT,
            borderwidth=1,
            bordercolor=BORDER,
            padding=(12, 5),
            font=("Segoe UI", 9, "bold"),
        )
        style.map("TButton", background=[("active", "#1e2c3e")])
        style.configure("Green.TButton", background="#15803d", foreground="#ffffff", bordercolor=GREEN)
        style.map("Green.TButton", background=[("active", "#166534")])
        style.configure("Red.TButton", background="#b91c1c", foreground="#ffffff", bordercolor=RED)
        style.map("Red.TButton", background=[("active", "#991b1b")])
        style.configure("TCheckbutton", background=PANEL, foreground=TEXT)

    def _build_ui(self) -> None:
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)

        # ---- Header ----
        hdr = tk.Frame(wrap, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        hdr.pack(fill="x", pady=(0, 8))

        left = tk.Frame(hdr, bg=PANEL)
        left.pack(side="left", padx=12, pady=8)
        tk.Label(left, text="MT5 Copy Trade — SLAVE HUB (BEQ)", bg=PANEL, fg=TEXT, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        self.lbl_acc = tk.Label(left, text="Chưa kết nối", bg=PANEL, fg=MUTED, font=("Consolas", 9))
        self.lbl_acc.pack(anchor="w")

        self.lbl_status = tk.Label(
            hdr, text=" OFFLINE ", bg=PANEL_ALT, fg=RED, font=("Segoe UI", 9, "bold"), padx=10, pady=4
        )
        self.lbl_status.pack(side="right", padx=12, pady=8)

        # ---- Connection Form ----
        conn_panel = tk.Frame(wrap, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        conn_panel.pack(fill="x", pady=(0, 8))

        self.var_ip = tk.StringVar(value=str(self.saved.get("host_ip", "127.0.0.1")))
        self.var_port = tk.StringVar(value=str(self.saved.get("port", 8000)))
        self.var_name = tk.StringVar(value=str(self.saved.get("name", "Slave-01")))
        self.var_id = tk.StringVar(value=str(self.saved.get("slave_id", "slave-01")))
        self.var_token = tk.StringVar(value=str(self.saved.get("token", "")))
        self.var_sim = tk.BooleanVar(value=self.simulate)

        tk.Label(conn_panel, text="Host IP:", bg=PANEL, fg=MUTED).grid(row=0, column=0, sticky="w")
        self.ent_ip = ttk.Entry(conn_panel, textvariable=self.var_ip, width=18)
        self.ent_ip.grid(row=0, column=1, padx=(4, 12), sticky="w")

        tk.Label(conn_panel, text="Port:", bg=PANEL, fg=MUTED).grid(row=0, column=2, sticky="w")
        self.ent_port = ttk.Entry(conn_panel, textvariable=self.var_port, width=7)
        self.ent_port.grid(row=0, column=3, padx=(4, 12), sticky="w")

        tk.Label(conn_panel, text="Token:", bg=PANEL, fg=MUTED).grid(row=0, column=4, sticky="w")
        self.ent_token = ttk.Entry(conn_panel, textvariable=self.var_token, width=12, show="*")
        self.ent_token.grid(row=0, column=5, padx=(4, 0), sticky="w")

        tk.Label(conn_panel, text="Tên Slave:", bg=PANEL, fg=MUTED).grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.ent_name = ttk.Entry(conn_panel, textvariable=self.var_name, width=18)
        self.ent_name.grid(row=1, column=1, padx=(4, 12), pady=(8, 0), sticky="w")

        tk.Label(conn_panel, text="Slave ID:", bg=PANEL, fg=MUTED).grid(row=1, column=2, sticky="w", pady=(8, 0))
        self.ent_id = ttk.Entry(conn_panel, textvariable=self.var_id, width=16)
        self.ent_id.grid(row=1, column=3, columnspan=2, padx=(4, 12), pady=(8, 0), sticky="w")

        self.chk_sim = ttk.Checkbutton(conn_panel, text="Simulation", variable=self.var_sim)
        self.chk_sim.grid(row=1, column=5, sticky="w", pady=(8, 0))

        btn_row = tk.Frame(conn_panel, bg=PANEL)
        btn_row.grid(row=2, column=0, columnspan=6, sticky="e", pady=(10, 0))
        self.btn_connect = ttk.Button(btn_row, text="Kết nối Host", style="Green.TButton", command=self._start_worker)
        self.btn_connect.pack(side="left", padx=(0, 6))
        self.btn_disconnect = ttk.Button(
            btn_row, text="Ngắt kết nối", style="Red.TButton", command=self._stop_worker, state="disabled"
        )
        self.btn_disconnect.pack(side="left")

        # ---- Live Config received from Host ----
        cfg_panel = tk.Frame(wrap, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        cfg_panel.pack(fill="x", pady=(0, 8))

        cfg_hdr = tk.Frame(cfg_panel, bg=PANEL_ALT)
        cfg_hdr.pack(fill="x")
        tk.Label(
            cfg_hdr, text="CẤU HÌNH NHẬN TỪ HOST (TỰ ĐỘNG CẬP NHẬT)", bg=PANEL_ALT, fg=TEXT, font=("Segoe UI", 9, "bold")
        ).pack(side="left", padx=12, pady=5)

        self.lbl_cfg = tk.Label(
            cfg_panel,
            text="Copy: -   |   Lot: -   |   SL: - pt   |   TP: - pt   |   Delay: -   |   Suffix: -",
            bg=PANEL,
            fg=ACCENT,
            font=("Consolas", 10, "bold"),
            pady=10,
            padx=12,
            anchor="w",
        )
        self.lbl_cfg.pack(fill="x")

        # ---- Logs ----
        log_panel = tk.Frame(wrap, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        log_panel.pack(fill="both", expand=True)

        log_hdr = tk.Frame(log_panel, bg=PANEL_ALT)
        log_hdr.pack(fill="x")
        tk.Label(log_hdr, text="NHẬT KÝ NHẬN & KHỚP LỆNH", bg=PANEL_ALT, fg=TEXT, font=("Segoe UI", 9, "bold")).pack(
            side="left", padx=12, pady=5
        )
        ttk.Button(log_hdr, text="Xóa log", command=self._clear_logs).pack(side="right", padx=8, pady=2)

        self.txt_log = scrolledtext.ScrolledText(
            log_panel,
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

    def _emit(self, kind: str, payload: Any) -> None:
        self.ui_queue.put((kind, payload))

    def _log(self, level: str, msg: str) -> None:
        self._emit("log", (level, f"[{time.strftime('%H:%M:%S')}] {msg}"))

    def _set_form_state(self, running: bool) -> None:
        st = "disabled" if running else "normal"
        for w in (self.ent_ip, self.ent_port, self.ent_name, self.ent_id, self.ent_token, self.chk_sim):
            w.configure(state=st)
        self.btn_connect.configure(state="disabled" if running else "normal")
        self.btn_disconnect.configure(state="normal" if running else "disabled")

    def _start_worker(self) -> None:
        host_ip = self.var_ip.get().strip()
        if ":" in host_ip and not host_ip.startswith("ws://"):
            parts = host_ip.split(":", 1)
            host_ip = parts[0].strip()
            self.var_ip.set(host_ip)
            self.var_port.set(parts[1].strip())
        host_ip = host_ip.replace("ws://", "").replace("wss://", "").split("/")[0]
        if not host_ip:
            messagebox.showwarning("Lỗi", "Vui lòng nhập Host IP.")
            return
        try:
            port = int(self.var_port.get().strip())
        except ValueError:
            messagebox.showwarning("Lỗi", "Port phải là số nguyên.")
            return

        conn_cfg = {
            "host_ip": host_ip,
            "port": port,
            "name": self.var_name.get().strip() or "Slave-01",
            "slave_id": self.var_id.get().strip() or "slave-01",
            "token": self.var_token.get().strip(),
        }
        save_config(conn_cfg)

        self._stop_event.clear()
        self._connected_flag = True
        self._set_form_state(True)
        sim_mode = bool(self.var_sim.get())

        self._worker_thread = threading.Thread(
            target=self._run_async_loop, args=(conn_cfg, sim_mode), daemon=True
        )
        self._worker_thread.start()

    def _stop_worker(self) -> None:
        self._stop_event.set()
        self._connected_flag = False
        self._set_form_state(False)
        self._emit("status", ("OFFLINE", RED))
        self._log("warn", "Đã yêu cầu ngắt kết nối.")

    def _run_async_loop(self, conn_cfg: Dict[str, Any], simulate: bool) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._ws_main(conn_cfg, simulate))
        finally:
            loop.close()

    async def _ws_main(self, conn_cfg: Dict[str, Any], simulate: bool) -> None:
        executor = MT5SlaveExecutor(simulate=simulate, ticket_map_path=BASE_DIR / "ticket_map.json")
        executor.connect()
        ws_url = f"ws://{conn_cfg['host_ip']}:{conn_cfg['port']}/ws/slave"
        self._log("info", f"Khởi động Slave ({executor.get_mode()}) → {ws_url}")
        if executor.last_error:
            self._log("warn", executor.last_error)

        live_cfg: Dict[str, Any] = {}
        send_lock = asyncio.Lock()
        backoff = 1.5

        async def send_json(ws: Any, payload: Dict[str, Any]) -> None:
            async with send_lock:
                await ws.send(json.dumps(payload, ensure_ascii=False))

        async def handle_signal(ws: Any, msg: Dict[str, Any]) -> None:
            cfg = msg.get("config") or live_cfg
            action = str(msg.get("action", "OPEN")).upper()
            host_ticket = int(msg.get("host_ticket", 0))
            symbol = str(msg.get("symbol", ""))
            side = str(msg.get("side", "BUY")).upper()
            is_test = bool(msg.get("is_test", False))
            delay_ms = compute_delay_ms(cfg)
            tag = "TEST " if is_test else ""

            self._log("signal", f"Nhận {tag}{action} #{host_ticket} {side} {symbol} | chờ delay {delay_ms}ms...")
            if delay_ms > 0:
                await asyncio.sleep(delay_ms / 1000.0)

            lot = float(cfg.get("lot", 0.01))
            sl_points, tp_points = compute_sl_tp_points(cfg)
            suffix = str(cfg.get("symbol_suffix", ""))
            deviation = int(cfg.get("deviation", 20))
            comment = str(cfg.get("comment", ""))

            if action == "OPEN":
                res = await asyncio.to_thread(
                    executor.open_market_order,
                    host_ticket,
                    symbol,
                    side,
                    lot,
                    sl_points,
                    tp_points,
                    suffix,
                    deviation,
                    comment,
                )
            elif action == "CLOSE":
                res = await asyncio.to_thread(
                    executor.close_order, host_ticket, symbol, side, suffix, deviation, comment
                )
            else:
                res = {"ok": False, "action": action, "host_ticket": host_ticket, "symbol": symbol, "error": "Unknown action"}

            res["type"] = "order_result"
            res["delay_ms"] = delay_ms
            res["is_test"] = is_test
            res["slave_id"] = conn_cfg["slave_id"]

            if res.get("ok"):
                self._log(
                    "success",
                    f"KHỚP {action} {res.get('symbol')} #{res.get('slave_ticket')} @ {res.get('price')} | SL={res.get('sl')} TP={res.get('tp')} | delay={delay_ms}ms",
                )
            else:
                self._log("error", f"LỖI {action} {symbol}: {res.get('error')}")

            try:
                await send_json(ws, res)
            except Exception:
                pass

        while not self._stop_event.is_set():
            try:
                self._emit("status", ("CONNECTING...", AMBER))
                async with websockets.connect(ws_url, ping_interval=20, ping_timeout=20) as ws:
                    backoff = 1.5
                    acc = executor.get_account_info()
                    self._emit("account", (acc, executor.get_mode()))
                    await send_json(ws, {
                        "type": "register",
                        "slave_id": conn_cfg["slave_id"],
                        "name": conn_cfg["name"],
                        "token": conn_cfg.get("token", ""),
                        "mode": executor.get_mode(),
                        "account": acc,
                    })
                    self._emit("status", (f"ONLINE ({executor.get_mode()})", GREEN))

                    async def updater() -> None:
                        while not self._stop_event.is_set():
                            await asyncio.sleep(5.0)
                            a = executor.get_account_info()
                            self._emit("account", (a, executor.get_mode()))
                            await send_json(ws, {
                                "type": "account_update",
                                "mode": executor.get_mode(),
                                "account": a,
                            })

                    upd_task = asyncio.create_task(updater())
                    try:
                        while not self._stop_event.is_set():
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                            except asyncio.TimeoutError:
                                continue
                            msg = json.loads(raw)
                            mtype = msg.get("type")
                            if mtype == "registered":
                                live_cfg = msg.get("config") or {}
                                self._emit("config", live_cfg)
                                self._log("success", "Đã kết nối Host thành công!")
                            elif mtype == "config_update":
                                live_cfg = msg.get("config") or {}
                                self._emit("config", live_cfg)
                                self._log("info", "Đã cập nhật cấu hình mới từ Host.")
                            elif mtype == "ping":
                                await send_json(ws, {"type": "pong", "ts_ms": msg.get("ts_ms")})
                            elif mtype == "signal":
                                asyncio.create_task(handle_signal(ws, msg))
                            elif mtype == "error":
                                self._log("error", f"Host error: {msg.get('message')}")
                    finally:
                        upd_task.cancel()
                        try:
                            await upd_task
                        except asyncio.CancelledError:
                            pass
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                self._emit("status", ("RECONNECTING", AMBER))
                self._log("warn", f"Mất kết nối ({exc}). Thử lại sau {backoff:.1f}s...")
                for _ in range(int(backoff * 10)):
                    if self._stop_event.is_set():
                        break
                    await asyncio.sleep(0.1)
                backoff = min(15.0, backoff * 1.4)

        executor.shutdown()

    def _clear_logs(self) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    lvl, line = payload
                    self.txt_log.configure(state="normal")
                    self.txt_log.insert("end", line + "\n", lvl)
                    self.txt_log.see("end")
                    self.txt_log.configure(state="disabled")
                elif kind == "status":
                    txt, color = payload
                    self.lbl_status.configure(text=f" {txt} ", fg=color)
                elif kind == "account":
                    acc, mode = payload
                    if acc and acc.get("login"):
                        self.lbl_acc.configure(
                            text=f"[{mode}] Account: {acc.get('login')} ({acc.get('server')}) | Balance: {acc.get('balance', 0):.2f} {acc.get('currency', 'USD')}"
                        )
                elif kind == "config":
                    cfg = payload or {}
                    dm = str(cfg.get("delay_mode", "none"))
                    delay_txt = (
                        f"Cố định {cfg.get('delay_fixed_ms', 0)}ms"
                        if dm == "fixed"
                        else f"Ngẫu nhiên {cfg.get('delay_min_ms', 0)}-{cfg.get('delay_max_ms', 0)}ms"
                        if dm == "random"
                        else "Không nghỉ"
                    )
                    self.lbl_cfg.configure(
                        text=(
                            f"Copy: {'BẬT' if cfg.get('enabled', True) else 'TẮT'}   |   "
                            f"Lot: {cfg.get('lot', 0.01)}   |   "
                            f"SL: {format_points_desc(cfg, 'sl')}   |   "
                            f"TP: {format_points_desc(cfg, 'tp')}   |   "
                            f"Delay: {delay_txt}   |   "
                            f"Suffix: '{cfg.get('symbol_suffix', '')}'"
                        )
                    )
        except queue.Empty:
            pass
        finally:
            self.root.after(150, self._drain_queue)

    def _on_close(self) -> None:
        self._stop_event.set()
        self.root.destroy()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MT5 Copy Trade - Slave Tkinter GUI")
    parser.add_argument("--simulate", action="store_true", help="Bật sẵn chế độ mô phỏng")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    root = tk.Tk()
    SlaveGUI(root=root, simulate=args.simulate)
    root.mainloop()
