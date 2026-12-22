from dataclasses import dataclass
from datetime import datetime, timedelta


PILOT_PLC = "PLC_FUENLABRADA"
BUCKET_SECONDS = 10


@dataclass(frozen=True)
class StationRule:
    layer: str
    required: tuple[str, ...]
    rect: tuple[int, int, int, int]


RUN = ("auto_run",)
ON = ("auto_on",)
ON_AND_OK = ("auto_on", "zone_ok")

# Positions are derived from the corresponding cells in the Fuenlabrada PFD.

STATIONS = {
    # ==========================================================
    # ZONA AI0 (Alimentación Línea 1 - Entrada 0)
    # ==========================================================
    "L1_AI0_CT1": StationRule("salida", RUN, (1724, 515, 30, 29)),
    "L1_AI0_CC1S1": StationRule("salida", RUN, (1692, 515, 30, 29)),
    "L1_AI0_CC1S2": StationRule("salida", RUN, (1661, 515, 30, 29)),
    "L1_AI0_CC1S3": StationRule("salida", RUN, (1629, 515, 30, 29)),
    "L1_AI0_CC1S4": StationRule("salida", RUN, (1597, 515, 30, 29)),
    "L1_AI0_CC1S5": StationRule("salida", RUN, (1565, 515, 30, 29)),
    "L1_AI0_CC1S6": StationRule("salida", RUN, (1534, 515, 30, 29)),
    "L1_AI0_NR1": StationRule("salida", RUN, (1470, 515, 30, 29)),
    "L1_AI0_CC2S2": StationRule("salida", RUN, (1438, 515, 30, 29)),

    # ==========================================================
    # ZONA AI2 (Alimentación Línea 1 - Entrada 2)
    # ==========================================================
    "L1_AI2_CC1S1": StationRule("salida", RUN, (1248, 515, 30, 29)),
    "L1_AI2_NR1": StationRule("salida", RUN, (1184, 515, 30, 29)),
    "L1_AI2_CC3S1": StationRule("salida", RUN, (1152, 515, 30, 29)),
    "L1_AI2_CC4S1": StationRule("salida", RUN, (1121, 515, 30, 29)),
    "L1_AI2_CC4S2": StationRule("salida", RUN, (1089, 515, 30, 29)),
    "L1_AI2_CC4S3": StationRule("salida", RUN, (1057, 515, 30, 29)),
    "L1_AI2_CC5S2": StationRule("salida", RUN, (993, 454, 30, 29)),
    "L1_AI2_CC5S3": StationRule("salida", RUN, (993, 424, 30, 29)),

    # ==========================================================
    # ZONA RL0 (Robots y Bucle RL0)
    # ==========================================================

    "L1_RL0_CC1S1": StationRule("salida", RUN, (771, 364, 30, 44)),
    "L1_RL0_CC1S2": StationRule("salida", RUN, (771, 424, 30, 44)),
    "L1_RL0_CC1S3": StationRule("salida", RUN, (771, 480, 30, 34)),    "L1_RL0_CC2LP9": StationRule("salida", RUN, (549, 515, 30, 29)),
    "L1_RL0_CC2LP8": StationRule("salida", RUN, (581, 515, 30, 29)),
    "L1_RL0_CC2LP7": StationRule("salida", RUN, (612, 515, 30, 29)),
    "L1_RL0_CC2LP6": StationRule("salida", RUN, (644, 515, 30, 29)),
    "L1_RL0_CC2LP5": StationRule("salida", RUN, (676, 515, 30, 29)),
    "L1_RL0_CC2LP4": StationRule("salida", RUN, (708, 515, 30, 29)),
    "L1_RL0_CC2LP3": StationRule("salida", RUN, (739, 515, 30, 29)),
    "L1_RL0_CC2LP2": StationRule("salida", RUN, (771, 515, 30, 29)),
    "L1_RL0_CC2LP1": StationRule("salida", RUN, (803, 515, 30, 29)),
    "L1_RL0_CC12S4": StationRule("salida", RUN, (835, 515, 30, 29)),
    "L1_RL0_CC12S3": StationRule("salida", RUN, (867, 515, 30, 29)),
    "L1_RL0_CC12S2": StationRule("salida", RUN, (898, 515, 30, 29)),
    "L1_RL0_CC12S1": StationRule("salida", RUN, (930, 515, 30, 29)),
    "L1_RL0_NR1": StationRule("salida", RUN, (962, 515, 30, 29)),
    "L1_RL0_CC11S1": StationRule("salida", RUN, (1025, 515, 30, 29)),
    "L1_RL0_RC1S1": StationRule("salida", RUN, (549, 545, 30, 29)),
    "L1_RL0_RC1S2": StationRule("salida", RUN, (581, 545, 30, 29)),
    "L1_RL0_RC1S3": StationRule("salida", RUN, (612, 545, 30, 29)),
    "L1_RL0_RC1S4": StationRule("salida", RUN, (644, 545, 30, 29)),
    "L1_RL0_RC2S1": StationRule("salida", RUN, (676, 545, 30, 29)),
    "L1_RL0_RC2S2": StationRule("salida", RUN, (708, 545, 30, 29)),
    "L1_RL0_RC2S3": StationRule("salida", RUN, (739, 545, 30, 29)),
    "L1_RL0_RC2S4": StationRule("salida", RUN, (771, 545, 30, 29)),
    "L1_RL0_RC2S5": StationRule("salida", RUN, (803, 545, 30, 29)),
    "L1_RL0_CC3": StationRule("salida", RUN, (867, 545, 30, 29)),
    "L1_RL0_CT2": StationRule("salida", RUN, (898, 545, 30, 29)),

    # ==========================================================
    # ZONA KL1 (Clasificación Klippa 1)
    # ==========================================================
    "L1_KL1_CT1": StationRule("salida", RUN, (993, 394, 30, 29)),
    "L1_KL1_CC2S1": StationRule("salida", RUN, (1025, 394, 30, 29)),
    "L1_KL1_CC2S2": StationRule("salida", RUN, (1057, 394, 30, 29)),
    "L1_KL1_CC2S3": StationRule("salida", RUN, (1089, 394, 30, 29)),
    "L1_KL1_CC2S4": StationRule("salida", RUN, (1121, 394, 30, 29)),
    "L1_KL1_CC2S5": StationRule("salida", RUN, (1152, 394, 30, 29)),
    "L1_KL1_CC3S1": StationRule("salida", RUN, (1184, 394, 30, 29)),
    "L1_KL1_CC3S2": StationRule("salida", RUN, (1216, 394, 30, 29)),

    # ==========================================================
    # ZONA KL2 (Clasificación Klippa 2 - Calibración Piloto)
    # ==========================================================
    "L1_KL2_CC2": StationRule("salida", RUN, (1311, 424, 30, 29)),
    "L1_KL2_CC3": StationRule("salida", RUN, (1311, 333, 30, 29)),
    "L1_KL2_CT1": StationRule("salida", RUN, (1279, 424, 30, 29)),
    "L1_KL2_CT2": StationRule("salida", RUN, (1279, 333, 30, 29)),
    "L1_KL2_CC1": StationRule("salida", ON_AND_OK, (1343, 394, 30, 29)),
    "L1_KL2_CC1S1": StationRule("salida", ON_AND_OK, (1248, 394, 30, 29)),
    "L1_KL2_CC1S2": StationRule("salida", ON_AND_OK, (1279, 394, 30, 29)),
    "L1_KL2_CC4S1": StationRule("salida", ON_AND_OK, (1248, 333, 30, 29)),
    "L1_KL2_CC4S2": StationRule("salida", ON_AND_OK, (1216, 333, 30, 29)),
    "L1_KL2_CC4S3": StationRule("salida", ON_AND_OK, (1184, 333, 30, 29)),
    "L1_KL2_RC1S1": StationRule("salida", ON_AND_OK, (1294, 364, 15, 29)),
    "L1_KL2_RC1S2": StationRule("salida", ON_AND_OK, (1279, 364, 15, 29)),

    # ==========================================================
    # ZONAS CL1 y CL2 (Líneas de Clasificación / Reparación)
    # ==========================================================
    "L1_CL1_CC1S1": StationRule("salida", RUN, (835, 595, 30, 38)),
    "L1_CL1_CC1S2": StationRule("salida", RUN, (835, 635, 30, 38)),
    "L1_CL1_RN1": StationRule("salida", RUN, (835, 675, 30, 38)),
    "L1_CL1_CT1": StationRule("salida", RUN, (835, 726, 30, 29)),
    "L1_CL1_CC3S3": StationRule("salida", RUN, (867, 726, 30, 29)),
    "L1_CL1_CC3S2": StationRule("salida", RUN, (898, 726, 30, 29)),
    "L1_CL1_CC3S1": StationRule("salida", RUN, (962, 726, 30, 29)),
    "L1_CL2_CC1S1": StationRule("salida", RUN, (1025, 545, 30, 30)),
    "L1_CL2_CC1S2": StationRule("salida", RUN, (1025, 577, 30, 30)),
    "L1_CL2_CC1S3": StationRule("salida", RUN, (1025, 609, 30, 30)),
    "L1_CL2_CC1S4": StationRule("salida", RUN, (1025, 641, 30, 38)),
    "L1_CL2_CC1S5": StationRule("salida", RUN, (1025, 681, 30, 38)),
    "L1_CL2_CC1S6": StationRule("salida", RUN, (1025, 726, 30, 29)),

    # ==========================================================
    # ZONAS CD (Líneas 1 y 2 - Descarga / Clasificación Derecha)
    # ==========================================================
    "L1_CD_CC2S4": StationRule("salida", RUN, (1629, 545, 30, 29)),
    "L1_CD_CC2S3": StationRule("salida", RUN, (1629, 575, 30, 29)),
    "L1_CD_CC2S2": StationRule("salida", RUN, (1629, 606, 30, 29)),
    "L1_CD_CC2S1": StationRule("salida", RUN, (1629, 636, 30, 29)),
    "L1_CD_CC1S7": StationRule("salida", RUN, (1629, 666, 30, 29)),
    "L1_CD_CC1S6": StationRule("salida", RUN, (1629, 696, 30, 29)),
    "L1_CD_CC1S5": StationRule("salida", RUN, (1629, 726, 30, 29)),
    "L1_CD_CC1S4": StationRule("salida", RUN, (1629, 756, 30, 29)),
    "L1_CD_CC1S3": StationRule("salida", RUN, (1629, 817, 30, 29)),
    "L1_CD_CC1S2": StationRule("salida", RUN, (1629, 847, 30, 29)),
    "L1_CD_CC1S1": StationRule("salida", RUN, (1629, 877, 30, 29)),
    "L2_CD_CC2S4": StationRule("salida", ON, (1470, 545, 30, 29)),
    "L2_CD_CC2S3": StationRule("salida", ON, (1470, 575, 30, 29)),
    "L2_CD_CC2S2": StationRule("salida", ON, (1470, 606, 30, 29)),
    "L2_CD_CC2S1": StationRule("salida", ON, (1470, 636, 30, 29)),
    "L2_CD_CC1S2": StationRule("salida", ON, (1470, 666, 30, 29)),
    "L2_CD_CC1S1": StationRule("salida", ON, (1470, 696, 30, 29)),
    "L2_CD_RC3S1": StationRule("salida", ON, (1470, 756, 30, 29)),
    "L2_CD_RC2": StationRule("salida", ON, (1470, 787, 30, 29)),
    "L2_CD_RC1": StationRule("salida", ON, (1470, 787, 30, 29)),

    # ==========================================================
    # ZONAS PL1, PL2, PL3, PL4 y PS (Apiladores y Salidas)
    # ==========================================================
    "L1_PL1_CC1S1": StationRule("salida", RUN, (898, 756, 30, 29)),
    "L1_PL1_CC1S2": StationRule("salida", RUN, (898, 817, 30, 29)),
    "L1_PL1_CC1S3": StationRule("salida", RUN, (898, 847, 30, 29)),
    "L1_PL1_RC1S1": StationRule("salida", RUN, (898, 877, 30, 29)),
    "L1_PL1_RC1S2": StationRule("salida", RUN, (898, 877, 30, 29)),
    "L1_PL1_CC2S1": StationRule("salida", RUN, (930, 968, 30, 29)),
    "L1_PL1_CC2S2": StationRule("salida", RUN, (930, 998, 30, 29)),
    "L1_PL1_CC2S3": StationRule("salida", RUN, (930, 1028, 30, 29)),
    "L1_PL2_ST1": StationRule("salida", RUN, (858, 1058, 30, 29)),
    "L1_PL2_SC1": StationRule("salida", RUN, (898, 1088, 30, 29)),
    "L1_PL2_TTA": StationRule("salida", RUN, (898, 1148, 30, 29)),
    "L1_PL2_SC2": StationRule("salida", RUN, (962, 1148, 30, 29)),
    "L1_PL3_ST1": StationRule("salida", RUN, (826, 1058, 30, 29)),
    "L1_PL3_SC1": StationRule("salida", RUN, (858, 1088, 30, 29)),
    "L1_PL4_CC1S1": StationRule("salida", ON_AND_OK, (1089, 787, 30, 29)),
    "L1_PL4_RC1S1": StationRule("salida", ON_AND_OK, (1089, 817, 30, 29)),
    "L1_PL4_RC1S2": StationRule("salida", ON_AND_OK, (1089, 817, 30, 29)),
    "L1_PL4_CC2S1": StationRule("salida", ON_AND_OK, (1089, 907, 30, 29)),
    "L1_PL4_CC3S1": StationRule("salida", ON_AND_OK, (1089, 938, 30, 29)),
    "L1_PL4_S20": StationRule("salida", ON_AND_OK, (993, 968, 30, 29)),
    "L1_PL4_SC1": StationRule("salida", ON_AND_OK, (1057, 998, 30, 29)),
    "L1_PL4_SC2": StationRule("salida", ON_AND_OK, (1057, 1058, 30, 29)),
    "L1_PS_S20": StationRule("salida", RUN, (1629, 922, 30, 29)),
    "L2_PS_CC1S1": StationRule("salida", ON, (1470, 877, 30, 29)),
    "L2_PS_RC2S1": StationRule("salida", ON, (1470, 847, 30, 29)),
    "L2_PS_S20": StationRule("salida", ON, (1470, 922, 30, 29)),
    # ==========================================================
    # ZONAS SI (Acumulación Salida Líneas 1 y 2)
    # ==========================================================
    "L1_SI_SC1": StationRule("acumulacion", RUN, (1788, 1088, 30, 29)),
    "L1_SI_SC2": StationRule("acumulacion", RUN, (1677, 1088, 30, 29)),
    "L1_SI_CT1": StationRule("acumulacion", RUN, (1629, 1088, 30, 29)),
    "L1_SI_SC3": StationRule("acumulacion", RUN, (1629, 1058, 30, 29)),
    "L1_SI_SC4": StationRule("acumulacion", RUN, (1629, 1028, 30, 29)),
    "L1_SI_SC5": StationRule("acumulacion", RUN, (1629, 998, 30, 29)),
    "L1_SI_SC6": StationRule("acumulacion", RUN, (1629, 968, 30, 29)),
    "L2_SI_SC1": StationRule("acumulacion", ON, (1311, 1088, 30, 29)),
    "L2_SI_SC2": StationRule("acumulacion", ON, (1423, 1088, 30, 29)),
    "L2_SI_CT1": StationRule("acumulacion", ON, (1470, 1088, 30, 29)),
    "L2_SI_SC3": StationRule("acumulacion", ON, (1470, 1058, 30, 29)),
    "L2_SI_SC4": StationRule("acumulacion", ON, (1470, 1028, 30, 29)),
    "L2_SI_SC5": StationRule("acumulacion", ON, (1470, 998, 30, 29)),
    "L2_SI_SC6": StationRule("acumulacion", ON, (1470, 968, 30, 29))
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
