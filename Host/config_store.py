"""Thread-safe JSON config store for Host settings and per-Slave trading config."""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict

DEFAULT_SLAVE_CONFIG: Dict[str, Any] = {
    "name": "",
    "enabled": True,
    "lot": 0.01,
    "sl_mode": "fixed",   # "fixed" | "random"
    "sl_points": 0,       # 0 = no SL (used when sl_mode == "fixed")
    "sl_min_points": 100,
    "sl_max_points": 300,
    "sl_step": 10,        # rounding step in points
    "tp_mode": "fixed",   # "fixed" | "random"
    "tp_points": 0,       # 0 = no TP (used when tp_mode == "fixed")
    "tp_min_points": 100,
    "tp_max_points": 500,
    "tp_step": 10,        # rounding step in points
    "delay_mode": "none", # "none" | "fixed" | "random"
    "delay_fixed_ms": 200,
    "delay_min_ms": 100,
    "delay_max_ms": 800,
    "symbol_suffix": "",  # optional suffix for slave broker (e.g. ".m", "c")
    "deviation": 20,      # max slippage in points
    "comment": "",
}

DEFAULT_HOST_CONFIG: Dict[str, Any] = {
    "host": "0.0.0.0",
    "port": 8000,
    "poll_interval_ms": 150,
    "auth_token": "",
    "dispatch_mode": "all",         # "all" | "random_one" | "random_n"
    "dispatch_random_count": 1,     # used when dispatch_mode == "random_n"
    "slaves": {},
}


def sanitize_slave_config(raw: Dict[str, Any], fallback: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Validate and normalize a slave config dict."""
    base = deepcopy(DEFAULT_SLAVE_CONFIG)
    if fallback:
        base.update(fallback)

    def _to_float(val: Any, default: float, min_val: float = 0.0) -> float:
        try:
            num = float(val)
            return max(min_val, num)
        except (TypeError, ValueError):
            return default

    def _to_int(val: Any, default: int, min_val: int = 0) -> int:
        try:
            num = int(float(val))
            return max(min_val, num)
        except (TypeError, ValueError):
            return default

    if "name" in raw:
        base["name"] = str(raw["name"]).strip()[:64]
    if "enabled" in raw:
        base["enabled"] = bool(raw["enabled"])
    if "lot" in raw:
        base["lot"] = round(_to_float(raw["lot"], base["lot"], 0.01), 4)
    if "sl_mode" in raw:
        mode = str(raw["sl_mode"]).lower().strip()
        if mode in ("fixed", "random"):
            base["sl_mode"] = mode
    if "sl_points" in raw:
        base["sl_points"] = _to_int(raw["sl_points"], base["sl_points"], 0)
    if "sl_min_points" in raw:
        base["sl_min_points"] = _to_int(raw["sl_min_points"], base["sl_min_points"], 0)
    if "sl_max_points" in raw:
        base["sl_max_points"] = _to_int(raw["sl_max_points"], base["sl_max_points"], 0)
    if base["sl_max_points"] < base["sl_min_points"]:
        base["sl_max_points"] = base["sl_min_points"]
    if "sl_step" in raw:
        base["sl_step"] = _to_int(raw["sl_step"], base["sl_step"], 1)

    if "tp_mode" in raw:
        mode = str(raw["tp_mode"]).lower().strip()
        if mode in ("fixed", "random"):
            base["tp_mode"] = mode
    if "tp_points" in raw:
        base["tp_points"] = _to_int(raw["tp_points"], base["tp_points"], 0)
    if "tp_min_points" in raw:
        base["tp_min_points"] = _to_int(raw["tp_min_points"], base["tp_min_points"], 0)
    if "tp_max_points" in raw:
        base["tp_max_points"] = _to_int(raw["tp_max_points"], base["tp_max_points"], 0)
    if base["tp_max_points"] < base["tp_min_points"]:
        base["tp_max_points"] = base["tp_min_points"]
    if "tp_step" in raw:
        base["tp_step"] = _to_int(raw["tp_step"], base["tp_step"], 1)
    if "delay_mode" in raw:
        mode = str(raw["delay_mode"]).lower().strip()
        if mode in ("none", "fixed", "random"):
            base["delay_mode"] = mode
    if "delay_fixed_ms" in raw:
        base["delay_fixed_ms"] = _to_int(raw["delay_fixed_ms"], base["delay_fixed_ms"], 0)
    if "delay_min_ms" in raw:
        base["delay_min_ms"] = _to_int(raw["delay_min_ms"], base["delay_min_ms"], 0)
    if "delay_max_ms" in raw:
        base["delay_max_ms"] = _to_int(raw["delay_max_ms"], base["delay_max_ms"], 0)
    if base["delay_max_ms"] < base["delay_min_ms"]:
        base["delay_max_ms"] = base["delay_min_ms"]
    if "symbol_suffix" in raw:
        base["symbol_suffix"] = str(raw["symbol_suffix"]).strip()[:16]
    if "deviation" in raw:
        base["deviation"] = _to_int(raw["deviation"], base["deviation"], 0)
    if "comment" in raw:
        base["comment"] = str(raw["comment"]).strip()[:31]

    return base


class ConfigStore:
    """Persists host settings and per-slave configs to a JSON file."""

    def __init__(self, path: str | Path = "host_config.json") -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = deepcopy(DEFAULT_HOST_CONFIG)
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                self.save()
                return
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    merged = deepcopy(DEFAULT_HOST_CONFIG)
                    for k in ("host", "port", "poll_interval_ms", "auth_token", "dispatch_mode", "dispatch_random_count"):
                        if k in loaded:
                            merged[k] = loaded[k]
                    slaves = loaded.get("slaves", {})
                    if isinstance(slaves, dict):
                        merged["slaves"] = {
                            str(sid): sanitize_slave_config(cfg)
                            for sid, cfg in slaves.items()
                            if isinstance(cfg, dict)
                        }
                    self._data = merged
            except Exception:
                # Keep defaults if file is corrupted
                self._data = deepcopy(DEFAULT_HOST_CONFIG)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

    def get_host_settings(self) -> Dict[str, Any]:
        with self._lock:
            mode = str(self._data.get("dispatch_mode", "all")).lower()
            if mode not in ("all", "random_one", "random_n"):
                mode = "all"
            try:
                rcnt = max(1, int(self._data.get("dispatch_random_count", 1)))
            except (TypeError, ValueError):
                rcnt = 1
            return {
                "host": self._data.get("host", "0.0.0.0"),
                "port": int(self._data.get("port", 8000)),
                "poll_interval_ms": int(self._data.get("poll_interval_ms", 150)),
                "auth_token": str(self._data.get("auth_token", "")),
                "dispatch_mode": mode,
                "dispatch_random_count": rcnt,
            }

    def update_host_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if "poll_interval_ms" in updates:
                try:
                    self._data["poll_interval_ms"] = max(50, min(5000, int(updates["poll_interval_ms"])))
                except (TypeError, ValueError):
                    pass
            if "auth_token" in updates:
                self._data["auth_token"] = str(updates["auth_token"]).strip()
            if "dispatch_mode" in updates:
                mode = str(updates["dispatch_mode"]).lower().strip()
                if mode in ("all", "random_one", "random_n"):
                    self._data["dispatch_mode"] = mode
            if "dispatch_random_count" in updates:
                try:
                    self._data["dispatch_random_count"] = max(1, int(float(updates["dispatch_random_count"])))
                except (TypeError, ValueError):
                    pass
            self.save()
            return self.get_host_settings()

    def get_slave_config(self, slave_id: str, default_name: str = "") -> Dict[str, Any]:
        with self._lock:
            slaves = self._data.setdefault("slaves", {})
            if slave_id not in slaves:
                cfg = deepcopy(DEFAULT_SLAVE_CONFIG)
                cfg["name"] = default_name or slave_id
                slaves[slave_id] = cfg
                self.save()
            return deepcopy(slaves[slave_id])

    def update_slave_config(self, slave_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            slaves = self._data.setdefault("slaves", {})
            existing = slaves.get(slave_id, deepcopy(DEFAULT_SLAVE_CONFIG))
            new_cfg = sanitize_slave_config(updates, fallback=existing)
            slaves[slave_id] = new_cfg
            self.save()
            return deepcopy(new_cfg)

    def delete_slave_config(self, slave_id: str) -> bool:
        with self._lock:
            slaves = self._data.setdefault("slaves", {})
            if slave_id in slaves:
                del slaves[slave_id]
                self.save()
                return True
            return False

    def get_all_slaves(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return deepcopy(self._data.get("slaves", {}))
