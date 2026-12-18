"""CLI / GUI: scan / record / demo / gui → Excel."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from .demo import generate_demo_rows
from .excel_export import write_csv, write_xlsx
from .recorder import SessionRecorder, scan_power_meters, timing_stats


def _default_output(prefix: str = "wattbike") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path(f"{prefix}_{stamp}.xlsx")


def cmd_scan(args: argparse.Namespace) -> int:
    devices = scan_power_meters(timeout_s=args.timeout)
    if not devices:
        print(
            "Nessun PowerMeter trovato.\n"
            "- Accendi la Wattbike e pedala leggermente\n"
            "- Verifica che la chiavetta ANT+ sia inserita\n"
            "- Su Linux: sudo python -m openant.udev_rules  (poi ristacca la chiavetta)\n"
            "- Su Windows: driver libusb-win32 via Zadig (VID 0FCF)"
        )
        return 1
    print(f"\nTrovati {len(devices)} dispositivo/i. Usa --device-id <id> con 'record'.")
    return 0


def cmd_ble_scan(args: argparse.Namespace) -> int:
    from .ble_wattbike import bleak_available, discover_wattbikes_sync

    if not bleak_available():
        print("Installa bleak: pip install bleak")
        return 2
    devices = discover_wattbikes_sync(timeout_s=args.timeout)
    if not devices:
        print("Nessuna Wattbike BLE trovata. Accendi il monitor e riprova.")
        return 1
    for d in devices:
        ant = f" ant_id={d.ant_device_id}" if d.ant_device_id else ""
        print(f"{d.name}  addr={d.address}  rssi={d.rssi}{ant}")
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    out = Path(args.output) if args.output else _default_output("wattbike")
    dedupe = args.unique_events
    use_ble = bool(getattr(args, "ble", False))

    if use_ble:
        from .live_session import LiveSession

        rows: list = []
        session = LiveSession(
            device_id=args.device_id,
            mode=args.mode,
            use_ble=True,
            on_row=None if args.quiet else (lambda r: print(
                f"[{r.get('source','?'):4}] {r.get('instantaneous_power_w')} W  "
                f"cad={r.get('cadence_rpm')}"
            )),
            on_status=None if args.quiet else print,
        )
        try:
            session.open_stick()
            session.begin_capture()
            t_end = None if args.duration is None else time.monotonic() + args.duration
            while t_end is None or time.monotonic() < t_end:
                if not session.is_ready:
                    print(f"Radio disconnesse: {session.last_error or 'segnale perso'}", file=sys.stderr)
                    break
                time.sleep(0.25 if t_end is None else min(0.25, max(0, t_end - time.monotonic())))
        except KeyboardInterrupt:
            print("\nStop.")
        except Exception as exc:
            print(f"Errore ANT+/BLE: {exc}", file=sys.stderr)
            return 2
        finally:
            rows = session.stop()
        if dedupe:
            # I contatori a 8 bit ripartono da zero: deduplica solo eventi consecutivi per stream.
            last_events = {}
            unique = []
            for row in rows:
                key = (row.get("source"), row.get("device_id"), row.get("page"))
                event = row.get("event_count")
                if row.get("source") != "ble" and event is not None and last_events.get(key) == event:
                    continue
                last_events[key] = event
                unique.append(row)
            rows = unique
        found_id = session.found_device_id
        source_label = "Wattbike ANT+ + Bluetooth LE (CPS)"
    else:
        recorder = SessionRecorder(
            device_id=args.device_id,
            mode=args.mode,
            quiet=args.quiet,
            dedupe_events=dedupe,
        )
        try:
            rows = recorder.run(duration_s=args.duration)
        except Exception as exc:
            print(f"Errore ANT+/USB: {exc}", file=sys.stderr)
            print(
                "Controlla chiavetta (scollega/ricollega), chiudi Zwift/altri app ANT, "
                "e riprova. Su macOS a volte serve ristaccare dopo un timeout.",
                file=sys.stderr,
            )
            return 2
        found_id = recorder.found_device_id
        source_label = "Wattbike ANT+ Bicycle Power (openant)"

    if not rows:
        print("Nessun pacchetto ricevuto: file non creato.")
        return 1

    stats = timing_stats(rows)
    meta = {
        "mode": f"live/{args.mode}" + ("+ble" if use_ble else ""),
        "requested_device_id": args.device_id,
        "found_device_id": found_id,
        "duration_s_requested": args.duration,
        "source": source_label,
        "timing_stats_json": json.dumps(stats, ensure_ascii=False),
        "power_hz": (stats.get("standard_power") or {}).get("hz"),
        "power_median_dt_s": (stats.get("standard_power") or {}).get("median_dt_s"),
    }
    write_xlsx(out, rows, meta=meta)
    print(f"Salvate {len(rows)} righe → {out.resolve()}")
    if args.csv:
        csv_path = out.with_suffix(".csv")
        write_csv(csv_path, rows)
        print(f"CSV → {csv_path.resolve()}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    out = Path(args.output) if args.output else _default_output("wattbike_demo")
    rows = generate_demo_rows(seconds=args.duration, hz=args.hz, device_id=args.device_id)
    meta = {
        "mode": "demo",
        "device_id": args.device_id,
        "duration_s": args.duration,
        "hz": args.hz,
        "source": "dati simulati (nessuna chiavetta)",
    }
    write_xlsx(out, rows, meta=meta)
    print(f"Demo: {len(rows)} righe → {out.resolve()}")
    if args.csv:
        csv_path = out.with_suffix(".csv")
        write_csv(csv_path, rows)
        print(f"CSV → {csv_path.resolve()}")
    return 0


def cmd_gui(_args: argparse.Namespace) -> int:
    from .gui import run_gui

    return run_gui()


def cmd_diagnose(args: argparse.Namespace) -> int:
    """Diagnostica chiavetta ANT+ (e scrive JSON per verifica remota)."""
    from .drivers import (
        _app_data_dir,
        diagnose,
        list_ant_pnp_devices,
        list_ant_sticks,
    )

    st = diagnose()
    pnp = []
    try:
        pnp = [
            {
                "friendly_name": d.friendly_name,
                "status": d.status,
                "problem": d.problem,
                "hardware_id": d.hardware_id,
                "instance_id": d.instance_id,
            }
            for d in list_ant_pnp_devices()
        ]
    except Exception as exc:
        pnp = [{"error": str(exc)}]
    sticks = []
    try:
        sticks = [{"vid": f"{v:04X}", "pid": f"{p:04X}"} for v, p in list_ant_sticks()]
    except Exception as exc:
        sticks = [{"error": str(exc)}]

    payload = {
        "version": __version__,
        "ok": st.ok,
        "stick_present": st.stick_present,
        "stick_accessible": st.stick_accessible,
        "backend_ready": st.backend_ready,
        "can_auto_install": st.can_auto_install,
        "detail": st.detail,
        "pyusb_sticks": sticks,
        "pnp_devices": pnp,
    }
    out = Path(args.output) if getattr(args, "output", None) else (_app_data_dir() / "diagnose.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"Scritto: {out.resolve()}")
    # 0 = chiavetta usabile dal programma; 1 = presente ma non accessibile; 2 = assente
    if st.stick_accessible:
        return 0
    if st.stick_present:
        return 1
    return 2


def cmd_setup_drivers(args: argparse.Namespace) -> int:
    from .drivers import diagnose, ensure_drivers, prepare_plug_and_play

    quiet = bool(getattr(args, "quiet", False))

    def log(msg: str) -> None:
        if not quiet:
            print(msg)

    st = prepare_plug_and_play(on_status=log)
    log(st.detail)
    if st.ok or st.backend_ready or st.accessible:
        return 0
    st2 = ensure_drivers(on_status=log)
    log(st2.detail)
    return 0 if (st2.ok or st2.backend_ready or st2.accessible) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wattbike-logger",
        description="Legge i dati ANT+ raw dalla Wattbike Pro/Trainer e li salva in Excel.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=False)

    p_gui = sub.add_parser("gui", help="Interfaccia grafica (default)")
    p_gui.set_defaults(func=cmd_gui)

    p_drv = sub.add_parser("setup-drivers", help="Controlla/installa driver ANT+ per questo OS")
    p_drv.add_argument("--quiet", action="store_true", help="Meno output")
    p_drv.set_defaults(func=cmd_setup_drivers)
    p_diag = sub.add_parser("diagnose", help="Diagnostica chiavetta ANT+ (JSON + file)")
    p_diag.add_argument(
        "--output", "-o", type=str, default=None, help="Percorso diagnose.json"
    )
    p_diag.set_defaults(func=cmd_diagnose)
    p_scan = sub.add_parser("scan", help="Cerca la Wattbike (PowerMeter ANT+)")
    p_scan.add_argument("--timeout", type=float, default=20.0, help="Secondi di scansione")
    p_scan.set_defaults(func=cmd_scan)

    p_ble = sub.add_parser("ble-scan", help="Cerca la Wattbike via Bluetooth LE")
    p_ble.add_argument("--timeout", type=float, default=10.0, help="Secondi di scansione BLE")
    p_ble.set_defaults(func=cmd_ble_scan)

    p_rec = sub.add_parser("record", help="Registra sessione live → Excel (CLI)")
    p_rec.add_argument(
        "--device-id",
        "-i",
        type=int,
        default=0,
        help="ID PowerMeter ANT+ (0 = auto: qualsiasi, universale)",
    )
    p_rec.add_argument("--output", "-o", type=str, default=None, help="File .xlsx di output")
    p_rec.add_argument(
        "--duration",
        "-d",
        type=float,
        default=None,
        help="Secondi di registrazione (default: finché non premi Ctrl+C)",
    )
    p_rec.add_argument(
        "--mode",
        choices=("scan", "paired"),
        default="scan",
        help="scan=RX continuo al 100%% (default, più pacchetti); paired=canale classico",
    )
    p_rec.add_argument(
        "--unique-events",
        action="store_true",
        help="Salva solo quando cambia event_count (meno righe, solo watt 'nuovi')",
    )
    p_rec.add_argument("--quiet", action="store_true", help="Meno output a schermo")
    p_rec.add_argument("--csv", action="store_true", help="Scrive anche un .csv accanto all'xlsx")
    p_rec.add_argument(
        "--ble",
        action="store_true",
        help="Registra anche Bluetooth LE (CPS) in parallelo all'ANT+",
    )
    p_rec.set_defaults(func=cmd_record)

    p_demo = sub.add_parser("demo", help="Genera Excel di prova senza hardware")
    p_demo.add_argument("--output", "-o", type=str, default=None, help="File .xlsx di output")
    p_demo.add_argument("--duration", "-d", type=float, default=30.0, help="Secondi simulati")
    p_demo.add_argument("--hz", type=float, default=4.0, help="Frequenza pacchetti simulati")
    p_demo.add_argument("--device-id", "-i", type=int, default=9999)
    p_demo.add_argument("--csv", action="store_true", help="Scrive anche un .csv")
    p_demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    # Nessun argomento → GUI (anche se frozen)
    if not argv_list:
        from .gui import run_gui

        return run_gui()

    # Frozen: permetti setup-drivers / scan / … da riga di comando
    parser = build_parser()
    args = parser.parse_args(argv_list)
    for name in ("duration", "timeout", "hz"):
        value = getattr(args, name, None)
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(f"--{name} deve essere un numero finito positivo")
    if not 0 <= getattr(args, "device_id", 0) <= 65535:
        parser.error("--device-id deve essere compreso tra 0 e 65535")
    if not getattr(args, "command", None):
        from .gui import run_gui

        return run_gui()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nInterrotto.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Errore: {str(exc) or type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
