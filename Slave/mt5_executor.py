"""MT5 Slave order executor with market execution, SL/TP in points, and Simulation fallback."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import MetaTrader5 as mt5  # type: ignore
    MT5_AVAILABLE = True
except ImportError:
    mt5 = None
    MT5_AVAILABLE = False


class MT5SlaveExecutor:
    """Executes OPEN / CLOSE signals on Slave MT5 terminal at current market price."""

    def __init__(self, simulate: bool = False, ticket_map_path: str | Path = "ticket_map.json") -> None:
        self.simulate = simulate or (not MT5_AVAILABLE)
        self.connected = False
        self.last_error = ""
        self.ticket_map_path = Path(ticket_map_path)
        self._ticket_map: Dict[str, int] = {}
        self._sim_ticket_counter = 500001
        self._load_ticket_map()

    def _load_ticket_map(self) -> None:
        if self.ticket_map_path.exists():
            try:
                data = json.loads(self.ticket_map_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._ticket_map = {str(k): int(v) for k, v in data.items()}
            except Exception:
                self._ticket_map = {}

    def _save_ticket_map(self) -> None:
        try:
            self.ticket_map_path.write_text(
                json.dumps(self._ticket_map, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def connect(self) -> bool:
        if self.simulate:
            self.connected = True
            self.last_error = ""
            if not MT5_AVAILABLE:
                self.last_error = "Chưa cài MetaTrader5 — đang chạy chế độ Simulation (mô phỏng)"
            return True
        try:
            if mt5.initialize():
                self.connected = True
                self.last_error = ""
                return True
            self.connected = False
            self.last_error = f"MT5 initialize() failed: {mt5.last_error()}"
            return False
        except Exception as exc:
            self.connected = False
            self.last_error = str(exc)
            return False

    def shutdown(self) -> None:
        if not self.simulate and MT5_AVAILABLE:
            try:
                mt5.shutdown()
            except Exception:
                pass
        self.connected = False

    def get_mode(self) -> str:
        return "SIMULATION" if self.simulate else "LIVE"

    def get_account_info(self) -> Dict[str, Any]:
        if self.simulate:
            return {
                "login": 888888,
                "server": "Slave-Simulation",
                "currency": "USD",
                "balance": 5000.0,
                "equity": 5000.0,
            }
        if not self.connected:
            self.connect()
        if not self.connected:
            return {}
        try:
            info = mt5.account_info()
            if info is None:
                return {}
            return {
                "login": int(info.login),
                "server": str(info.server),
                "currency": str(info.currency),
                "balance": round(float(info.balance), 2),
                "equity": round(float(info.equity), 2),
            }
        except Exception:
            return {}

    def _normalize_volume(self, volume: float, sym_info: Any) -> float:
        vol_min = float(getattr(sym_info, "volume_min", 0.01))
        vol_max = float(getattr(sym_info, "volume_max", 100.0))
        vol_step = float(getattr(sym_info, "volume_step", 0.01)) or 0.01
        vol = max(vol_min, min(vol_max, float(volume)))
        steps = math.floor((vol + 1e-9) / vol_step)
        vol = round(steps * vol_step, 4)
        return max(vol_min, vol)

    def _filling_modes(self) -> List[int]:
        return [mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_RETURN]

    def open_market_order(
        self,
        host_ticket: int,
        symbol: str,
        side: str,
        lot: float,
        sl_points: int = 0,
        tp_points: int = 0,
        symbol_suffix: str = "",
        deviation: int = 20,
        comment: str = "MT5Copy",
    ) -> Dict[str, Any]:
        """Execute a market order at current price with SL/TP calculated in points."""
        target_symbol = f"{symbol}{symbol_suffix}" if symbol_suffix else symbol
        side_up = side.upper()

        if self.simulate:
            ticket = self._sim_ticket_counter
            self._sim_ticket_counter += 1
            point = 0.01 if "JPY" in target_symbol or "XAU" in target_symbol else 0.00001
            digits = 2 if "XAU" in target_symbol else (3 if "JPY" in target_symbol else 5)
            base_price = 2350.00 if "XAU" in target_symbol else 1.08500
            price = round(base_price + (point * 10 if side_up == "BUY" else 0), digits)
            sl = 0.0
            tp = 0.0
            if sl_points > 0:
                sl = round(price - sl_points * point if side_up == "BUY" else price + sl_points * point, digits)
            if tp_points > 0:
                tp = round(price + tp_points * point if side_up == "BUY" else price - tp_points * point, digits)
            self._ticket_map[str(host_ticket)] = ticket
            self._save_ticket_map()
            return {
                "ok": True,
                "action": "OPEN",
                "host_ticket": host_ticket,
                "slave_ticket": ticket,
                "symbol": target_symbol,
                "side": side_up,
                "lot": lot,
                "price": price,
                "sl": sl,
                "tp": tp,
                "error": "",
            }

        if not self.connected and not self.connect():
            return {
                "ok": False,
                "action": "OPEN",
                "host_ticket": host_ticket,
                "symbol": target_symbol,
                "error": self.last_error or "MT5 chưa kết nối",
            }

        if not mt5.symbol_select(target_symbol, True):
            return {
                "ok": False,
                "action": "OPEN",
                "host_ticket": host_ticket,
                "symbol": target_symbol,
                "error": f"Không tìm thấy symbol '{target_symbol}' trên MT5 Slave",
            }

        sym_info = mt5.symbol_info(target_symbol)
        tick = mt5.symbol_info_tick(target_symbol)
        if sym_info is None or tick is None:
            return {
                "ok": False,
                "action": "OPEN",
                "host_ticket": host_ticket,
                "symbol": target_symbol,
                "error": f"Không lấy được giá thị trường cho {target_symbol}",
            }

        point = float(sym_info.point)
        digits = int(sym_info.digits)
        vol = self._normalize_volume(lot, sym_info)

        if side_up == "BUY":
            order_type = mt5.ORDER_TYPE_BUY
            price = float(tick.ask)
            sl = round(price - sl_points * point, digits) if sl_points > 0 else 0.0
            tp = round(price + tp_points * point, digits) if tp_points > 0 else 0.0
        else:
            order_type = mt5.ORDER_TYPE_SELL
            price = float(tick.bid)
            sl = round(price + sl_points * point, digits) if sl_points > 0 else 0.0
            tp = round(price - tp_points * point, digits) if tp_points > 0 else 0.0

        last_err = ""
        for filling in self._filling_modes():
            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": target_symbol,
                "volume": vol,
                "type": order_type,
                "price": price,
                "sl": sl,
                "tp": tp,
                "deviation": int(deviation),
                "magic": 20261223,
                "comment": str(comment)[:31],
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            res = mt5.order_send(request)
            if res is None:
                last_err = f"order_send() trả về None: {mt5.last_error()}"
                continue
            if res.retcode == mt5.TRADE_RETCODE_DONE:
                slave_ticket = int(res.order or res.deal)
                # Map to position ticket if available
                time.sleep(0.05)
                positions = mt5.positions_get(symbol=target_symbol) or []
                for p in positions:
                    if int(p.ticket) == slave_ticket or int(p.identifier) == slave_ticket:
                        slave_ticket = int(p.ticket)
                        break
                self._ticket_map[str(host_ticket)] = slave_ticket
                self._save_ticket_map()
                return {
                    "ok": True,
                    "action": "OPEN",
                    "host_ticket": host_ticket,
                    "slave_ticket": slave_ticket,
                    "symbol": target_symbol,
                    "side": side_up,
                    "lot": vol,
                    "price": float(res.price or price),
                    "sl": sl,
                    "tp": tp,
                    "error": "",
                }
            last_err = f"retcode={res.retcode} ({res.comment})"

        return {
            "ok": False,
            "action": "OPEN",
            "host_ticket": host_ticket,
            "symbol": target_symbol,
            "error": last_err,
        }

    def close_order(
        self,
        host_ticket: int,
        symbol: str,
        side: str,
        symbol_suffix: str = "",
        deviation: int = 20,
        comment: str = "MT5Copy-Close",
    ) -> Dict[str, Any]:
        """Close the Slave position mapped to host_ticket."""
        target_symbol = f"{symbol}{symbol_suffix}" if symbol_suffix else symbol
        key = str(host_ticket)
        slave_ticket = self._ticket_map.get(key)

        if not slave_ticket:
            return {
                "ok": False,
                "action": "CLOSE",
                "host_ticket": host_ticket,
                "symbol": target_symbol,
                "error": f"Không tìm thấy lệnh Slave tương ứng với host_ticket #{host_ticket}",
            }

        if self.simulate:
            self._ticket_map.pop(key, None)
            self._save_ticket_map()
            return {
                "ok": True,
                "action": "CLOSE",
                "host_ticket": host_ticket,
                "slave_ticket": slave_ticket,
                "symbol": target_symbol,
                "side": side.upper(),
                "price": 0.0,
                "sl": 0.0,
                "tp": 0.0,
                "error": "",
            }

        if not self.connected and not self.connect():
            return {
                "ok": False,
                "action": "CLOSE",
                "host_ticket": host_ticket,
                "symbol": target_symbol,
                "error": self.last_error or "MT5 chưa kết nối",
            }

        positions = mt5.positions_get(ticket=slave_ticket)
        if not positions:
            self._ticket_map.pop(key, None)
            self._save_ticket_map()
            return {
                "ok": False,
                "action": "CLOSE",
                "host_ticket": host_ticket,
                "slave_ticket": slave_ticket,
                "symbol": target_symbol,
                "error": f"Vị thế Slave #{slave_ticket} không còn mở (có thể đã chạm SL/TP).",
            }

        pos = positions[0]
        tick = mt5.symbol_info_tick(pos.symbol)
        if tick is None:
            return {
                "ok": False,
                "action": "CLOSE",
                "host_ticket": host_ticket,
                "slave_ticket": slave_ticket,
                "symbol": pos.symbol,
                "error": f"Không lấy được giá đóng cho {pos.symbol}",
            }

        close_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY
        close_price = float(tick.bid if close_type == mt5.ORDER_TYPE_SELL else tick.ask)

        last_err = ""
        for filling in self._filling_modes():
            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "position": int(pos.ticket),
                "symbol": str(pos.symbol),
                "volume": float(pos.volume),
                "type": close_type,
                "price": close_price,
                "deviation": int(deviation),
                "magic": int(pos.magic),
                "comment": str(comment)[:31],
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            res = mt5.order_send(request)
            if res is None:
                last_err = f"order_send() trả về None: {mt5.last_error()}"
                continue
            if res.retcode == mt5.TRADE_RETCODE_DONE:
                self._ticket_map.pop(key, None)
                self._save_ticket_map()
                return {
                    "ok": True,
                    "action": "CLOSE",
                    "host_ticket": host_ticket,
                    "slave_ticket": int(pos.ticket),
                    "symbol": str(pos.symbol),
                    "side": "SELL" if close_type == mt5.ORDER_TYPE_SELL else "BUY",
                    "price": float(res.price or close_price),
                    "sl": 0.0,
                    "tp": 0.0,
                    "error": "",
                }
            last_err = f"retcode={res.retcode} ({res.comment})"

        return {
            "ok": False,
            "action": "CLOSE",
            "host_ticket": host_ticket,
            "slave_ticket": slave_ticket,
            "symbol": str(pos.symbol),
            "error": last_err,
        }
