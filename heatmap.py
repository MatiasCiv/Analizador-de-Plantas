"""Cálculo del mapa a partir de muestras; las estaciones las define cada planta."""
import json
from dataclasses import dataclass
from datetime import datetime, timedelta


BUCKET_SECONDS = 10


@dataclass(frozen=True)
class StationRule:
    layer: str
    required: tuple[str, ...]


def load_map_stations(path) -> dict[str, StationRule]:
    """Lee el map_file de una planta: grupos con layer, required y stations."""
    with open(path, "r", encoding="utf-8") as file:
        groups = json.load(file)
    return {
        station: StationRule(group["layer"], tuple(group["required"]))
        for group in groups for station in group["stations"]
    }


@dataclass(frozen=True)
class Sample:
    timestamp: datetime
    sequence: int | None
    auto_on: int | None
    auto_run: int | None
    zone_ok: int | None
    max_gap_ms: int
    state: int | None = None
    ready_to_load: int | None = None
    unloading: int | None = None
    unloaded: int | None = None
    fault_active: int | None = None


def sample_from_record(record):
    return Sample(
        timestamp=datetime.fromisoformat(record["timestamp"]),
        sequence=record.get("sequence1"),
        auto_on=record.get("auto_on"),
        auto_run=record.get("auto_run"),
        zone_ok=record.get("zone_ok"),
        max_gap_ms=record["_max_gap_ms"],
        state=record.get("state"),
        ready_to_load=record.get("ready_to_load"),
        unloading=record.get("unloading"),
        unloaded=record.get("unloaded"),
        fault_active=record.get("fault_active"),
    )


def valid_interval(previous: Sample, current: Sample, rule: StationRule) -> bool:
    seconds = (current.timestamp - previous.timestamp).total_seconds()
    if not (0 < seconds <= previous.max_gap_ms / 1000):
        return False
    if previous.sequence is None or current.sequence is None:
        return False
    return all(
        getattr(previous, field) == 1 and getattr(current, field) == 1
        for field in rule.required
    )


def is_occupied_or_blocking(sample: Sample) -> bool:
    """
    Determina si la estación está ocupada / no lista para recibir carga.
    Prioriza READY2LOAD == 0 o STATE in (1, 2, 3); si no se capturan, infiere por SEQ1.
    """
    if sample.fault_active == 1:
        return True
    if sample.ready_to_load is not None:
        return sample.ready_to_load == 0
    if sample.state is not None:
        return sample.state in (1, 2, 3)
    # Fallback compatible con simulación / solo SEQ1:
    # 200 = libre, 900 = transferencia completada; el resto (300, 500, 700, 800, 801) ocupa/retiene
    return sample.sequence not in (None, 200, 900)


def is_transferring(sample: Sample) -> bool:
    """
    Determina si la estación está en fase activa de descarga/transferencia (800 = Unloading, 801 = Reintento atasco).
    """
    if sample.unloading is not None:
        return sample.unloading == 1 and sample.unloaded != 1
    return sample.sequence in (800, 801)


def bucket_contributions(previous: Sample, current: Sample, rule: StationRule):
    """
    Mantiene firma compatible con db_worker.py: (bucket_start, valid_seconds, waiting_seconds).
    Ahora waiting_seconds refleja ocupación/retención (READY2LOAD==0 / ocupado / SEQ1!=200,900).
    """
    if not valid_interval(previous, current, rule):
        return []
    start = previous.timestamp
    contributions = []
    occupied = is_occupied_or_blocking(previous)
    while start < current.timestamp:
        bucket = start.replace(
            second=start.second - start.second % BUCKET_SECONDS, microsecond=0,
        )
        end = min(current.timestamp, bucket + timedelta(seconds=BUCKET_SECONDS))
        seconds = (end - start).total_seconds()
        contributions.append((bucket, seconds, seconds if occupied else 0.0))
        start = end
    return contributions


def extended_bucket_contributions(previous: Sample, current: Sample, rule: StationRule):
    """
    Devuelve desglose completo por bucket:
    (bucket_start, valid_seconds, occupied_seconds, transfer_seconds, transfer_completed_count)
    """
    if not valid_interval(previous, current, rule):
        return []
    start = previous.timestamp
    contributions = []
    occupied = is_occupied_or_blocking(previous)
    transferring = is_transferring(previous)

    # Flanco de transferencia completada: pasa a SEQ1==900 o flanco de unloaded==1
    completed = 1 if (
        (current.unloaded == 1 and previous.unloaded != 1)
        or (current.sequence == 900 and previous.sequence != 900)
    ) else 0

    while start < current.timestamp:
        bucket = start.replace(
            second=start.second - start.second % BUCKET_SECONDS, microsecond=0,
        )
        end = min(current.timestamp, bucket + timedelta(seconds=BUCKET_SECONDS))
        seconds = (end - start).total_seconds()
        # El conteo de transferencia completada se imputa al último tramo del intervalo
        count_here = completed if end == current.timestamp else 0
        contributions.append((
            bucket,
            seconds,
            seconds if occupied else 0.0,
            seconds if transferring else 0.0,
            count_here,
        ))
        start = end
    return contributions


def compute_station_severity(
    mode: str,
    base_time_s: float,
    valid_seconds: float,
    occupied_seconds: float,
    transfer_seconds: float = 0.0,
    transfer_count: int = 0,
) -> float:
    """
    Calcula un índice normalizado de severidad entre 0.0 (Verde) y 1.0 (Rojo):
    - 0.0: Verde nominal (sin datos o <= T_base)
    - 0.5: Amarillo (en T_base o 50% de retención)
    - 1.0: Rojo crítico (>= 2 * T_base o 100% retenida)
    """
    if valid_seconds <= 0 or base_time_s <= 0:
        return 0.0  # Verde por defecto si no hay actividad o datos

    occ_severity = 0.0
    if mode in ("ocupacion", "conjunto"):
        # Si la estación está ocupada/retenida más del tiempo base dentro de la ventana
        occ_ratio = occupied_seconds / valid_seconds
        # Escala: 0% -> 0.0 (verde), 50% -> 0.5 (amarillo), >=100% -> 1.0 (rojo)
        occ_severity = min(1.0, max(0.0, occ_ratio))

    tx_severity = 0.0
    if mode in ("transferencia", "conjunto"):
        if transfer_count > 0:
            avg_tx_time = transfer_seconds / transfer_count
        else:
            # Si sigue descargando/atascada sin haber completado aún, usamos el tiempo acumulado en curso
            avg_tx_time = transfer_seconds

        if avg_tx_time <= 0:
            tx_severity = 0.0
        else:
            # Ratio respecto a base_time_s:
            # <= 1.0 * T_base -> escala suave 0.0..0.5
            # 1.0 * T_base -> 0.5 (amarillo)
            # >= 2.0 * T_base -> 1.0 (rojo)
            ratio = avg_tx_time / base_time_s
            tx_severity = min(1.0, max(0.0, ratio * 0.5))

    if mode == "ocupacion":
        return occ_severity
    if mode == "transferencia":
        return tx_severity
    return max(occ_severity, tx_severity)


def severity_to_rgb(severity: float) -> tuple[int, int, int]:
    """
    Convierte severidad [0.0 .. 1.0] a color RGB continuo:
    - 0.0 -> Verde (#2ECC71 -> 46, 204, 113)
    - 0.5 -> Amarillo (#F1C40F -> 241, 196, 15)
    - 1.0 -> Rojo (#E74C3C -> 231, 76, 60)
    """
    s = min(1.0, max(0.0, severity))
    if s <= 0.5:
        t = s / 0.5
        r = int(46 + (241 - 46) * t)
        g = int(204 + (196 - 204) * t)
        b = int(113 + (15 - 113) * t)
    else:
        t = (s - 0.5) / 0.5
        r = int(241 + (231 - 241) * t)
        g = int(196 + (76 - 196) * t)
        b = int(15 + (60 - 15) * t)
    return (r, g, b)
