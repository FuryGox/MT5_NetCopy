"""
MT5 Copy Trade - Host Server (FastAPI + WebSocket + MT5 Monitor).

Usage:
    python host_server.py                  # Auto mode (uses MT5 if installed, else Simulation)
    python host_server.py --simulate       # Force Simulation mode (no MT5 needed)
    python host_server.py --port 8000      # Custom port
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import socket
import sys
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config_store import ConfigStore
from mt5_monitor import MT5HostMonitor

APP_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
STATIC_DIR = BUNDLE_DIR / "static" if (BUNDLE_DIR / "static").exists() else APP_DIR / "static"
CONFIG_PATH = APP_DIR / "host_config.json"


def get_lan_ips() -> List[str]:
    """Detect local LAN IPv4 addresses for Slaves to connect to."""
    ips: List[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        primary = sock.getsockname()[0]
        sock.close()
        if primary and not primary.startswith("127."):
            ips.append(primary)
    except Exception:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass

    if not ips:
        ips.append("127.0.0.1")
    return ips


class SlaveConnection:
    """Represents a currently connected Slave WebSocket."""

    def __init__(self, slave_id: str, ws: WebSocket, ip: str) -> None:
        self.slave_id = slave_id
        self.ws = ws
        self.ip = ip
        self.connected_at = time.time()
        self.last_seen = time.time()
        self.ping_ms: Optional[float] = None
        self.account: Dict[str, Any] = {}
        self.mode: str = "UNKNOWN"
        self.last_result: Optional[Dict[str, Any]] = None
        self._send_lock = asyncio.Lock()

    async def send_json(self, payload: Dict[str, Any]) -> bool:
        async with self._send_lock:
            try:
                await self.ws.send_text(json.dumps(payload, ensure_ascii=False))
                return True
            except Exception:
                return False


class CopyHostApp:
    """Shared state and coordinator for the MT5 Copy Host."""

    def __init__(self, simulate: bool = False) -> None:
        self.store = ConfigStore(CONFIG_PATH)
        self.monitor = MT5HostMonitor(simulate=simulate)
        self.slaves: Dict[str, SlaveConnection] = {}
        self.ui_clients: List[WebSocket] = []
        self.logs: Deque[Dict[str, Any]] = deque(maxlen=250)
        self.positions: List[Dict[str, Any]] = []
        self.signals_sent = 0
        self._ticket_targets: Dict[int, List[str]] = {}
        self.lan_ips = get_lan_ips()
        self.port = self.store.get_host_settings()["port"]
        self._monitor_task: Optional[asyncio.Task[None]] = None
        self._heartbeat_task: Optional[asyncio.Task[None]] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False

    def add_log(self, level: str, message: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        entry = {
            "id": uuid.uuid4().hex[:8],
            "time": time.strftime("%H:%M:%S"),
            "timestamp_ms": int(time.time() * 1000),
            "level": level,  # "info" | "success" | "warn" | "error" | "signal"
            "message": message,
            "meta": meta or {},
        }
        self.logs.appendleft(entry)
        return entry

    def build_slaves_snapshot(self) -> List[Dict[str, Any]]:
        configs = self.store.get_all_slaves()
        all_ids = list(dict.fromkeys(list(self.slaves.keys()) + list(configs.keys())))
        result: List[Dict[str, Any]] = []
        for sid in sorted(all_ids):
            cfg = self.store.get_slave_config(sid)
            conn = self.slaves.get(sid)
            result.append({
                "slave_id": sid,
                "online": conn is not None,
                "ip": conn.ip if conn else "",
                "mode": conn.mode if conn else "",
                "ping_ms": round(conn.ping_ms, 1) if (conn and conn.ping_ms is not None) else None,
                "account": conn.account if conn else {},
                "last_result": conn.last_result if conn else None,
                "connected_at": conn.connected_at if conn else None,
                "config": cfg,
            })
        return result

    def build_state_snapshot(self) -> Dict[str, Any]:
        return {
            "type": "state",
            "host_account": self.monitor.get_account_info(),
            "settings": self.store.get_host_settings(),
            "lan_ips": self.lan_ips,
            "port": self.port,
            "ws_urls": [f"ws://{ip}:{self.port}/ws/slave" for ip in self.lan_ips],
            "signals_sent": self.signals_sent,
            "positions": self.positions,
            "slaves": self.build_slaves_snapshot(),
            "logs": list(self.logs),
        }

    async def broadcast_ui(self, payload: Dict[str, Any]) -> None:
        if not self.ui_clients:
            return
        text = json.dumps(payload, ensure_ascii=False)
        dead: List[WebSocket] = []
        for ws in list(self.ui_clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            if ws in self.ui_clients:
                self.ui_clients.remove(ws)

    async def emit_log(self, level: str, message: str, meta: Optional[Dict[str, Any]] = None) -> None:
        entry = self.add_log(level, message, meta)
        print(f"[{entry['time']}] [{level.upper()}] {message}")
        await self.broadcast_ui({"type": "log", "entry": entry})

    async def push_state_to_ui(self) -> None:
        await self.broadcast_ui(self.build_state_snapshot())

    async def push_config_to_slave(self, slave_id: str) -> bool:
        conn = self.slaves.get(slave_id)
        if not conn:
            return False
        cfg = self.store.get_slave_config(slave_id)
        return await conn.send_json({
            "type": "config_update",
            "slave_id": slave_id,
            "config": cfg,
        })

    async def broadcast_signal(self, event: Dict[str, Any], target_slave_id: Optional[str] = None) -> int:
        """Send an OPEN or CLOSE signal tailored with each Slave's own lot/SL/TP/delay config."""
        action = str(event.get("action", "OPEN")).upper()
        host_ticket = int(event.get("host_ticket", 0))
        settings = self.store.get_host_settings()
        dispatch_mode = settings.get("dispatch_mode", "all")

        # Build eligible connected targets
        if target_slave_id:
            if target_slave_id not in self.slaves:
                await self.emit_log("warn", f"Slave mục tiêu [{target_slave_id}] đang offline.")
                return 0
            eligible = [(target_slave_id, self.slaves[target_slave_id], self.store.get_slave_config(target_slave_id))]
        else:
            eligible = []
            for sid, conn in list(self.slaves.items()):
                cfg = self.store.get_slave_config(sid)
                if cfg.get("enabled", True):
                    eligible.append((sid, conn, cfg))

        if not eligible:
            await self.emit_log(
                "warn",
                f"Phát hiện {action} #{host_ticket} {event.get('symbol', '')} nhưng chưa có Slave nào online & bật Copy.",
            )
            return 0

        # Select final targets based on action and dispatch mode
        mode_note = dispatch_mode
        if target_slave_id:
            chosen = eligible
            mode_note = "direct"
        elif action == "OPEN":
            if dispatch_mode == "random_one":
                chosen = random.sample(eligible, 1)
                mode_note = f"random_one (1/{len(eligible)})"
            elif dispatch_mode == "random_n":
                n = max(1, int(settings.get("dispatch_random_count", 1)))
                k = min(len(eligible), n)
                chosen = random.sample(eligible, k)
                mode_note = f"random_n ({k}/{len(eligible)})"
            else:
                chosen = eligible
                mode_note = f"all ({len(eligible)})"
            if host_ticket:
                self._ticket_targets[host_ticket] = [sid for sid, _, _ in chosen]
        elif action == "CLOSE" and host_ticket in self._ticket_targets:
            mapped_ids = set(self._ticket_targets.pop(host_ticket))
            chosen = [(sid, conn, self.store.get_slave_config(sid)) for sid, conn in list(self.slaves.items()) if sid in mapped_ids]
            mode_note = f"matched ({len(chosen)})"
            if not chosen:
                await self.emit_log(
                    "warn",
                    f"Phát hiện CLOSE #{host_ticket} {event.get('symbol', '')} nhưng Slave giữ lệnh đã offline.",
                )
                return 0
        else:
            chosen = eligible
            mode_note = f"all ({len(eligible)})"

        signal_id = uuid.uuid4().hex[:10]
        sent_names: List[str] = []
        sent_count = 0
        for sid, conn, cfg in chosen:
            payload = {
                "type": "signal",
                "signal_id": signal_id,
                "action": action,
                "host_ticket": host_ticket,
                "symbol": event["symbol"],
                "side": event.get("side", "BUY"),
                "host_volume": event.get("host_volume", 0.0),
                "host_price": event.get("host_price", 0.0),
                "is_test": bool(event.get("is_test", False)),
                "timestamp_ms": int(time.time() * 1000),
                "config": cfg,
            }
            ok = await conn.send_json(payload)
            if ok:
                sent_count += 1
                self.signals_sent += 1
                sent_names.append(cfg.get("name") or sid)

        if sent_count > 0:
            action_label = "TEST " + action if event.get("is_test") else action
            names_txt = ", ".join(sent_names)
            await self.emit_log(
                "signal",
                f"Đã gửi {action_label} #{host_ticket} {event.get('side', '')} {event.get('symbol', '')} [{mode_note}] → [{names_txt}]",
                {"signal_id": signal_id, "event": event, "targets": [s[0] for s in chosen]},
            )
        return sent_count

    async def monitor_loop(self) -> None:
        self.monitor.connect()
        mode = "SIMULATION" if self.monitor.simulate else "LIVE MT5"
        await self.emit_log("info", f"Host Monitor khởi động (chế độ: {mode}).")
        if self.monitor.last_error:
            await self.emit_log("warn", self.monitor.last_error)

        last_ui_push = 0.0
        while self._running:
            settings = self.store.get_host_settings()
            interval_s = max(0.05, settings.get("poll_interval_ms", 150) / 1000.0)

            events, positions = self.monitor.poll_events()
            self.positions = positions

            for event in events:
                await self.broadcast_signal(event)

            now = time.monotonic()
            if events or (now - last_ui_push >= 1.0):
                last_ui_push = now
                await self.push_state_to_ui()

            await asyncio.sleep(interval_s)

    async def heartbeat_loop(self) -> None:
        while self._running:
            await asyncio.sleep(5.0)
            now_ms = int(time.time() * 1000)
            for sid, conn in list(self.slaves.items()):
                await conn.send_json({"type": "ping", "ts_ms": now_ms})

    async def start(self) -> None:
        self._running = True
        self._loop = asyncio.get_running_loop()
        self._monitor_task = asyncio.create_task(self.monitor_loop())
        self._heartbeat_task = asyncio.create_task(self.heartbeat_loop())

    async def stop(self) -> None:
        self._running = False
        for task in (self._monitor_task, self._heartbeat_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self.monitor.shutdown()


# Will be overridden in main() if --simulate is passed
host_app = CopyHostApp(simulate=False)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await host_app.start()
    try:
        yield
    finally:
        await host_app.stop()


app = FastAPI(title="MT5 Copy Trade Host", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    html_file = STATIC_DIR / "index.html"
    if not html_file.exists():
        return JSONResponse({"error": "static/index.html not found"}, status_code=404)
    return FileResponse(str(html_file))


@app.get("/api/state")
async def api_state():
    return host_app.build_state_snapshot()


@app.put("/api/settings")
async def api_update_settings(payload: Dict[str, Any]):
    settings = host_app.store.update_host_settings(payload)
    await host_app.emit_log("info", f"Đã cập nhật cài đặt Host (poll: {settings['poll_interval_ms']}ms).")
    await host_app.push_state_to_ui()
    return {"ok": True, "settings": settings}


@app.put("/api/slaves/{slave_id}/config")
async def api_update_slave_config(slave_id: str, payload: Dict[str, Any]):
    cfg = host_app.store.update_slave_config(slave_id, payload)
    pushed = await host_app.push_config_to_slave(slave_id)
    sl_desc = (
        f"random {cfg['sl_min_points']}-{cfg['sl_max_points']}pt (bước {cfg['sl_step']})"
        if cfg.get("sl_mode") == "random"
        else f"{cfg['sl_points']}pt"
    )
    tp_desc = (
        f"random {cfg['tp_min_points']}-{cfg['tp_max_points']}pt (bước {cfg['tp_step']})"
        if cfg.get("tp_mode") == "random"
        else f"{cfg['tp_points']}pt"
    )
    delay_desc = (
        "không nghỉ"
        if cfg["delay_mode"] == "none"
        else f"cố định {cfg['delay_fixed_ms']}ms"
        if cfg["delay_mode"] == "fixed"
        else f"ngẫu nhiên {cfg['delay_min_ms']}-{cfg['delay_max_ms']}ms"
    )
    status_note = "đã đồng bộ xuống Slave" if pushed else "đã lưu (Slave đang offline)"
    await host_app.emit_log(
        "success",
        f"Cấu hình [{cfg['name'] or slave_id}]: Lot={cfg['lot']}, SL={sl_desc}, TP={tp_desc}, Delay={delay_desc} ({status_note}).",
    )
    await host_app.push_state_to_ui()
    return {"ok": True, "slave_id": slave_id, "config": cfg, "pushed": pushed}


@app.delete("/api/slaves/{slave_id}")
async def api_delete_slave(slave_id: str):
    if slave_id in host_app.slaves:
        raise HTTPException(status_code=400, detail="Không thể xóa Slave đang online.")
    deleted = host_app.store.delete_slave_config(slave_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Không tìm thấy Slave.")
    await host_app.emit_log("info", f"Đã xóa cấu hình Slave [{slave_id}].")
    await host_app.push_state_to_ui()
    return {"ok": True}


@app.post("/api/test-signal")
async def api_test_signal(payload: Dict[str, Any]):
    action = str(payload.get("action", "OPEN")).upper()
    if action not in ("OPEN", "CLOSE"):
        raise HTTPException(status_code=400, detail="action phải là OPEN hoặc CLOSE")
    symbol = str(payload.get("symbol", "EURUSD")).upper().strip() or "EURUSD"
    side = str(payload.get("side", "BUY")).upper()
    if side not in ("BUY", "SELL"):
        side = "BUY"
    host_ticket = int(payload.get("host_ticket", int(time.time()) % 1000000))
    target_slave_id = payload.get("target_slave_id") or None

    event = {
        "action": action,
        "host_ticket": host_ticket,
        "symbol": symbol,
        "side": side,
        "host_volume": 0.01,
        "host_price": 0.0,
        "is_test": True,
    }
    sent = await host_app.broadcast_signal(event, target_slave_id=target_slave_id)
    return {"ok": True, "sent": sent, "host_ticket": host_ticket}


@app.post("/api/sim/open")
async def api_sim_open(payload: Dict[str, Any]):
    if not host_app.monitor.simulate:
        raise HTTPException(status_code=400, detail="Chỉ khả dụng ở chế độ Simulation.")
    symbol = str(payload.get("symbol", "EURUSD")).upper().strip() or "EURUSD"
    side = str(payload.get("side", "BUY")).upper()
    volume = float(payload.get("volume", 0.01))
    pos = host_app.monitor.sim_open_position(symbol=symbol, side=side, volume=volume)
    return {"ok": True, "position": pos.to_dict()}


@app.post("/api/sim/close/{ticket}")
async def api_sim_close(ticket: int):
    if not host_app.monitor.simulate:
        raise HTTPException(status_code=400, detail="Chỉ khả dụng ở chế độ Simulation.")
    pos = host_app.monitor.sim_close_position(ticket)
    if not pos:
        raise HTTPException(status_code=404, detail="Không tìm thấy lệnh mô phỏng.")
    return {"ok": True, "closed": pos.to_dict()}


@app.websocket("/ws/ui")
async def ws_ui(websocket: WebSocket):
    await websocket.accept()
    host_app.ui_clients.append(websocket)
    try:
        await websocket.send_text(json.dumps(host_app.build_state_snapshot(), ensure_ascii=False))
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in host_app.ui_clients:
            host_app.ui_clients.remove(websocket)


@app.websocket("/ws/slave")
async def ws_slave(websocket: WebSocket):
    await websocket.accept()
    client_ip = websocket.client.host if websocket.client else "unknown"
    slave_id: Optional[str] = None
    conn: Optional[SlaveConnection] = None

    try:
        # Expect registration message first
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=15.0)
        msg = json.loads(raw)
        if msg.get("type") != "register":
            await websocket.send_text(json.dumps({"type": "error", "message": "Expected register message"}))
            await websocket.close(code=1008)
            return

        expected_token = host_app.store.get_host_settings().get("auth_token", "")
        if expected_token and msg.get("token", "") != expected_token:
            await websocket.send_text(json.dumps({"type": "error", "message": "Sai auth token!"}))
            await host_app.emit_log("warn", f"Từ chối Slave từ {client_ip}: sai auth token.")
            await websocket.close(code=1008)
            return

        slave_id = str(msg.get("slave_id") or f"slave-{uuid.uuid4().hex[:6]}").strip()
        slave_name = str(msg.get("name") or slave_id).strip()

        # Replace existing connection with same slave_id if any
        old_conn = host_app.slaves.get(slave_id)
        if old_conn and old_conn.ws is not websocket:
            try:
                await old_conn.ws.close(code=1000)
            except Exception:
                pass

        conn = SlaveConnection(slave_id=slave_id, ws=websocket, ip=client_ip)
        conn.mode = str(msg.get("mode", "LIVE"))
        conn.account = msg.get("account") or {}
        host_app.slaves[slave_id] = conn

        cfg = host_app.store.get_slave_config(slave_id, default_name=slave_name)
        await conn.send_json({
            "type": "registered",
            "slave_id": slave_id,
            "config": cfg,
            "host_time_ms": int(time.time() * 1000),
        })

        await host_app.emit_log("success", f"Slave [{cfg['name'] or slave_id}] đã kết nối từ {client_ip} ({conn.mode}).")
        await host_app.push_state_to_ui()

        while True:
            raw_msg = await websocket.receive_text()
            data = json.loads(raw_msg)
            conn.last_seen = time.time()
            mtype = data.get("type")

            if mtype == "pong":
                ts = data.get("ts_ms")
                if isinstance(ts, (int, float)):
                    rtt = (int(time.time() * 1000) - int(ts)) / 2.0
                    conn.ping_ms = max(0.0, rtt)
            elif mtype == "account_update":
                conn.account = data.get("account") or {}
                conn.mode = str(data.get("mode", conn.mode))
            elif mtype == "order_result":
                conn.last_result = data
                ok = bool(data.get("ok"))
                action = data.get("action", "?")
                symbol = data.get("symbol", "")
                delay_ms = data.get("delay_ms", 0)
                price = data.get("price", 0)
                sl = data.get("sl", 0)
                tp = data.get("tp", 0)
                ticket = data.get("slave_ticket", "-")
                err = data.get("error", "")
                label = cfg.get("name") or slave_id
                if ok:
                    await host_app.emit_log(
                        "success",
                        f"[{label}] {action} {symbol} khớp #{ticket} @ {price} | SL={sl} TP={tp} | delay={delay_ms}ms",
                        data,
                    )
                else:
                    await host_app.emit_log(
                        "error",
                        f"[{label}] {action} {symbol} LỖI (delay={delay_ms}ms): {err}",
                        data,
                    )
                await host_app.push_state_to_ui()

    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    except Exception as exc:
        if slave_id:
            await host_app.emit_log("warn", f"Lỗi kết nối Slave [{slave_id}]: {exc}")
    finally:
        if slave_id and conn and host_app.slaves.get(slave_id) is conn:
            del host_app.slaves[slave_id]
            cfg = host_app.store.get_slave_config(slave_id)
            await host_app.emit_log("warn", f"Slave [{cfg['name'] or slave_id}] ({client_ip}) đã ngắt kết nối.")
            await host_app.push_state_to_ui()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MT5 Copy Trade - Host Server")
    parser.add_argument("--host", default=None, help="Bind IP (mặc định 0.0.0.0 để nhận qua LAN)")
    parser.add_argument("--port", type=int, default=None, help="Port server (mặc định 8000)")
    parser.add_argument("--simulate", action="store_true", help="Chạy chế độ mô phỏng (không cần MT5)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    settings = host_app.store.get_host_settings()
    bind_host = args.host or settings["host"]
    bind_port = args.port or settings["port"]

    if args.simulate:
        host_app.monitor = MT5HostMonitor(simulate=True)
    host_app.port = bind_port

    lan_ips = get_lan_ips()
    print("=" * 60)
    print("  MT5 COPY TRADE - HOST SERVER")
    print("=" * 60)
    print(f"  Dashboard UI  : http://localhost:{bind_port}")
    for ip in lan_ips:
        print(f"  Slave WS URL  : ws://{ip}:{bind_port}/ws/slave")
        print(f"  LAN UI URL    : http://{ip}:{bind_port}")
    print("=" * 60)

    uvicorn.run(app, host=bind_host, port=bind_port, log_level="warning")
