"""Preferenze utente locali (dinamiche, per-macchina)."""

from __future__ import annotations

import json
import math
from pathlib import Path
import tempfile
from typing import Any

from .drivers import _app_data_dir


def _prefs_path() -> Path:
    return _app_data_dir() / "prefs.json"


def load_prefs() -> dict[str, Any]:
    try:
        data = json.loads(_prefs_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_prefs(updates: dict[str, Any]) -> None:
    temporary: Path | None = None
    try:
        data = load_prefs()
        data.update(updates)
        path = _prefs_path()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as fh:
            temporary = Path(fh.name)
            json.dump(data, fh, indent=2, allow_nan=False)
        temporary.replace(path)
    except (OSError, ValueError, TypeError):
        # Preferences are optional; a read-only or unavailable disk must not block the GUI.
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def get_device_id_pref(default: int = 0) -> int:
    """0 = ascolta qualsiasi PowerMeter (universale)."""
    raw = load_prefs().get("device_id", default)
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        return default


def set_device_id_pref(device_id: int) -> None:
    save_prefs({"device_id": int(device_id)})


def get_test_mode_pref(default: str = "single") -> str:
    """Modalità di test: 'single' (Picco singolo) o 'multi' (Picco multiplo)."""
    val = str(load_prefs().get("test_mode", default)).lower()
    return val if val in ("single", "multi") else default


def set_test_mode_pref(mode: str) -> None:
    val = "multi" if mode == "multi" else "single"
    save_prefs({"test_mode": val})


def get_athlete_weight_pref(default: float = 75.0) -> float:
    """Peso atleta in kg per il calcolo di W/kg (default: 75.0 kg)."""
    raw = load_prefs().get("athlete_weight", default)
    try:
        val = float(raw)
        return val if math.isfinite(val) and val > 0 else default
    except (TypeError, ValueError, OverflowError):
        return default


def set_athlete_weight_pref(weight: float) -> None:
    try:
        val = round(float(weight), 1)
        if math.isfinite(val) and val > 0:
            save_prefs({"athlete_weight": val})
    except (TypeError, ValueError, OverflowError):
        pass


def get_tabata_prefs() -> tuple[bool, int, int, int]:
    """Restituisce (enabled, work_s, rest_s, rounds) per il timer Tabata."""
    p = load_prefs()
    enabled = bool(p.get("tabata_enabled", True))
    try:
        work_s = max(1, int(p.get("tabata_work_s", 6)))
    except (TypeError, ValueError, OverflowError):
        work_s = 6
    try:
        rest_s = max(1, int(p.get("tabata_rest_s", 24)))
    except (TypeError, ValueError, OverflowError):
        rest_s = 24
    try:
        rounds = max(1, int(p.get("tabata_rounds", 7)))
    except (TypeError, ValueError, OverflowError):
        rounds = 7
    return enabled, work_s, rest_s, rounds


def set_tabata_prefs(enabled: bool, work_s: int, rest_s: int, rounds: int) -> None:
    save_prefs({
        "tabata_enabled": bool(enabled),
        "tabata_work_s": max(1, int(work_s)),
        "tabata_rest_s": max(1, int(rest_s)),
        "tabata_rounds": max(1, int(rounds)),
    })
