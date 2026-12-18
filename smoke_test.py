#!/usr/bin/env python3
"""Smoke test senza hardware ANT+."""

from __future__ import annotations

import tempfile
from pathlib import Path

from wattbike_logger import __version__
from wattbike_logger.demo import generate_demo_rows
from wattbike_logger.excel_export import COLUMNS, write_csv, write_xlsx
from wattbike_logger.ble_wattbike import enrich_kinematics, parse_cycling_power_measurement
from wattbike_logger.recorder import _decode_payload, timing_stats
from wattbike_logger.updater import is_newer


def main() -> None:
    assert __version__
    rows = generate_demo_rows(seconds=2, hz=4)
    assert len(rows) == 8
    assert all(c in rows[0] for c in COLUMNS)
    assert rows[0]["page"] == 0x10
    assert rows[0]["event_count"] == 1
    assert rows[0]["device_type"] == 11
    assert "10 " in rows[0]["raw_bytes_hex"]

    raw = bytes([0x10, 0x02, 0xB9, 0x25, 0x1C, 0x00, 0x22, 0x00])
    d = _decode_payload(raw)
    assert d["instantaneous_power_w"] == 34
    assert d["cadence_rpm"] == 37
    assert d["left_power_w"] == 15 and d["right_power_w"] == 19
    # Verifica calcolo matematico della coppia per ANT+
    assert d["torque_nm"] == 8.775
    assert d["angular_velocity_rad_s"] == 3.8746

    # Test analisi picco singolo e multiplo
    from wattbike_logger.analysis import analyze_session, deduplicate_session_rows
    demo_sprint = [
        {"elapsed_s": 0.0, "source": "ant+", "instantaneous_power_w": 0, "cadence_rpm": 0},
        {"elapsed_s": 1.0, "source": "ant+", "instantaneous_power_w": 200, "cadence_rpm": 80},
        {"elapsed_s": 2.0, "source": "ant+", "instantaneous_power_w": 500, "cadence_rpm": 100},
        {"elapsed_s": 2.02, "source": "ble", "instantaneous_power_w": 500, "cadence_rpm": 100},  # duplicato BLE
        {"elapsed_s": 3.0, "source": "ant+", "instantaneous_power_w": 300, "cadence_rpm": 90},
        {"elapsed_s": 4.0, "source": "ant+", "instantaneous_power_w": 0, "cadence_rpm": 0},
        {"elapsed_s": 5.0, "source": "ant+", "instantaneous_power_w": 0, "cadence_rpm": 0},
        {"elapsed_s": 6.0, "source": "ant+", "instantaneous_power_w": 400, "cadence_rpm": 95},
        {"elapsed_s": 7.0, "source": "ant+", "instantaneous_power_w": 0, "cadence_rpm": 0},
    ]
    clean_demo = deduplicate_session_rows(demo_sprint)
    assert len(clean_demo) == len(demo_sprint) - 1  # 1 duplicato scartato

    sp = analyze_session(clean_demo, mode="single", athlete_weight_kg=50.0)
    assert sp.peak is not None
    assert sp.peak.power_peak == 500
    assert sp.peak.t_peak == 2.0
    assert sp.peak.t0 < sp.peak.t_peak
    assert sp.peak.t_app > 0
    assert sp.peak.cadence_at_peak == 100
    assert sp.athlete_weight_kg == 50.0
    assert sp.watts_per_kg == 10.0  # 500 / 50.0

    mp = analyze_session(clean_demo, mode="multi", athlete_weight_kg=75.0)
    assert mp.total_peaks == 2
    assert mp.max_power_peak == 500
    assert mp.average_power_peak == 450.0
    assert mp.power_ratio_pct == 90.0
    assert mp.average_decay_power_pct == 10.0
    assert mp.athlete_weight_kg == 75.0
    assert mp.watts_per_kg == 6.0  # 450.0 / 75.0
    assert mp.peaks[0].power_peak == 500 and mp.peaks[0].decay_power_w == 0.0
    assert mp.peaks[1].power_peak == 400 and mp.peaks[1].decay_power_w == 100.0
    assert mp.peaks[1].decay_power_pct == 20.0

    # Test multi-picco SENZA zeri (separazione tramite valle di recupero)
    no_zero_sprints = [
        {"elapsed_s": 0.0, "source": "ant+", "instantaneous_power_w": 100, "cadence_rpm": 70},
        {"elapsed_s": 1.0, "source": "ant+", "instantaneous_power_w": 1200, "cadence_rpm": 130},
        {"elapsed_s": 2.0, "source": "ant+", "instantaneous_power_w": 200, "cadence_rpm": 80},
        {"elapsed_s": 3.0, "source": "ant+", "instantaneous_power_w": 1050, "cadence_rpm": 125},
        {"elapsed_s": 4.0, "source": "ant+", "instantaneous_power_w": 150, "cadence_rpm": 75},
    ]
    mp_nz = analyze_session(no_zero_sprints, mode="multi", athlete_weight_kg=75.0)
    assert mp_nz.total_peaks == 2
    assert mp_nz.peaks[0].power_peak == 1200
    assert mp_nz.peaks[1].power_peak == 1050

    # Test multi-picco con intervalli Tabata
    mp_tab = analyze_session(
        no_zero_sprints,
        mode="multi",
        athlete_weight_kg=75.0,
        tabata_intervals=[(0.0, 1.5), (2.5, 4.0)],
    )
    assert mp_tab.total_peaks == 2
    assert mp_tab.peaks[0].power_peak == 1200
    assert mp_tab.peaks[1].power_peak == 1050

    # Un campione esattamente sul confine appartiene solo al round successivo.
    boundary = [
        {"elapsed_s": t, "source": "ant+", "instantaneous_power_w": p}
        for t, p in [(0, 100), (1, 200), (2, 900), (3, 400), (4, 1500)]
    ]
    intervals = [(0.0, 2.0), (2.0, 4.0)]
    tab = analyze_session(boundary, mode="multi", tabata_intervals=intervals)
    assert [pk.power_peak for pk in tab.peaks] == [200, 900]

    # Il contatore ANT a 8 bit riparte da zero senza perdere gli eventi validi.
    from wattbike_logger.recorder import filter_metric_rows
    events = [
        {"source": "ant+", "device_id": 1, "page": 0x10,
         "event_count": i % 256, "instantaneous_power_w": 100}
        for i in range(600)
    ]
    assert len(filter_metric_rows([r for event in events for r in (event, event)])) == 600

    # BLE CPS Wattbike (da sessione reale): stessi campi ANT-like
    ble = parse_cycling_power_measurement(bytes.fromhex("094f560059720a520018006e000b0300"))
    assert ble["instantaneous_power_w"] == 86
    assert ble["average_power_w"] == 86
    assert ble["left_power_w"] == 38 and ble["right_power_w"] == 48  # 44.5% → L (allineato ANT)
    enrich_kinematics(ble, 75.0)
    assert ble["cadence_rpm"] == 75
    assert ble["torque_nm"] is not None and ble["angular_velocity_rad_s"] is not None
    zero = parse_cycling_power_measurement(bytes.fromhex("094f0000000000000000000000000000"))
    assert zero["instantaneous_power_w"] == 0
    enrich_kinematics(zero, 0.0)
    assert zero["cadence_rpm"] == 0 and zero["left_power_w"] == 0 and zero["right_power_w"] == 0

    stats = timing_stats(rows)
    assert stats["standard_power"]["hz"] == 4.0
    assert is_newer("1.3.1", "1.3.0")
    assert not is_newer("1.3.0", "1.3.0")

    with tempfile.TemporaryDirectory() as tmp:
        xlsx = Path(tmp) / "t.xlsx"
        csv_path = Path(tmp) / "t.csv"
        write_xlsx(xlsx, rows, meta={"mode": "test"})
        write_csv(csv_path, rows)
        assert xlsx.stat().st_size > 0
        from openpyxl import load_workbook
        write_xlsx(xlsx, boundary, mode="multi", athlete_weight_kg=75.0,
                   tabata_intervals=intervals)
        wb = load_workbook(xlsx, data_only=True)
        try:
            assert wb.sheetnames == ["analisi", "raw", "meta"]
            report = list(wb["analisi"].values)
            peaks = [r[4] for r in report if r[0] in ("Picco 1", "Picco 2")][:2]
            assert peaks == [200, 900], peaks
            assert wb["raw"].max_row == len(boundary) + 1
            metadata = dict(wb["meta"].iter_rows(min_row=2, values_only=True))
            assert metadata["rows"] == len(boundary)
        finally:
            wb.close()
        header = csv_path.read_text(encoding="utf-8").splitlines()[0]
        assert "event_count" in header
        assert "device_type" in header
        assert "source" in header

    print(f"OK: smoke test v{__version__}")


if __name__ == "__main__":
    main()
