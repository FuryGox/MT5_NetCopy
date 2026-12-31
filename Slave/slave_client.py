"""
MT5 Copy Trade - Slave WebSocket Client.

Usage:
    python slave_client.py                               # Interactive prompt (saves slave_config.json)
    python slave_client.py --host 192.168.1.10 --port 8000 --name May-01
    python slave_client.py --host 127.0.0.1 --simulate   # Test without MT5
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import socket
import sys
import time
from pathlib import Path
from typing import Any, Dict

import websockets

from mt5_executor import MT5SlaveExecutor

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = BASE_DIR / "slave_config.json"


def default_slave_id() -> str:
    host = socket.gethostname().lower().replace(" ", "-")
    return f"slave-{host[:20]}"


def load_saved_config() -> Dict[str, Any]:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {
        "host_ip": "127.0.0.1",
        "port": 8000,
        "slave_id": default_slave_id(),
        "name": socket.gethostname(),
        "token": "",
    }


def save_config(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def prompt_connection_config(args: argparse.Namespace) -> Dict[str, Any]:
    saved = load_saved_config()

    if args.host:
        saved["host_ip"] = args.host.strip()
    if args.port:
        saved["port"] = int(args.port)
    if args.id:
        saved["slave_id"] = args.id.strip()
    if args.name:
        saved["name"] = args.name.strip()
    if args.token is not None:
        saved["token"] = args.token.strip()

    # Interactive prompt only if --host was not supplied and not --no-prompt
    if not args.host and not args.no_prompt:
        print("=" * 56)
        print("  CẤU HÌNH KẾT NỐI SLAVE -> HOST")
        print("=" * 56)
        ip_in = input(f"Nhập Host IP [{saved['host_ip']}]: ").strip()
        if ip_in:
            # Allow user to paste "192.168.1.10:8000" directly
            if ":" in ip_in and not ip_in.startswith("ws://"):
                parts = ip_in.split(":", 1)
                saved["host_ip"] = parts[0].strip()
                try:
                    saved["port"] = int(parts[1].strip())
                except ValueError:
                    pass
            else:
                saved["host_ip"] = ip_in.replace("ws://", "").replace("wss://", "").split("/")[0]

        port_in = input(f"Nhập Port Host [{saved['port']}]: ").strip()
        if port_in:
            try:
                saved["port"] = int(port_in)
            except ValueError:
                pass

        name_in = input(f"Tên Slave hiển thị ở Host [{saved['name']}]: ").strip()
        if name_in:
            saved["name"] = name_in

        id_in = input(f"Slave ID (duy nhất) [{saved['slave_id']}]: ").strip()
        if id_in:
            saved["slave_id"] = id_in

        token_in = input(f"Auth Token (Enter để bỏ qua) [{'***' if saved.get('token') else 'none'}]: ").strip()
        if token_in:
            saved["token"] = token_in

    save_config(saved)
    return saved


def compute_delay_ms(cfg: Dict[str, Any]) -> int:
    """Compute delay in milliseconds from Host-pushed Slave config."""
    mode = str(cfg.get("delay_mode", "none")).lower()
    if mode == "fixed":
        return max(0, int(cfg.get("delay_fixed_ms", 0)))
    if mode == "random":
        d_min = max(0, int(cfg.get("delay_min_ms", 0)))
        d_max = max(d_min, int(cfg.get("delay_max_ms", d_min)))
        return random.randint(d_min, d_max)
    return 0


def _resolve_points(mode: str, fixed_val: int, min_val: int, max_val: int, step: int) -> int:
    """Resolve SL/TP points as either fixed or random within [min_val, max_val] rounded to step."""
    if str(mode).lower() != "random":
        return max(0, int(fixed_val))
    lo = max(0, int(min_val))
    hi = max(lo, int(max_val))
    st = max(1, int(step))
    raw = random.randint(lo, hi)
    if st > 1:
        rounded = int(round(raw / st) * st)
        if rounded < lo:
            ceil_val = ((lo + st - 1) // st) * st
            rounded = ceil_val if ceil_val <= hi else lo
        elif rounded > hi:
            floor_val = (hi // st) * st
            rounded = floor_val if floor_val >= lo else hi
        return max(0, rounded)
    return raw


def compute_sl_tp_points(cfg: Dict[str, Any]) -> tuple[int, int]:
    """Compute (sl_points, tp_points) from Host-pushed Slave config."""
    sl_pts = _resolve_points(
        cfg.get("sl_mode", "fixed"),
        cfg.get("sl_points", 0),
        cfg.get("sl_min_points", 0),
        cfg.get("sl_max_points", 0),
        cfg.get("sl_step", 1),
    )
    tp_pts = _resolve_points(
        cfg.get("tp_mode", "fixed"),
        cfg.get("tp_points", 0),
        cfg.get("tp_min_points", 0),
        cfg.get("tp_max_points", 0),
        cfg.get("tp_step", 1),
    )
    return sl_pts, tp_pts


def format_points_desc(cfg: Dict[str, Any], kind: str) -> str:
    """Format SL or TP config summary for display."""
    mode = str(cfg.get(f"{kind}_mode", "fixed")).lower()
    if mode == "random":
        lo = cfg.get(f"{kind}_min_points", 0)
        hi = cfg.get(f"{kind}_max_points", 0)
        st = cfg.get(f"{kind}_step", 1)
        return f"random {lo}-{hi}pt (bước {st})"
    return f"{cfg.get(f'{kind}_points', 0)}pt"


def ts() -> str:
    return time.strftime("%H:%M:%S")


class SlaveClient:
    def __init__(self, conn_cfg: Dict[str, Any], simulate: bool = False) -> None:
        self.conn_cfg = conn_cfg
        self.executor = MT5SlaveExecutor(
            simulate=simulate,
            ticket_map_path=BASE_DIR / "ticket_map.json",
        )
        self.live_cfg: Dict[str, Any] = {}
        self.ws_url = f"ws://{conn_cfg['host_ip']}:{conn_cfg['port']}/ws/slave"
        self._send_lock = asyncio.Lock()

    async def send_json(self, ws: Any, payload: Dict[str, Any]) -> None:
        async with self._send_lock:
            await ws.send(json.dumps(payload, ensure_ascii=False))

    async def handle_signal(self, ws: Any, msg: Dict[str, Any]) -> None:
        cfg = msg.get("config") or self.live_cfg
        action = str(msg.get("action", "OPEN")).upper()
        host_ticket = int(msg.get("host_ticket", 0))
        symbol = str(msg.get("symbol", ""))
        side = str(msg.get("side", "BUY")).upper()
        is_test = bool(msg.get("is_test", False))

        delay_ms = compute_delay_ms(cfg)
        tag = "TEST " if is_test else ""
        print(f"[{ts()}] Nhận {tag}{action} #{host_ticket} {side} {symbol} | chờ delay {delay_ms}ms...")

        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)

        lot = float(cfg.get("lot", 0.01))
        sl_points, tp_points = compute_sl_tp_points(cfg)
        suffix = str(cfg.get("symbol_suffix", ""))
        deviation = int(cfg.get("deviation", 20))
        comment = str(cfg.get("comment", ""))

        if action == "OPEN":
            result = await asyncio.to_thread(
                self.executor.open_market_order,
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
            result = await asyncio.to_thread(
                self.executor.close_order,
                host_ticket,
                symbol,
                side,
                suffix,
                deviation,
                comment,
            )
        else:
            result = {
                "ok": False,
                "action": action,
                "host_ticket": host_ticket,
                "symbol": symbol,
                "error": f"Unknown action: {action}",
            }

        result["type"] = "order_result"
        result["delay_ms"] = delay_ms
        result["is_test"] = is_test
        result["slave_id"] = self.conn_cfg["slave_id"]

        if result.get("ok"):
            print(
                f"[{ts()}] [OK] {action} {result.get('symbol')} #{result.get('slave_ticket')} "
                f"@ {result.get('price')} | SL={result.get('sl')} TP={result.get('tp')} | delay={delay_ms}ms"
            )
        else:
            print(f"[{ts()}] [ERR] {action} {symbol}: {result.get('error')}")

        try:
            await self.send_json(ws, result)
        except Exception as exc:
            print(f"[{ts()}] Không gửi được kết quả về Host: {exc}")

    async def account_updater(self, ws: Any) -> None:
        while True:
            await asyncio.sleep(5.0)
            try:
                await self.send_json(ws, {
                    "type": "account_update",
                    "mode": self.executor.get_mode(),
                    "account": self.executor.get_account_info(),
                })
            except Exception:
                return

    async def run_forever(self) -> None:
        self.executor.connect()
        print("=" * 56)
        print(f"  MT5 COPY TRADE - SLAVE ({self.executor.get_mode()})")
        print("=" * 56)
        print(f"  Slave ID  : {self.conn_cfg['slave_id']}")
        print(f"  Slave Name: {self.conn_cfg['name']}")
        print(f"  Host URL  : {self.ws_url}")
        if self.executor.last_error:
            print(f"  Lưu ý     : {self.executor.last_error}")
        print("=" * 56)

        backoff = 1.5
        while True:
            try:
                print(f"[{ts()}] Đang kết nối tới Host {self.ws_url}...")
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20) as ws:
                    backoff = 1.5
                    await self.send_json(ws, {
                        "type": "register",
                        "slave_id": self.conn_cfg["slave_id"],
                        "name": self.conn_cfg["name"],
                        "token": self.conn_cfg.get("token", ""),
                        "mode": self.executor.get_mode(),
                        "account": self.executor.get_account_info(),
                    })

                    updater = asyncio.create_task(self.account_updater(ws))
                    try:
                        async for raw in ws:
                            msg = json.loads(raw)
                            mtype = msg.get("type")

                            if mtype == "registered":
                                self.live_cfg = msg.get("config") or {}
                                print(f"[{ts()}] Đã kết nối Host thành công! Cấu hình nhận từ Host:")
                                self._print_cfg(self.live_cfg)

                            elif mtype == "config_update":
                                self.live_cfg = msg.get("config") or {}
                                print(f"[{ts()}] Cập nhật cấu hình từ Host:")
                                self._print_cfg(self.live_cfg)

                            elif mtype == "ping":
                                await self.send_json(ws, {"type": "pong", "ts_ms": msg.get("ts_ms")})

                            elif mtype == "signal":
                                asyncio.create_task(self.handle_signal(ws, msg))

                            elif mtype == "error":
                                print(f"[{ts()}] [HOST ERROR] {msg.get('message')}")
                    finally:
                        updater.cancel()
                        try:
                            await updater
                        except asyncio.CancelledError:
                            pass

            except KeyboardInterrupt:
                print(f"\n[{ts()}] Dừng Slave theo yêu cầu người dùng.")
                break
            except Exception as exc:
                print(f"[{ts()}] Mất kết nối ({exc}). Thử lại sau {backoff:.1f}s...")
                await asyncio.sleep(backoff)
                backoff = min(15.0, backoff * 1.4)

        self.executor.shutdown()

    @staticmethod
    def _print_cfg(cfg: Dict[str, Any]) -> None:
        dmode = cfg.get("delay_mode", "none")
        if dmode == "fixed":
            delay_txt = f"cố định {cfg.get('delay_fixed_ms', 0)}ms"
        elif dmode == "random":
            delay_txt = f"ngẫu nhiên {cfg.get('delay_min_ms', 0)}-{cfg.get('delay_max_ms', 0)}ms"
        else:
            delay_txt = "không nghỉ (0ms)"
        print(
            f"    Copy={'BẬT' if cfg.get('enabled', True) else 'TẮT'} | "
            f"Lot={cfg.get('lot')} | SL={format_points_desc(cfg, 'sl')} | TP={format_points_desc(cfg, 'tp')} | "
            f"Delay={delay_txt} | Suffix='{cfg.get('symbol_suffix', '')}'"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MT5 Copy Trade - Slave Client")
    parser.add_argument("--host", default=None, help="Địa chỉ IP máy Host (vd: 192.168.1.10)")
    parser.add_argument("--port", type=int, default=None, help="Port máy Host (mặc định 8000)")
    parser.add_argument("--id", default=None, help="Slave ID duy nhất")
    parser.add_argument("--name", default=None, help="Tên hiển thị của Slave trên Host UI")
    parser.add_argument("--token", default=None, help="Auth token (nếu Host có đặt)")
    parser.add_argument("--simulate", action="store_true", help="Chạy chế độ mô phỏng (không cần MT5)")
    parser.add_argument("--no-prompt", action="store_true", help="Dùng cấu hình đã lưu mà không hỏi lại")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    cfg = prompt_connection_config(args)
    client = SlaveClient(conn_cfg=cfg, simulate=args.simulate)
    try:
        asyncio.run(client.run_forever())
    except KeyboardInterrupt:
        pass
