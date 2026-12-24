"""Sessione ANT+ avviabile/stoppabile (per la GUI)."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from openant.devices import ANTPLUS_NETWORK_KEY
from openant.devices.common import DeviceType
from openant.devices.power_meter import PowerMeter
from openant.easy.channel import Channel
from openant.easy.node import Node

from .recorder import (
    DEFAULT_POWER_PERIOD,
    INTERESTING_DEVICE_TYPES,
    SessionRecorder,
    _decode_payload,
    _device_type_name,
    make_row,
    row_has_metrics,
)


class LiveSession:
    """
    Prepara le radio prima del via, poi abilita la cattura su richiesta.
    thread-safe verso la UI tramite on_row.
    """

    def __init__(
        self,
        device_id: int = 0,
        mode: str = "scan",
        on_row: Callable[[dict[str, Any]], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_device: Callable[[int, str], None] | None = None,
        use_ble: bool = False,
        ble_address: str | None = None,
    ):
        self.device_id = device_id  # 0 = qualsiasi PowerMeter
        self.mode = mode
        self.on_row = on_row
        self.on_status = on_status
        self.on_device = on_device
        self.use_ble = use_ble
        self.ble_address = ble_address
        self.rows: list[dict[str, Any]] = []
        self.found_device_id: int | None = None
        self.capturing = False
        self._ready = False
        self._node: Node | None = None
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._lifecycle = threading.RLock()
        self._stop_requested = threading.Event()
        self._started_at = time.time()
        self._use_paired = mode == "paired"
        self._meter: PowerMeter | None = None
        self._error: str | None = None
        self._ble = None
        self._last_ant_key: tuple[Any, ...] | None = None
        self._recent_emitted: list[dict[str, Any]] = []
        self._last_signal: float | None = None

    @property
    def signal_age(self) -> float:
        with self._lock:
            return float("inf") if self._last_signal is None else time.monotonic() - self._last_signal

    def _notify_device(self, device_id: int, device_type: int | None) -> None:
        if self.found_device_id is None:
            self.found_device_id = device_id
            if self.on_device:
                self.on_device(device_id, _device_type_name(device_type))

    def _status(self, msg: str) -> None:
        if self.on_status:
            self.on_status(msg)

    def _mark_signal(self) -> None:
        with self._lock:
            self._last_signal = time.monotonic()

    def _emit_row(self, row: dict[str, Any], *, origin: float | None = None) -> None:
        if not row_has_metrics(row):
            return

        with self._lock:
            self._last_signal = time.monotonic()
            if origin is not None and origin != self._started_at:
                return
            if not self.capturing or row.get("elapsed_s", 0) < 0:
                return
            # 1) Dedup solo ritrasmissioni ANT identiche (stesso event_count + raw).
            if row.get("source", "ant+") == "ant+":
                key = (
                    row.get("device_id"),
                    row.get("page"),
                    row.get("event_count"),
                    row.get("raw_bytes_hex"),
                )
                if key == self._last_ant_key:
                    return
                self._last_ant_key = key

            # 2) Dedup cross-source ANT+ <-> BLE e rate-limit zeri ravvicinati
            t_curr = row.get("elapsed_s")
            p_curr = row.get("instantaneous_power_w")
            c_curr = row.get("cadence_rpm")
            src_curr = row.get("source", "ant+")

            if t_curr is not None:
                for prev in reversed(self._recent_emitted):
                    t_prev = prev.get("elapsed_s")
                    if t_prev is None:
                        continue
                    dt = abs(t_curr - t_prev)
                    if dt > 0.45 or row.get("device_id") != prev.get("device_id"):
                        continue
                    p_prev = prev.get("instantaneous_power_w")
                    c_prev = prev.get("cadence_rpm")
                    src_prev = prev.get("source", "ant+")

                    if src_curr != src_prev:
                        # Duplicato cross-source: stessa potenza registrata da entrambe le radio entro 0.45s
                        if p_curr is not None and p_curr > 0 and p_curr == p_prev:
                            c1 = c_curr if c_curr is not None else 0
                            c2 = c_prev if c_prev is not None else 0
                            if abs(c1 - c2) <= 2 or c1 == 0 or c2 == 0:
                                # Fondi eventuali metriche mancanti nel record precedente
                                if prev.get("torque_nm") is None and row.get("torque_nm") is not None:
                                    prev["torque_nm"] = row["torque_nm"]
                                    prev["angular_velocity_rad_s"] = row.get("angular_velocity_rad_s")
                                if (prev.get("left_power_w") is None or prev.get("right_power_w") is None) and (
                                    row.get("left_power_w") is not None and row.get("right_power_w") is not None
                                ):
                                    prev["left_power_w"] = row["left_power_w"]
                                    prev["right_power_w"] = row["right_power_w"]
                                return
                        # Zeri a riposo duplicati tra radio entro 0.22s
                        if p_curr == 0 and p_prev == 0 and dt < 0.22:
                            return
                    else:
                        # Stessa fonte: zeri duplicati troppo ravvicinati (< 0.22s)
                        if p_curr == 0 and p_prev == 0 and dt < 0.22:
                            return

            if not self.capturing:
                return

            self._recent_emitted.append(row)
            if len(self._recent_emitted) > 16:
                self._recent_emitted.pop(0)

            self.rows.append(row)

        if self.on_row:
            self.on_row(row)

    def _start_ble(self) -> None:
        if not self.use_ble:
            return
        from .ble_wattbike import BleWattbikeSession, bleak_available

        if not bleak_available():
            self._status("Bluetooth: installa bleak (pip install bleak)")
            return
        ble = BleWattbikeSession(
            address=self.ble_address,
            device_id=self.device_id,
            on_row=self._emit_row,
            on_status=self._status,
            on_signal=self._mark_signal,
        )
        self._ble = ble
        ble.start()
        if ble.resolved_device_id and self.found_device_id is None:
            self._notify_device(ble.resolved_device_id, None)

    @staticmethod
    def _release_ant_usb(*, reset_device: bool = False) -> None:
        """Rilascia (ed eventualmente resetta) le risorse USB della chiavetta ANT+ (0x0FCF)."""
        try:
            import usb.core
            import usb.util

            devs = usb.core.find(find_all=True, idVendor=0x0FCF)
            for dev in devs:
                try:
                    usb.util.dispose_resources(dev)
                except Exception:
                    pass
                if reset_device:
                    try:
                        dev.reset()
                    except Exception:
                        pass
        except Exception:
            pass

    def open_stick(self) -> None:
        """Inizializza ANT+ (+ BLE opzionale). Blocca finché pronto o errore."""
        with self._lifecycle:
            if self.is_ready:
                return
            if self._node is not None or self._ble is not None:
                self._stop_radios()
            self._stop_requested.clear()
            self.found_device_id = None
            with self._lock:
                self._last_signal = None
            self._error = None
            try:
                self._open_radios()
            except BaseException as exc:
                self._error = str(exc) or type(exc).__name__
                self._stop_radios()
                raise

    def _open_radios(self) -> None:
        ant_ok = False
        try:
            if self.mode == "scan":
                for attempt in range(2):
                    try:
                        self._open_rx_scan()
                        ant_ok = True
                        break
                    except Exception as exc:
                        err_msg = str(exc) or type(exc).__name__
                        SessionRecorder._safe_stop(self._node)
                        self._node = None
                        if attempt == 0:
                            self._status(f"RX-scan fallito ({err_msg}), reset USB ANT+ e riprovo...")
                            self._release_ant_usb(reset_device=True)
                            time.sleep(0.6)
                        else:
                            self._status(f"RX-scan fallito ({err_msg}), provo paired...")
                            time.sleep(0.4)
            if not ant_ok:
                self._open_paired()
                ant_ok = True
        except Exception as exc:
            err_msg = str(exc) or type(exc).__name__
            self._error = err_msg
            SessionRecorder._safe_stop(self._node)
            self._node = None
            if not self.use_ble:
                raise
            self._status(f"ANT+ non disponibile ({err_msg}); provo solo Bluetooth...")

        try:
            self._start_ble()
        except Exception as exc:
            if ant_ok:
                self._status(f"Bluetooth non avviato: {exc}")
            else:
                self._error = str(exc)
                raise

        if self._stop_requested.is_set():
            raise RuntimeError("Avvio annullato")
        if (ant_ok and self._ant_alive()) or (self._ble and self._ble.connected):
            self._error = None
            self._ready = True
        else:
            raise RuntimeError(self._error or "Né ANT+ né Bluetooth disponibili")

    def _open_rx_scan(self) -> None:
        self._status("Apertura chiavetta ANT+ (RX-scan)...")
        node = Node()
        self._node = node
        node.set_network_key(0x00, ANTPLUS_NETWORK_KEY)
        seen_keys: set[tuple[int, int]] = set()

        channel = node.new_channel(Channel.Type.BIDIRECTIONAL_RECEIVE, 0x00, 0x01)
        channel.set_id(
            self.device_id if self.device_id else 0,
            DeviceType.PowerMeter.value,
            0,
        )
        channel.enable_extended_messages(1)
        channel.set_period(DEFAULT_POWER_PERIOD)
        channel.set_rf_freq(57)
        channel.set_search_timeout(0xFF)

        def on_data(data) -> None:
            device_id = self.device_id or 0
            device_type: int | None = DeviceType.PowerMeter.value
            if len(data) < 8:
                return
            if len(data) > 8:
                if len(data) < 13 or not data[8] & 0x80:
                    return
                device_id = data[9] + (data[10] << 8)
                device_type = data[11] & 0x7F
                if device_type not in INTERESTING_DEVICE_TYPES:
                    return
                if (
                    self.device_id
                    and device_type == DeviceType.PowerMeter.value
                    and device_id != self.device_id
                ):
                    return
            key = (device_id, device_type if device_type is not None else -1)
            if key not in seen_keys:
                seen_keys.add(key)
                self._status(
                    f"Segnale: device_id={device_id} ({_device_type_name(device_type)})"
                )
            self._notify_device(device_id, device_type)
            origin = self._started_at
            row = make_row(
                device_id=device_id,
                raw=data,
                started_at=origin,
                device_type=device_type,
            )
            self._emit_row(row, origin=origin)

        channel.on_broadcast_data = on_data
        channel.on_burst_data = on_data
        channel.on_acknowledge_data = on_data
        channel.open_rx_scan_mode()
        self._use_paired = False
        self._start_node_thread(node)
        self._status("Chiavetta pronta (RX-scan)")

    def _open_paired(self) -> None:
        self._status("Apertura chiavetta ANT+ (paired)...")
        node = Node()
        self._node = node
        node.set_network_key(0x00, ANTPLUS_NETWORK_KEY)
        meter = PowerMeter(node, device_id=self.device_id)
        self._meter = meter

        def on_found() -> None:
            self._notify_device(int(meter.device_id), DeviceType.PowerMeter.value)
            self._status(f"Connesso device_id={meter.device_id}")

        original_on_data = meter.on_data

        def on_data_with_raw(data) -> None:
            original_on_data(data)
            decoded = _decode_payload(data, device_type=DeviceType.PowerMeter.value)
            if decoded["page"] == 0x10:
                avg = meter.data["power"].average_power
                if avg:
                    decoded["average_power_w"] = avg
            origin = self._started_at
            row = make_row(
                device_id=meter.device_id,
                raw=data,
                started_at=origin,
                decoded=decoded,
                device_type=DeviceType.PowerMeter.value,
            )
            self._emit_row(row, origin=origin)

        meter.on_found = on_found
        meter.on_data = on_data_with_raw
        self._use_paired = True
        self._start_node_thread(node)
        self._status("Chiavetta pronta (paired)")

    def _start_node_thread(self, node: Node) -> None:
        def run() -> None:
            try:
                node.start()
            except Exception as exc:
                self._error = str(exc) or type(exc).__name__
            finally:
                if not self._stop_requested.is_set():
                    self._error = self._error or "ANT+ disconnesso"
                    self._status(self._error)

        self._worker = threading.Thread(target=run, daemon=True, name="ant-live")
        self._worker.start()

    def begin_capture(self) -> float:
        """Abilita la cattura e restituisce l'origine monotona per il timer."""
        with self._lifecycle:
            if not self.is_ready:
                raise RuntimeError(self.last_error or "Radio non pronta")
            with self._lock:
                self.rows = []
                self._last_ant_key = None
                self._recent_emitted.clear()
                self._started_at = time.time()
                started_mono = time.monotonic()
                if self._ble is not None:
                    self._ble.begin_capture(self._started_at)
                self.capturing = True
            self._status("Registrazione in corso...")
            return started_mono

    def snapshot_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self.rows]

    def stop(self) -> list[dict[str, Any]]:
        """Ferma ANT+/BLE e restituisce le righe catturate."""
        self._stop_requested.set()
        with self._lifecycle:
            with self._lock:
                self.capturing = False
                rows = list(self.rows)
            self._status("Arresto...")
            self._stop_radios()
            self._status("Fermato")
            return rows

    def _stop_radios(self) -> None:
        self._ready = False
        self._stop_requested.set()
        with self._lock:
            self.capturing = False
        error = None
        if self._ble is not None:
            try:
                self._ble.stop()
                self._ble = None
            except Exception as exc:
                error = exc
        SessionRecorder._safe_stop(self._node)
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=2.0)
        if self._ant_alive():
            error = error or RuntimeError("Timeout arresto ANT+")
        else:
            self._worker = None
            self._node = None
            self._meter = None
        if error:
            self._error = str(error)
            raise error

    def _ant_alive(self) -> bool:
        return bool(self._worker and self._worker.is_alive())

    @property
    def is_ready(self) -> bool:
        return self._ready and not self._stop_requested.is_set() and (
            self._ant_alive() or bool(self._ble and self._ble.connected)
        )

    @property
    def last_error(self) -> str | None:
        return self._error
