"""Modulo di elaborazione e analisi dati sportivi Wattbike (Picco Singolo e Multiplo)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Literal


@dataclass
class PeakMetrics:
    index: int
    t0: float
    t_peak: float
    t_app: float  # tempo di applicazione (t_peak - t0)
    power_peak: int
    cadence_at_peak: int | None
    cadence_max: int | None
    t_cad_max: float | None = None
    torque_at_peak: float | None = None
    torque_max: float | None = None
    t_torque_max: float | None = None
    power_avg: float | None = None
    duration: float = 0.0
    # Decadenza rispetto al picco massimo della sessione
    decay_power_w: float = 0.0
    decay_power_pct: float = 0.0
    decay_cad_rpm: float = 0.0
    decay_cad_pct: float = 0.0
    decay_app_time_s: float = 0.0


@dataclass
class SinglePeakAnalysis:
    mode: str = "single"
    peak: PeakMetrics | None = None
    rows_count: int = 0
    session_duration: float = 0.0
    athlete_weight_kg: float | None = None
    watts_per_kg: float | None = None


@dataclass
class MultiPeakAnalysis:
    mode: str = "multi"
    peaks: list[PeakMetrics] = field(default_factory=list)  # ordine cronologico (grafico)
    peaks_by_power: list[PeakMetrics] = field(default_factory=list)  # decrescente per potenza
    peaks_by_cadence: list[PeakMetrics] = field(default_factory=list)  # decrescente per cadenza
    max_power_peak: int = 0
    max_cadence_peak: int = 0
    min_app_time: float = 0.0
    average_power_peak: float = 0.0
    average_cadence_peak: float = 0.0
    power_ratio_pct: float = 0.0  # Formula utente: (media dei picchi / picco max) * 100
    cad_ratio_pct: float = 0.0    # Formula utente: (media dei picchi cad / max cad) * 100
    average_decay_power_pct: float = 0.0  # Decadenza: 100 - power_ratio_pct
    average_decay_cad_pct: float = 0.0    # Decadenza cadenza: 100 - cad_ratio_pct
    total_peaks: int = 0
    rows_count: int = 0
    session_duration: float = 0.0
    athlete_weight_kg: float | None = None
    watts_per_kg: float | None = None


def _compute_torque_if_missing(row: dict[str, Any]) -> None:
    """Popola coppia e velocità angolare se mancanti ma potenza e cadenza sono presenti."""
    tq = row.get("torque_nm")
    w = row.get("angular_velocity_rad_s")
    if tq not in (None, "") and w not in (None, ""):
        return

    pwr = row.get("instantaneous_power_w")
    cad = row.get("cadence_rpm")

    try:
        pwr_val = float(pwr) if pwr is not None else None
    except (ValueError, TypeError):
        pwr_val = None

    try:
        cad_val = float(cad) if cad is not None else None
    except (ValueError, TypeError):
        cad_val = None

    if cad_val is not None:
        if cad_val > 0:
            omega = cad_val * (2.0 * math.pi / 60.0)
            row["angular_velocity_rad_s"] = round(omega, 4)
            if pwr_val is not None and omega > 0:
                row["torque_nm"] = round(pwr_val / omega, 3)
        else:
            row["angular_velocity_rad_s"] = 0.0
            if pwr_val == 0:
                row["torque_nm"] = 0.0
    elif pwr_val == 0:
        row["angular_velocity_rad_s"] = 0.0
        row["torque_nm"] = 0.0


def deduplicate_session_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Rimuove duplicati cross-source ANT+ <-> BLE e rate-limita zeri a riposo.
    Garantisce inoltre il calcolo matematico di coppia per tutte le righe.
    """
    clean: list[dict[str, Any]] = []
    last_ant_key: tuple[Any, ...] | None = None

    for r in rows:
        row = dict(r)
        _compute_torque_if_missing(row)

        src = row.get("source", "ant+")
        # ANT+ dedup su pacchetto raw identico
        if src == "ant+":
            key = (
                row.get("device_id"),
                row.get("page"),
                row.get("event_count"),
                row.get("raw_bytes_hex"),
            )
            if key == last_ant_key and key != (None, None, None, None):
                continue
            last_ant_key = key

        t_curr = row.get("elapsed_s")
        try:
            t_curr_val = float(t_curr) if t_curr is not None else None
        except (ValueError, TypeError):
            t_curr_val = None

        try:
            p_curr = int(row.get("instantaneous_power_w") or 0)
        except (ValueError, TypeError):
            p_curr = 0

        try:
            c_curr = int(row.get("cadence_rpm") or 0)
        except (ValueError, TypeError):
            c_curr = 0

        is_dup = False
        if t_curr_val is not None:
            for prev in reversed(clean[-16:]):
                t_prev = prev.get("elapsed_s")
                try:
                    t_prev_val = float(t_prev) if t_prev is not None else None
                except (ValueError, TypeError):
                    t_prev_val = None
                if t_prev_val is None:
                    continue
                dt = t_curr_val - t_prev_val
                if dt > 0.45:
                    break

                try:
                    p_prev = int(prev.get("instantaneous_power_w") or 0)
                except (ValueError, TypeError):
                    p_prev = 0

                try:
                    c_prev = int(prev.get("cadence_rpm") or 0)
                except (ValueError, TypeError):
                    c_prev = 0

                prev_src = prev.get("source", "ant+")
                if src != prev_src:
                    if p_curr > 0 and p_curr == p_prev:
                        if abs(c_curr - c_prev) <= 2 or c_curr == 0 or c_prev == 0:
                            # Arricchisci campi mancanti nel record precedente
                            if prev.get("torque_nm") is None and row.get("torque_nm") is not None:
                                prev["torque_nm"] = row["torque_nm"]
                                prev["angular_velocity_rad_s"] = row.get("angular_velocity_rad_s")
                            if (prev.get("left_power_w") is None or prev.get("right_power_w") is None) and (
                                row.get("left_power_w") is not None and row.get("right_power_w") is not None
                            ):
                                prev["left_power_w"] = row["left_power_w"]
                                prev["right_power_w"] = row["right_power_w"]
                            is_dup = True
                            break
                    if p_curr == 0 and p_prev == 0 and dt < 0.22:
                        is_dup = True
                        break
                else:
                    if p_curr == 0 and p_prev == 0 and dt < 0.22:
                        is_dup = True
                        break

        if not is_dup:
            clean.append(row)

    return clean


def _extract_metric_int(val: Any) -> int | None:
    try:
        return int(val) if val is not None and str(val).strip() != "" else None
    except (ValueError, TypeError):
        return None


def _extract_metric_float(val: Any) -> float | None:
    try:
        return float(val) if val is not None and str(val).strip() != "" else None
    except (ValueError, TypeError):
        return None


def _analyze_single_sprint_segment(
    segment: list[dict[str, Any]],
    index: int = 1,
    *,
    t_onset: float | None = None,
) -> PeakMetrics | None:
    if not segment:
        return None

    # Trova il punto di picco di potenza
    max_p = -1
    peak_row: dict[str, Any] | None = None
    peak_idx = -1

    for i, r in enumerate(segment):
        p = _extract_metric_int(r.get("instantaneous_power_w")) or 0
        if p > max_p:
            max_p = p
            peak_row = r
            peak_idx = i

    if peak_row is None or max_p <= 0:
        return None

    t_peak = _extract_metric_float(peak_row.get("elapsed_s")) or 0.0

    # Determina t0 (inizio applicazione da riposo / zero):
    # 1. Se t_onset è fornito (ultimo punto di riposo prima dello sprint), usalo se precede t_peak.
    # 2. Altrimenti scansiona all'indietro dal picco per trovare la transizione da <= 10W.
    # 3. In ogni caso, garantisce rigorosamente che t0 < t_peak e t_app > 0.
    t0: float | None = None
    if t_onset is not None and t_onset < t_peak:
        t0 = t_onset
    else:
        for j in range(peak_idx - 1, -1, -1):
            p_j = _extract_metric_int(segment[j].get("instantaneous_power_w")) or 0
            if p_j <= 10:
                t0_cand = _extract_metric_float(segment[j].get("elapsed_s"))
                if t0_cand is not None and t0_cand < t_peak:
                    t0 = t0_cand
                    break

    if t0 is None or t0 >= t_peak:
        if peak_idx > 0:
            first_t = _extract_metric_float(segment[0].get("elapsed_s"))
            if first_t is not None and first_t < t_peak:
                t0 = first_t
            else:
                prev_t = _extract_metric_float(segment[peak_idx - 1].get("elapsed_s"))
                if prev_t is not None and prev_t < t_peak:
                    t0 = prev_t

    if t0 is None or t0 >= t_peak:
        t0 = max(0.0, round(t_peak - 0.25, 3))

    t_app = max(0.001, round(t_peak - t0, 3))

    # Cadenza al picco di potenza (all'istante tx)
    cad_at_peak = _extract_metric_int(peak_row.get("cadence_rpm"))

    # Picco di cadenza massima dello sprint
    max_cad = -1
    t_cad_max: float | None = None
    for r in segment:
        c = _extract_metric_int(r.get("cadence_rpm"))
        if c is not None and c > max_cad:
            max_cad = c
            t_cad_max = _extract_metric_float(r.get("elapsed_s"))

    cad_max_val = max_cad if max_cad > 0 else cad_at_peak

    # Torque al picco di potenza e massimo
    torque_at_peak = _extract_metric_float(peak_row.get("torque_nm"))
    max_torque = -1.0
    t_torque_max: float | None = None
    powers: list[int] = []

    for r in segment:
        p = _extract_metric_int(r.get("instantaneous_power_w"))
        if p is not None:
            powers.append(p)
        tq = _extract_metric_float(r.get("torque_nm"))
        if tq is not None and tq > max_torque:
            max_torque = tq
            t_torque_max = _extract_metric_float(r.get("elapsed_s"))

    t_end = _extract_metric_float(segment[-1].get("elapsed_s")) or t_peak
    duration = max(0.0, round(t_end - t0, 3))
    p_avg = round(sum(powers) / len(powers), 1) if powers else float(max_p)

    return PeakMetrics(
        index=index,
        t0=round(t0, 3),
        t_peak=round(t_peak, 3),
        t_app=t_app,
        power_peak=max_p,
        cadence_at_peak=cad_at_peak,
        cadence_max=cad_max_val,
        t_cad_max=round(t_cad_max, 3) if t_cad_max is not None else None,
        torque_at_peak=torque_at_peak,
        torque_max=round(max_torque, 3) if max_torque >= 0 else torque_at_peak,
        t_torque_max=round(t_torque_max, 3) if t_torque_max is not None else None,
        power_avg=p_avg,
        duration=duration,
    )


def analyze_single_peak(
    rows: list[dict[str, Any]],
    athlete_weight_kg: float | None = None,
) -> SinglePeakAnalysis:
    """Analisi modalità Picco Singolo (Time to Peak, cadenza al picco, cadenza max, W/kg)."""
    clean = deduplicate_session_rows(rows)
    if not clean:
        return SinglePeakAnalysis(
            peak=None,
            rows_count=0,
            session_duration=0.0,
            athlete_weight_kg=athlete_weight_kg,
            watts_per_kg=None,
        )

    # Identifica il picco assoluto dell'intera sessione
    peak = _analyze_single_sprint_segment(clean, index=1)
    t_start = _extract_metric_float(clean[0].get("elapsed_s")) or 0.0
    t_end = _extract_metric_float(clean[-1].get("elapsed_s")) or 0.0
    duration = max(0.0, round(t_end - t_start, 3))

    w_kg = None
    if peak and peak.power_peak and athlete_weight_kg and athlete_weight_kg > 0:
        w_kg = round(float(peak.power_peak) / athlete_weight_kg, 1)

    return SinglePeakAnalysis(
        peak=peak,
        rows_count=len(clean),
        session_duration=duration,
        athlete_weight_kg=athlete_weight_kg,
        watts_per_kg=w_kg,
    )


def analyze_multi_peak(
    rows: list[dict[str, Any]],
    athlete_weight_kg: float | None = None,
    tabata_intervals: list[tuple[float, float]] | None = None,
) -> MultiPeakAnalysis:
    """
    Analisi modalità Picco Multiplo:
    - Se tabata_intervals è fornito, segmenta gli sprint sulle finestre temporali di lavoro del Tabata.
    - Altrimenti riconosce i diversi picchi tramite valli di recupero.
    - Per ogni picco calcola power peak, cadenza corrispondente, cadenza max, tempo di applicazione (t_app > 0).
    - Calcola la decadenza rispetto allo Sprint 1 (n1).
    - Calcola W/kg basato sulla potenza media dei picchi.
    """
    clean = deduplicate_session_rows(rows)
    if not clean:
        return MultiPeakAnalysis(athlete_weight_kg=athlete_weight_kg)

    segments: list[list[dict[str, Any]]] = []
    seg_onsets: list[float] = []

    if tabata_intervals:
        for w_start, w_end in tabata_intervals:
            seg = [
                r
                for r in clean
                if (t := _extract_metric_float(r.get("elapsed_s"))) is not None
                and (w_start - 0.35) <= t <= (w_end + 0.35)
            ]
            if seg:
                segments.append(seg)
                seg_onsets.append(w_start)
    else:
        # Segmentazione dei picchi tramite valli di recupero (funziona sia con zeri che senza zeri)
        cur_seg: list[dict[str, Any]] = []
        state = "IDLE"  # IDLE | SPRINT | RECOVERY
        seg_max_p = 0
        valley_min_p = 0
        last_valley_t: float | None = _extract_metric_float(clean[0].get("elapsed_s"))

        for r in clean:
            p = _extract_metric_int(r.get("instantaneous_power_w")) or 0
            t_cur = _extract_metric_float(r.get("elapsed_s"))

            if state == "IDLE":
                if p >= 40:
                    state = "SPRINT"
                    seg_max_p = p
                    seg_onsets.append(last_valley_t if last_valley_t is not None else (t_cur or 0.0))
                    cur_seg = [r]
                else:
                    if t_cur is not None:
                        last_valley_t = t_cur

            elif state == "SPRINT":
                if p > seg_max_p:
                    seg_max_p = p
                # Se la potenza scende sotto il 35% del picco corrente (o <= 30 W), siamo in recupero
                recovery_thresh = max(30.0, seg_max_p * 0.35)
                if p <= recovery_thresh:
                    if cur_seg and seg_max_p >= 50:
                        segments.append(cur_seg)
                    cur_seg = []
                    state = "RECOVERY"
                    valley_min_p = p
                    if t_cur is not None:
                        last_valley_t = t_cur
                else:
                    cur_seg.append(r)

            elif state == "RECOVERY":
                if p <= valley_min_p:
                    valley_min_p = p
                    if t_cur is not None:
                        last_valley_t = t_cur
                else:
                    # Riparte un nuovo sprint quando la potenza risale nettamente dalla valle
                    rebound_thresh = max(80.0, valley_min_p * 1.8 + 40.0)
                    if p >= rebound_thresh:
                        state = "SPRINT"
                        seg_max_p = p
                        seg_onsets.append(last_valley_t if last_valley_t is not None else (t_cur or 0.0))
                        cur_seg = [r]

        if cur_seg and seg_max_p >= 50:
            segments.append(cur_seg)

    # Se non ci sono state file di zeri ma ci sono dati, prendi l'intera sessione come unico segmento
    if not segments:
        segments = [clean]
        seg_onsets = [_extract_metric_float(clean[0].get("elapsed_s")) or 0.0]

    peaks: list[PeakMetrics] = []
    for idx, seg in enumerate(segments, 1):
        onset = seg_onsets[idx - 1] if idx - 1 < len(seg_onsets) else None
        pm = _analyze_single_sprint_segment(seg, index=idx, t_onset=onset)
        if pm is not None:
            pm.index = len(peaks) + 1
            peaks.append(pm)

    if not peaks:
        return MultiPeakAnalysis(rows_count=len(clean))

    # Sprint 1 (n1) è il riferimento base per il calcolo della decadenza
    p1 = peaks[0]
    p1_power = float(p1.power_peak)
    p1_cad = float(p1.cadence_max or p1.cadence_at_peak or 0)

    # Sprint 1 ha decadenza zero (baseline di riferimento)
    p1.decay_power_w = 0.0
    p1.decay_power_pct = 0.0
    p1.decay_cad_rpm = 0.0
    p1.decay_cad_pct = 0.0
    p1.decay_app_time_s = 0.0

    # Per ogni sprint successivo (n2, n3, ...): differenza rispetto al picco n1
    # P_diff = P1 - Pi (illustra la diminuzione dei picchi nel tempo)
    for p in peaks[1:]:
        diff_p = p1_power - float(p.power_peak)
        p.decay_power_w = round(diff_p, 1)
        p.decay_power_pct = round((diff_p / p1_power * 100.0), 1) if p1_power > 0 else 0.0

        c_val = float(p.cadence_max or p.cadence_at_peak or 0)
        diff_c = p1_cad - c_val
        p.decay_cad_rpm = round(diff_c, 1)
        p.decay_cad_pct = round((diff_c / p1_cad * 100.0), 1) if p1_cad > 0 else 0.0

        p.decay_app_time_s = round(float(p.t_app - p1.t_app), 3)

    # Valori massimi e migliori della sessione per le statistiche di riepilogo
    max_p = max(p.power_peak for p in peaks)
    cad_vals = [(p.cadence_max or p.cadence_at_peak or 0) for p in peaks]
    max_cad = max(cad_vals) if cad_vals else 0
    min_app = min(p.t_app for p in peaks)

    # Classifiche ordinate decrescentemente
    peaks_by_power = sorted(peaks, key=lambda x: x.power_peak, reverse=True)
    peaks_by_cadence = sorted(peaks, key=lambda x: (x.cadence_max or 0), reverse=True)

    # Medie dei picchi
    avg_p = round(sum(p.power_peak for p in peaks) / len(peaks), 1) if peaks else 0.0
    avg_c = round(sum(cad_vals) / len(cad_vals), 1) if cad_vals else 0.0

    # Formula utente (Opzione 3): media dei picchi / picco più alto * 100
    p_ratio = round((avg_p / max_p * 100.0), 1) if max_p > 0 else 0.0
    c_ratio = round((avg_c / max_cad * 100.0), 1) if max_cad > 0 else 0.0

    # Decadenza corrispondente (100 - tenuta)
    avg_decay_p = round(max(0.0, 100.0 - p_ratio), 1)
    avg_decay_c = round(max(0.0, 100.0 - c_ratio), 1)

    t_start = _extract_metric_float(clean[0].get("elapsed_s")) or 0.0
    t_end = _extract_metric_float(clean[-1].get("elapsed_s")) or 0.0
    duration = max(0.0, round(t_end - t_start, 3))

    w_kg = None
    if avg_p > 0 and athlete_weight_kg and athlete_weight_kg > 0:
        w_kg = round(avg_p / athlete_weight_kg, 1)

    return MultiPeakAnalysis(
        peaks=peaks,
        peaks_by_power=peaks_by_power,
        peaks_by_cadence=peaks_by_cadence,
        max_power_peak=max_p,
        max_cadence_peak=max_cad,
        min_app_time=min_app,
        average_power_peak=avg_p,
        average_cadence_peak=avg_c,
        power_ratio_pct=p_ratio,
        cad_ratio_pct=c_ratio,
        average_decay_power_pct=avg_decay_p,
        average_decay_cad_pct=avg_decay_c,
        total_peaks=len(peaks),
        rows_count=len(clean),
        session_duration=duration,
        athlete_weight_kg=athlete_weight_kg,
        watts_per_kg=w_kg,
    )


def analyze_session(
    rows: list[dict[str, Any]],
    mode: Literal["single", "multi"] = "single",
    athlete_weight_kg: float | None = None,
    tabata_intervals: list[tuple[float, float]] | None = None,
) -> SinglePeakAnalysis | MultiPeakAnalysis:
    """Esegue l'analisi appropriata in base alla modalità selezionata."""
    if mode == "multi":
        return analyze_multi_peak(
            rows,
            athlete_weight_kg=athlete_weight_kg,
            tabata_intervals=tabata_intervals,
        )
    return analyze_single_peak(rows, athlete_weight_kg=athlete_weight_kg)
