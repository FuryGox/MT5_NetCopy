"""MT5 Host position monitor with automatic fallback to simulation mode."""

from __future__ import annotations

import time
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional, Tuple

try:
    import MetaTrader5 as mt5  # type: ignore
    MT5_AVAILABLE = True
except ImportError:
    mt5 = None
    MT5_AVAILABLE = False


@dataclass
class HostPosition:
    ticket: int
    symbol: str
    side: str          # "BUY" | "SELL"
    volume: float
    price_open: float
    sl: float
    tp: float
    profit: float
    comment: str
    magic: int
    time_msc: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class MT5HostMonitor:
    """Monitors open positions on the Host MT5 terminal and detects OPEN / CLOSE events."""

    def __init__(self, simulate: bool = False) -> None:
        self.simulate = simulate or (not MT5_AVAILABLE)
        self.connected = False
        self.last_error = ""
        self._known_positions: Dict[int, HostPosition] = {}
        self._initialized_snapshot = False
        self._sim_ticket_counter = 100001
        self._sim_positions: Dict[int, HostPosition] = {}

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

    def get_account_info(self) -> Dict[str, Any]:
        if self.simulate:
            return {
                "mode": "SIMULATION",
                "connected": self.connected,
                "login": 999999,
                "server": "Demo-Simulation",
                "currency": "USD",
                "balance": 10000.0,
                "equity": 10000.0,
                "error": self.last_error,
            }

        if not self.connected:
            self.connect()
        if not self.connected:
            return {
                "mode": "LIVE",
                "connected": False,
                "login": None,
                "server": None,
                "currency": "USD",
                "balance": 0.0,
                "equity": 0.0,
                "error": self.last_error,
            }

        try:
            info = mt5.account_info()
            if info is None:
                self.connected = False
                self.last_error = f"account_info() failed: {mt5.last_error()}"
                return {
                    "mode": "LIVE",
                    "connected": False,
                    "login": None,
                    "server": None,
                    "currency": "USD",
                    "balance": 0.0,
                    "equity": 0.0,
                    "error": self.last_error,
                }
            return {
                "mode": "LIVE",
                "connected": True,
                "login": int(info.login),
                "server": str(info.server),
                "currency": str(info.currency),
                "balance": round(float(info.balance), 2),
                "equity": round(float(info.equity), 2),
                "error": "",
            }
        except Exception as exc:
            self.last_error = str(exc)
            return {
                "mode": "LIVE",
                "connected": False,
                "login": None,
                "server": None,
                "currency": "USD",
                "balance": 0.0,
                "equity": 0.0,
                "error": self.last_error,
            }

    def _fetch_positions(self) -> Optional[Dict[int, HostPosition]]:
        if self.simulate:
            return dict(self._sim_positions)

        if not self.connected:
            if not self.connect():
                return None

        raw = mt5.positions_get()
        if raw is None:
            err = mt5.last_error()
            # (1, 'Success') is not an error, just empty sometimes
            if err and err[0] != 1:
                self.last_error = f"positions_get() failed: {err}"
                return None
            return {}

        result: Dict[int, HostPosition] = {}
        for p in raw:
            side = "BUY" if p.type == mt5.POSITION_TYPE_BUY else "SELL"
            result[int(p.ticket)] = HostPosition(
                ticket=int(p.ticket),
                symbol=str(p.symbol),
                side=side,
                volume=float(p.volume),
                price_open=float(p.price_open),
                sl=float(p.sl),
                tp=float(p.tp),
                profit=round(float(p.profit), 2),
                comment=str(p.comment),
                magic=int(p.magic),
                time_msc=int(getattr(p, "time_msc", int(time.time() * 1000))),
            )
        return result

    def poll_events(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Poll current positions and return (events, current_positions_list).
        On the very first snapshot, existing positions are recorded WITHOUT
        broadcasting OPEN events so Slaves don't suddenly open old trades.
        """
        current = self._fetch_positions()
        if current is None:
            return [], [p.to_dict() for p in self._known_positions.values()]

        events: List[Dict[str, Any]] = []

        if not self._initialized_snapshot:
            self._known_positions = current
            self._initialized_snapshot = True
            return events, [p.to_dict() for p in self._known_positions.values()]

        # Newly opened positions
        for ticket, pos in current.items():
            if ticket not in self._known_positions:
                events.append({
                    "action": "OPEN",
                    "host_ticket": pos.ticket,
                    "symbol": pos.symbol,
                    "side": pos.side,
                    "host_volume": pos.volume,
                    "host_price": pos.price_open,
                    "timestamp_ms": int(time.time() * 1000),
                })

        # Closed positions
        for ticket, old_pos in self._known_positions.items():
            if ticket not in current:
                events.append({
                    "action": "CLOSE",
                    "host_ticket": old_pos.ticket,
                    "symbol": old_pos.symbol,
                    "side": old_pos.side,
                    "host_volume": old_pos.volume,
                    "timestamp_ms": int(time.time() * 1000),
                })

        self._known_positions = current
        return events, [p.to_dict() for p in self._known_positions.values()]

    def sim_open_position(self, symbol: str = "EURUSD", side: str = "BUY", volume: float = 0.01) -> HostPosition:
        """Create a simulated position (useful for testing in Simulation mode)."""
        ticket = self._sim_ticket_counter
        self._sim_ticket_counter += 1
        pos = HostPosition(
            ticket=ticket,
            symbol=symbol.upper(),
            side=side.upper(),
            volume=round(float(volume), 2),
            price_open=1.08500 if "EUR" in symbol.upper() else 2350.00,
            sl=0.0,
            tp=0.0,
            profit=0.0,
            comment="SIM-TEST",
            magic=0,
            time_msc=int(time.time() * 1000),
        )
        self._sim_positions[ticket] = pos
        return pos

    def sim_close_position(self, ticket: int) -> Optional[HostPosition]:
        return self._sim_positions.pop(int(ticket), None)
