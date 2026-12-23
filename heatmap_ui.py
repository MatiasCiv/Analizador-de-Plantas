import json
import os
import sqlite3
import time
from transfer_rules import DwellRule, wait_severity
from xlsx_pfd_loader import render_xlsx_to_scene
from contextlib import closing
from datetime import datetime, timedelta

from PySide6.QtCore import QDateTime, QObject, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QImage, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox,  QDateTimeEdit, QDoubleSpinBox, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QHeaderView, QLabel, QMainWindow, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from heatmap import (
    BUCKET_SECONDS, compute_station_severity, severity_to_rgb,
)

DEFAULT_GREEN = QColor(46, 204, 113, 180)
NO_DATA_GREY = QColor(160, 160, 160, 200)
OUT_OF_AUTO_GREY = QColor(110, 120, 130, 200)
NOT_AVAILABLE_BLUE = QColor(93, 173, 226, 200)
NO_COLOR = QColor(0, 0, 0, 0)
# Por debajo del verde: no tapa a las estaciones evaluadas de la misma celda
NOT_EVALUABLE_GREY = QColor(208, 208, 208, 160)
BLOCK_KINDS = ("bloqueo", "atasco", "paso", "con_paleta", "cobertura_bloqueo")
DESTACKER_KINDS = ("sin_paleta", "atasco_desapilado", "cobertura_desapilado")
DESTACKER_CAUSES = ("sin_pila", "cargando", "desapilando", "entregando")

LIVE_LABELS = {
    "sin_dato": "sin dato",
    "fuera_auto": "fuera de automático",
    "vacia_no_disponible": "posterior vacía, no disponible",
    "espera": "en espera",
    "sin_condicion": "sin actividad",
    "en_curso": "transferencia en curso",
    "sin_transferencia": "sin transferencia",
}


def severity_color(severity):
    r, g, b = severity_to_rgb(severity)
    return QColor(r, g, b, 190)


def color_rank(brush):
    """Orden de gravedad con el que se elige el color de una celda fusionada."""
    color = brush.color()
    if brush.style() == Qt.NoBrush or color.alpha() == 0:
        return (0, 0)
    if color.name() == NOT_EVALUABLE_GREY.name():
        return (0, 1)
    for rank, reference in enumerate(
            (DEFAULT_GREEN, NOT_AVAILABLE_BLUE, OUT_OF_AUTO_GREY, NO_DATA_GREY), start=1):
        if color.name() == reference.name():
            return (rank, 0)
    # Por encima del verde, rojo menos verde crece con la severidad
    return (5, color.red() - color.green())


def dwell_live_style(snapshot, mode, base_time_s):
    if mode == "transferencia":
        return NO_COLOR, "permanencia: no mide transferencias"
    status = snapshot["status"]
    if snapshot["dwell_s"] is not None:
        return (severity_color(
                    wait_severity(snapshot["dwell_s"], base_time_s, snapshot["red_factor"])),
                f"paleta presente {snapshot['dwell_s']:.1f}s")
    if status == "sin_dato":
        return NO_DATA_GREY, "sin dato"
    if status == "fuera_auto":
        return OUT_OF_AUTO_GREY, LIVE_LABELS[status]
    return DEFAULT_GREEN, "sin paleta"


def dwell_history_style(episodes, has_data, mode, base_time_s, red_factor):
    if mode == "transferencia":
        return NO_COLOR, "permanencia: no mide transferencias"
    times = [d for kind, d, *_ in episodes if kind == "permanencia"]
    if times:
        mean = sum(times) / len(times)
        return (severity_color(wait_severity(mean, base_time_s, red_factor)),
                f"permanencia: {len(times)} estancias, media {mean:.1f}s, máx. {max(times):.1f}s")
    if has_data:
        return DEFAULT_GREEN, "sin paletas"
    return NO_DATA_GREY, "sin dato: la señal de paleta no se ha leído en el periodo"


def live_style(snapshot, mode, base_time_s):
    """Color y texto de una estación con regla a partir de su último ciclo."""
    if snapshot.get("kind") == "permanencia":
        return dwell_live_style(snapshot, mode, base_time_s)
    wait = mode in ("ocupacion", "conjunto")
    transfer = mode in ("transferencia", "conjunto")
    seconds, parts = [], []
    if wait:
        parts.append(LIVE_LABELS[snapshot["status"]])
        if snapshot["wait_s"] is not None:
            seconds.append(snapshot["wait_s"])
            parts[-1] += f" {snapshot['wait_s']:.1f}s"
    if transfer:
        parts.append(LIVE_LABELS[snapshot["transfer_status"]])
        if snapshot["transfer_s"] is not None:
            seconds.append(snapshot["transfer_s"])
            parts[-1] += f" {snapshot['transfer_s']:.1f}s"
        if snapshot["last_transfer_s"] is not None:
            origin = "por secuencia" if snapshot.get("last_transfer_inferred") else "confirmada"
            parts.append(f"última completada {snapshot['last_transfer_s']:.1f}s ({origin})")

    statuses = ([snapshot["status"]] if wait else []) + (
        [snapshot["transfer_status"]] if transfer else [])
    if seconds:
        color = severity_color(
            wait_severity(max(seconds), base_time_s, snapshot["red_factor"]))
    elif "sin_dato" in statuses:
        color = NO_DATA_GREY
    elif "fuera_auto" in statuses:
        color = OUT_OF_AUTO_GREY
    elif "vacia_no_disponible" in statuses:
        color = NOT_AVAILABLE_BLUE
    else:
        color = DEFAULT_GREEN
    text = " | ".join(parts)
    if snapshot["state"] in (1, 3):
        text += f" | discrepancia STATE={snapshot['state']}"
    return color, text


def history_style(episodes, has_data, mode, base_time_s, red_factor):
    """Color y texto de una estación con regla a partir de sus episodios guardados."""
    waits = [d for kind, d, *_ in episodes if kind == "espera"]
    transfers = [d for kind, d, status, *_ in episodes
                 if kind == "transferencia" and status in ("completo", "abierto")]
    incomplete = sum(kind == "transferencia" and status == "incompleto"
                     for kind, _, status, *_ in episodes)
    inferred = sum(episode[0] == "transferencia"
                   and str(episode[-1]).startswith("por_secuencia") for episode in episodes)
    discrepancy = sum(d for kind, d, *_ in episodes if kind == "discrepancia")
    severities, parts = [], []
    if mode in ("ocupacion", "conjunto"):
        if waits:
            mean = sum(waits) / len(waits)
            severities.append(wait_severity(mean, base_time_s, red_factor))
            parts.append(f"{len(waits)} esperas, media {mean:.1f}s, máx. {max(waits):.1f}s")
        else:
            parts.append("sin esperas")
    if mode in ("transferencia", "conjunto"):
        if transfers:
            mean = sum(transfers) / len(transfers)
            severities.append(wait_severity(mean, base_time_s, red_factor))
            origin = f" ({inferred} por secuencia)" if inferred else ""
            parts.append(f"{len(transfers)} transferencias{origin}, media {mean:.1f}s")
        else:
            parts.append("sin transferencias completadas")
        parts.append(f"{incomplete} incompletas")
    parts.append(f"discrepancia {discrepancy:.1f}s")

    if severities:
        color = severity_color(max(severities))
    elif not has_data or (mode == "transferencia" and incomplete):
        color = NO_DATA_GREY
        if not has_data:
            parts = ["sin dato: no se han leído todas las señales de la regla"]
    else:
        color = DEFAULT_GREEN
    return color, " | ".join(parts)


def block_live_style(snapshot, base_time_s):
    """Color y texto de la retención en curso; el rojo llega jam_s después del tiempo base."""
    limit = snapshot["jam_limit_s"]
    if snapshot["transit_s"] is not None and snapshot["transit_s"] >= limit:
        return severity_color(1.0), f"ATASCO: paleta en tránsito {snapshot['transit_s']:.0f}s"
    status = snapshot["status"]
    if status == "sin_dato":
        return NO_DATA_GREY, "sin dato"
    if status == "fuera_auto":
        return OUT_OF_AUTO_GREY, LIVE_LABELS[status]
    blocked = snapshot["blocked_s"]
    if blocked is None:
        return DEFAULT_GREEN, "sin retención"
    severity = min(1.0, max(0.0, blocked - base_time_s) / limit)
    return severity_color(severity), f"retenida {blocked:.1f}s"


def block_history(episodes, base_time_s):
    """Resumen de los episodios de retención de una estación en el periodo."""
    seconds = {kind: [] for kind in BLOCK_KINDS}
    for kind, duration, start in episodes:
        seconds[kind].append((duration, start))
    valid = sum(d for d, _ in seconds["cobertura_bloqueo"])
    excess = [d - base_time_s for d, _ in seconds["bloqueo"] if d > base_time_s]
    pallets = len(seconds["paso"])
    held = sum(d for d, _ in seconds["con_paleta"])
    return {
        "valid": valid,
        "pct": 100.0 * sum(excess) / valid if valid > 0 else None,
        "blocked_s": sum(excess),
        "count": len(excess),
        "max_s": max((d for d, _ in seconds["bloqueo"]), default=0.0),
        "occupancy": 100.0 * held / valid if valid > 0 else None,
        "pallets": pallets,
        "per_pallet": held / pallets if pallets else None,
        "jams": sorted(seconds["atasco"], key=lambda item: item[1]),
    }


def block_history_style(episodes, base_time_s, scale_pct):
    data = block_history(episodes, base_time_s)
    parts = []
    if data["jams"]:
        longest = max(d for d, _ in data["jams"])
        parts.append(f"ATASCO x{len(data['jams'])}, máx. {longest:.0f}s, "
                     f"último {data['jams'][-1][1][11:19]}")
    if data["valid"] > 0:
        parts.append(f"bloqueo {data['pct']:.1f}% ({data['blocked_s']:.0f}s en "
                     f"{data['count']} retenciones, máx. {data['max_s']:.0f}s)")
        per_pallet = "-" if data["per_pallet"] is None else f"{data['per_pallet']:.1f}s"
        parts.append(f"ocupación {data['occupancy']:.0f}% | {data['pallets']} paletas | "
                     f"{per_pallet} por paleta")
    if data["jams"]:
        color = severity_color(1.0)
    elif data["valid"] > 0:
        color = severity_color(min(1.0, data["pct"] / scale_pct))
    else:
        return NO_DATA_GREY, "sin dato: no hay lecturas de retención en el periodo"
    return color, " | ".join(parts)


def destacker_summary(data, gap_s):
    """Falta de paletas de una desapiladora en el periodo; None si no se leyeron sus señales."""
    episodes = data.get("destacker", [])
    valid = sum(d for kind, d, _ in episodes if kind == "cobertura_desapilado")
    jams = [d for kind, d, _ in episodes if kind == "atasco_desapilado"]
    if valid <= 0 and not jams:
        return None
    gaps = [(d, causes) for kind, d, causes in episodes if kind == "sin_paleta" and d > gap_s]
    total = sum(d for d, _ in gaps)
    by_cause = {name: sum(causes.get(name, 0.0) for _, causes in gaps)
                for name in DESTACKER_CAUSES}
    return {
        "starved_s": total,
        "pct": 100.0 * total / valid if valid > 0 else 0.0,
        "gaps": len(gaps),
        "shares": {name: 100.0 * value / total if total else 0.0
                   for name, value in by_cause.items()},
        "jams": jams,
    }


def bank_summary(data):
    """Totales de un banco en el periodo; None si no se leyeron sus señales."""
    valid = data.get("bank_valid", 0.0)
    events = data.get("bank", [])
    if valid <= 0 and not events:
        return None
    extracted = sum(quantity for kind, quantity, _ in events if kind == "extraida")
    returned = sum(quantity for kind, quantity, _ in events if kind == "devuelta")
    waits = [wait for kind, _, wait in events if kind == "extraida" and wait is not None]
    return {
        "extracted": extracted,
        "returned": returned,
        "extracted_h": extracted * 3600 / valid if valid > 0 else None,
        "returned_h": returned * 3600 / valid if valid > 0 else None,
        "wait_mean": sum(waits) / len(waits) if waits else None,
        "wait_max": max(waits, default=None),
    }


class HeatmapReader(QObject):
    finished = Signal(object)
    error = Signal(str)

    def __init__(self, path, start, end, maps=None, dwell_versions=None, block_versions=None):
        super().__init__()
        self.path = path
        self.start = start
        self.end = end
        self.dwell_versions = dwell_versions or {}
        self.block_versions = block_versions or {}
        self.plcs = [name for name, stations in (maps or {}).items() if stations]
        self.map_stations = {name for stations in (maps or {}).values() for name in stations}

    @Slot()
    def run(self):
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as conn:
                conn.execute("PRAGMA query_only=ON")
                conn.execute("BEGIN")
                last_start = (
                    datetime.fromisoformat(self.end) - timedelta(seconds=BUCKET_SECONDS)
                ).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

                # 1. Tiempos de ocupación / retención desde heatmap_buckets
                plc_filter = f"plc IN ({', '.join('?' * len(self.plcs))})"
                rows = conn.execute(f"""
                    SELECT station, SUM(valid_seconds), SUM(waiting_seconds)
                    FROM (
                        SELECT station, valid_seconds, waiting_seconds,
                            ROW_NUMBER() OVER (
                                PARTITION BY station, bucket_start
                                ORDER BY capture_started DESC, capture_id DESC
                            ) AS rank
                        FROM heatmap_buckets
                        WHERE {plc_filter} AND bucket_start >= ? AND bucket_start <= ?
                    )
                    WHERE rank = 1
                    GROUP BY station
                """, (*self.plcs, self.start, last_start))

                totals = {
                    station: {
                        "valid": float(valid or 0.0),
                        "occupied": float(waiting or 0.0),
                        "tx_seconds": 0.0,
                        "tx_count": 0,
                    }
                    for station, valid, waiting in rows
                }

                # 2. Tiempos reales de transferencia (800/801 -> 900 o unloading -> unloaded) desde events
                ev_rows = conn.execute(f"""
                    SELECT station, timestamp, sequence1, unloading, unloaded
                    FROM events
                    WHERE {plc_filter} AND entity = 'STATION'
                      AND timestamp >= ? AND timestamp <= ?
                    ORDER BY station, timestamp ASC
                """, (*self.plcs, self.start, self.end))

                tx_start_by_station = {}
                last_ts_by_station = {}

                for station, ts_str, seq1, unloading, unloaded in ev_rows:
                    if station not in self.map_stations:
                        continue
                    try:
                        ts = datetime.fromisoformat(ts_str)
                    except ValueError:
                        continue

                    last_ts_by_station[station] = ts
                    is_tx = (unloading == 1 and unloaded != 1) or (seq1 in (800, 801))
                    is_done = (unloaded == 1) or (seq1 in (900, 200))

                    if is_tx and station not in tx_start_by_station:
                        tx_start_by_station[station] = ts
                    elif is_done and station in tx_start_by_station:
                        dt = (ts - tx_start_by_station.pop(station)).total_seconds()
                        if 0 < dt <= 300.0:
                            entry = totals.setdefault(
                                station, {"valid": 0.0, "occupied": 0.0, "tx_seconds": 0.0, "tx_count": 0}
                            )
                            entry["tx_seconds"] += dt
                            entry["tx_count"] += 1

                # Si alguna estación quedó atascada en descarga al final de la ventana, acumular su tiempo abierto
                for station, start_ts in tx_start_by_station.items():
                    end_ts = last_ts_by_station.get(station, start_ts)
                    dt = (end_ts - start_ts).total_seconds()
                    if dt > 0:
                        entry = totals.setdefault(
                            station, {"valid": 0.0, "occupied": 0.0, "tx_seconds": 0.0, "tx_count": 0}
                        )
                        entry["tx_seconds"] += dt

                # 3. Episodios de las estaciones con regla de transferencia
                if conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='heatmap_episodes'"
                ).fetchone():
                    # Los tramos que cruzan el inicio del periodo cuentan recortados
                    overlapping = ", ".join(
                        f"'{kind}'" for kind in
                        ("cobertura", "cobertura_banco", *BLOCK_KINDS, *DESTACKER_KINDS))
                    episode_rows = conn.execute(f"""
                        SELECT plc, station, kind, duration_s, status, close_reason, rule_version,
                               start_ts, end_ts, state_seconds
                        FROM heatmap_episodes
                        WHERE start_ts <= ?
                          AND (start_ts >= ? OR (kind IN ({overlapping}) AND end_ts >= ?))
                    """, (self.end, self.start, self.start))
                    for (plc, station, kind, duration, status, reason, version,
                         start_ts, end_ts, state_seconds) in episode_rows:
                        blocking = kind in BLOCK_KINDS
                        destacking = kind in DESTACKER_KINDS
                        # No mezclar en una media estancias medidas con definiciones distintas
                        versions = self.block_versions if blocking else self.dwell_versions
                        if versions.get(station, version) != version and not destacking:
                            continue
                        entry = totals.setdefault(
                            station, {"valid": 0.0, "occupied": 0.0, "tx_seconds": 0.0, "tx_count": 0}
                        )
                        share = 1.0
                        if blocking or destacking or kind == "cobertura_banco":
                            if start_ts < self.start or end_ts > self.end:
                                clipped = max(0.0, (
                                    datetime.fromisoformat(min(end_ts, self.end))
                                    - datetime.fromisoformat(max(start_ts, self.start))
                                ).total_seconds())
                                share = clipped / duration if duration else 0.0
                                duration = clipped
                        if blocking:
                            entry.setdefault("block", []).append((kind, duration, start_ts))
                        elif destacking:
                            causes = {name: seconds * share
                                      for name, seconds in json.loads(state_seconds).items()}
                            entry.setdefault("destacker", []).append((kind, duration, causes))
                        elif kind == "cobertura_banco":
                            entry["bank_valid"] = entry.get("bank_valid", 0.0) + duration
                        else:
                            entry.setdefault("episodes", []).append(
                                (kind, duration, status, reason))

                if conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bank_events'"
                ).fetchone():
                    for bank, kind, quantity, wait in conn.execute(
                            "SELECT bank, kind, quantity, wait_s FROM bank_events "
                            "WHERE ts >= ? AND ts <= ?", (self.start, self.end)):
                        entry = totals.setdefault(
                            bank, {"valid": 0.0, "occupied": 0.0, "tx_seconds": 0.0, "tx_count": 0}
                        )
                        entry.setdefault("bank", []).append((kind, quantity, wait))

                self.finished.emit(totals)
        except (sqlite3.Error, ValueError, TypeError) as exc:
            self.error.emit(str(exc))


class HeatmapWindow(QMainWindow):
    def __init__(self, db_path, rules=(), pfd_path=None, base_time_s=5.0, maps=None,
                 block_rules=(), bank_rules=(), destacker_rules=()):
        super().__init__()
        self.db_path = db_path
        self.maps = maps or {}
        self.map_stations = {
            name: rule for stations in self.maps.values() for name, rule in stations.items()
        }
        self.rules = {rule.station: rule for _, rule in rules}
        self.block_rules = {rule.station: rule for _, rule in block_rules}
        self.banks = {rule.station: rule for _, rule in bank_rules}
        self.destackers = {rule.station: rule for _, rule in destacker_rules}
        self.live = {}
        self.thread = None
        self.reader = None
        self.period_seconds = 0.0
        self.last_totals = {}

        self.setWindowTitle("Mapa de calor: Ocupación y Tiempos de Transferencia")
        self.resize(1400, 900)
        self.setAttribute(Qt.WA_DeleteOnClose)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # --- Controles de tiempo ---
        controls = QHBoxLayout()
        now = QDateTime.currentDateTime()
        self.start = QDateTimeEdit(now.addSecs(-3600))
        self.end = QDateTimeEdit(now)
        for field in (self.start, self.end):
            field.setCalendarPopup(True)
            field.setDisplayFormat("yyyy-MM-dd HH:mm:ss")

        self.button = QPushButton("Calcular")
        self.button.clicked.connect(self.refresh)
        now_button = QPushButton("Ahora")
        now_button.clicked.connect(lambda: self.end.setDateTime(QDateTime.currentDateTime()))
        zoom_in = QPushButton("+")
        zoom_out = QPushButton("-")
        fit = QPushButton("Ajustar plano")

        for widget in (QLabel("Desde:"), self.start, QLabel("Hasta:"), self.end,
                       now_button, self.button, zoom_in, zoom_out, fit):
            controls.addWidget(widget)
        layout.addLayout(controls)

        # --- Controles de capa, modo y tiempo base ---
        selection = QHBoxLayout()
        self.layer = QComboBox()
        self.layer.addItem("Todas las capas", "todas")
        self.layer.addItem("Espera / Salida", "salida")
        self.layer.addItem("Acumulación SI", "acumulacion")

        self.mode_combo = QComboBox()
        if self.block_rules:
            self.mode_combo.addItem("Bloqueo (retención con destino libre) y atascos", "bloqueo")
        self.mode_combo.addItem("Conjunto (Ocupación + Transferencia)", "conjunto")
        self.mode_combo.addItem("Ocupación / Retención de estación", "ocupacion")
        self.mode_combo.addItem("Tiempo de transferencia entre estaciones", "transferencia")

        self.base_time_spin = QDoubleSpinBox()
        # Solo el bloqueo admite tiempo base 0; el resto usa 0.5 s como mínimo
        self.base_time_spin.setRange(0.0 if self.block_rules else 0.5, 60.0)
        self.base_time_spin.setSingleStep(0.5)
        self.base_time_spin.setValue(base_time_s)
        self.base_time_spin.setSuffix(" s")
        self.base_time_spin.setToolTip("Tiempo base esperado (Amarillo en 1x T_base, Rojo en >= 2x T_base)")
        if self.rules:
            self.base_time_spin.setToolTip(
                "Tiempo base esperado. Estaciones con regla: verde hasta 1x T_base, "
                "rojo en red_factor x T_base. En bloqueo se resta a cada retención."
            )
        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setRange(1.0, 100.0)
        self.scale_spin.setValue(15.0)
        self.scale_spin.setSuffix(" %")
        self.scale_spin.setToolTip("Porcentaje de bloqueo que se pinta en rojo")
        self.live_check = QCheckBox("En vivo")
        self.live_check.setEnabled(bool(self.rules))
        self.live_check.setChecked(bool(self.rules))

        self.station = QComboBox()

        selection.addWidget(QLabel("Capa:"))
        selection.addWidget(self.layer)
        selection.addWidget(QLabel("Modo:"))
        selection.addWidget(self.mode_combo)
        selection.addWidget(QLabel("Tiempo base:"))
        selection.addWidget(self.base_time_spin)
        selection.addWidget(QLabel("Bloqueo rojo en:"))
        selection.addWidget(self.scale_spin)
        selection.addWidget(QLabel("Estación:"))
        selection.addWidget(self.station)
        selection.addWidget(self.live_check)
        layout.addLayout(selection)

        self.status = QLabel("Selecciona un periodo y pulsa Calcular (gris = sin dato).")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        legend = (
            "Escala: Verde (nominal / <= 1x T_base) → Amarillo (1x T_base / 50% retención) → "
            "Rojo (>= 2x T_base / 100% retención)."
        )
        if self.rules:
            factors = ", ".join(sorted({f"{rule.red_factor:g}x" for rule in self.rules.values()}))
            dwell = sum(isinstance(rule, DwellRule) for rule in self.rules.values())
            legend = (
                f"{len(self.rules) - dwell} estaciones con regla de espera/transferencia y "
                f"{dwell} por permanencia de paleta: verde hasta 1x T_base, rojo desde "
                f"{factors} T_base. Gris: sin dato. Azul: posterior vacía, no disponible. "
                "Sin color: estación sin regla."
            )
        if self.block_rules:
            legend += (
                f"\nBloqueo: % del tiempo en automático con paleta retenida más allá del tiempo "
                f"base y destino libre; rojo directo si hay atasco (paleta en tránsito). "
                f"{len(self.block_rules)} estaciones evaluables; gris claro: no evaluable."
            )
        legend_label = QLabel(legend)
        legend_label.setWordWrap(True)
        layout.addWidget(legend_label)

        self.bank_table = self.destacker_table = None
        if self.banks:
            self.bank_title, self.bank_table, self.bank_button = self._toggle_table(
                layout, selection, "Bancos de reparación", len(self.banks),
                ["Banco", "LP", "Extraídas", "Extraídas/h", "Devueltas", "Devueltas/h",
                 "Espera media / máx.", "Petición"])
        if self.destackers:
            self.destacker_title, self.destacker_table, self.destacker_button = self._toggle_table(
                layout, selection, "Desapiladoras", len(self.destackers),
                ["Desapiladora", "Alimenta", "Sin paleta", "Huecos", "Sin pila", "Cargando",
                 "Desapilando", "Entregando", "Atascos"])

        self.scene = QGraphicsScene(self)
        self.view = QGraphicsView(self.scene)
        self.view.setDragMode(QGraphicsView.ScrollHandDrag)
        self.view.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        layout.addWidget(self.view)

        self.markers = {}
        if pfd_path:
            self.markers = render_xlsx_to_scene(
                xlsx_path=pfd_path,
                scene=self.scene,
                known_stations=(set(self.map_stations) | set(self.rules) | set(self.block_rules)
                                | set(self.banks) | set(self.destackers)),
                default_station_color=NO_DATA_GREY,
            )
        else:
            self.status.setText("La configuración de la planta no tiene un plano (pfd_xlsx).")
        cells = {}
        for name, marker in self.markers.items():
            for item in marker.items:
                cells.setdefault(id(item), (item, []))[1].append(name)
        self.cells = list(cells.values())
        
        
        self.layer.currentIndexChanged.connect(self.on_layer_changed)
        self.station.currentIndexChanged.connect(self.show_detail)
        self.mode_combo.currentIndexChanged.connect(self.recolor_markers)
        self.base_time_spin.valueChanged.connect(self.recolor_markers)
        self.scale_spin.valueChanged.connect(self.recolor_markers)
        self.start.dateTimeChanged.connect(self.period_changed)
        self.end.dateTimeChanged.connect(self.period_changed)

        self.on_layer_changed()
        self.now_button = now_button
        zoom_in.clicked.connect(lambda: self.view.scale(1.25, 1.25))
        zoom_out.clicked.connect(lambda: self.view.scale(0.8, 0.8))
        fit.clicked.connect(self.fit)
        QTimer.singleShot(0, self.fit)
        self.live_check.toggled.connect(self.recolor_markers)
        # Sin lecturas nuevas el color en vivo debe caducar a "sin dato"
        self.stale_timer = QTimer(self)
        self.stale_timer.timeout.connect(self.paint_live)
        self.stale_timer.start(500)
        if self.live_check.isChecked():
            self.recolor_markers()

    @staticmethod
    def _toggle_table(layout, buttons, text, rows, headers):
        """Tabla oculta por defecto para dejar el plano a la vista, con su botón."""
        title = QLabel()
        table = QTableWidget(rows, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setFixedHeight(30 + 24 * rows)
        for row in range(rows):
            table.setRowHeight(row, 24)
        button = QPushButton(text)
        button.setCheckable(True)
        for widget in (title, table):
            layout.addWidget(widget)
            widget.hide()
            button.toggled.connect(widget.setVisible)
        buttons.addWidget(button)
        return title, table, button

    def update_live(self, snapshots):
        self.live = dict(snapshots)
        self.paint_live()

    def _unruled(self, name):
        """En plantas con reglas, las estaciones sin regla no se colorean."""
        return bool(self.rules) and name not in self.rules

    def _base_time(self, mode):
        value = self.base_time_spin.value()
        return value if mode == "bloqueo" else max(value, 0.5)

    def _paint_block(self, name, marker, live):
        base_time_s = self.base_time_spin.value()
        if name not in self.block_rules:
            color, text = NOT_EVALUABLE_GREY, "bloqueo no evaluable (ver otros modos)"
        elif live:
            snapshot, received = self.live.get(("bloqueo", name), (None, 0.0))
            if snapshot is None or time.monotonic() - received > snapshot["max_gap_s"] + 1:
                color, text = NO_DATA_GREY, "sin dato"
            else:
                color, text = block_live_style(snapshot, base_time_s)
        else:
            color, text = block_history_style(
                self.last_totals.get(name, {}).get("block", []), base_time_s,
                self.scale_spin.value())
        if name in self.block_rules and not self.block_rules[name].next:
            text += " | sin destino identificado: solo cuenta la paleta en tránsito"
        marker.setBrush(QBrush(color))
        marker.setToolTip(f"{name} | {text} | base: {base_time_s:.1f}s")

    def _block_status(self):
        base_time_s = self.base_time_spin.value()
        summary = {name: block_history(self.last_totals.get(name, {}).get("block", []), base_time_s)
                   for name in self.block_rules}
        measured = {name: data for name, data in summary.items() if data["valid"] > 0}
        blocked = sorted((n for n, d in measured.items() if d["pct"] >= 0.5),
                         key=lambda n: -measured[n]["pct"])[:6]
        jams = sorted((n for n, d in summary.items() if d["jams"]),
                      key=lambda n: -max(s for s, _ in summary[n]["jams"]))[:6]
        return (
            f"{len(measured)} de {len(self.block_rules)} estaciones evaluables con datos. "
            f"Tiempo base: {base_time_s:.1f} s. Más bloqueadas: "
            + (", ".join(f"{n} {measured[n]['pct']:.1f}%" for n in blocked) or "ninguna")
            + ". Atascos: "
            + (", ".join(f"{n} {max(s for s, _ in summary[n]['jams']):.0f}s" for n in jams)
               or "ninguno") + "."
        )

    def paint_live(self):
        if not self.live_check.isChecked():
            return
        mode = self.mode_combo.currentData()
        base_time_s = self._base_time(mode)
        for name, marker in self.markers.items():
            if mode == "bloqueo":
                self._paint_block(name, marker, live=True)
                continue
            if self._unruled(name):
                marker.setBrush(QBrush(Qt.NoBrush))
                marker.setToolTip(f"{name}: sin regla")
                continue
            snapshot, received = self.live.get(name, (None, 0.0))
            # Margen de un segundo para no parpadear entre dos ciclos
            if snapshot is None or time.monotonic() - received > snapshot["max_gap_s"] + 1:
                color, text = NO_DATA_GREY, "sin dato"
            else:
                color, text = live_style(snapshot, mode, base_time_s)
            marker.setBrush(QBrush(color))
            marker.setToolTip(f"{name}: {text}")
        self.paint_cells()
        self.status.setText(
            f"En vivo | {self.mode_combo.currentText()} | Tiempo base: {base_time_s:.1f} s. "
            "Pulsa Calcular para consultar un periodo."
        )
        self.show_detail()

    def fit(self):
        self.view.fitInView(self.scene.itemsBoundingRect(), Qt.KeepAspectRatio)

    def on_layer_changed(self):
        layer = self.layer.currentData()
        self.station.clear()
        visible_names = []
        for name, marker in self.markers.items():
            # Las estaciones sin capa definida se muestran siempre
            rule = self.map_stations.get(name)
            visible = layer == "todas" or rule is None or rule.layer == layer
            marker.setVisible(visible)
            if visible:
                visible_names.append(name)
        for name in sorted(visible_names):
            self.station.addItem(name)
        self.paint_cells()
        self.show_detail()


    def show_detail(self):
        name = self.station.currentText()
        self.detail.setText(self.markers[name].toolTip() if name else "")

    def clear_results(self):
        self.last_totals = {}
        for name, marker in self.markers.items():
            if self._unruled(name):
                marker.setBrush(QBrush(Qt.NoBrush))
                marker.setToolTip(f"{name}: sin regla")
            else:
                marker.setBrush(QBrush(NO_DATA_GREY))
                marker.setToolTip(f"{name}: sin datos calculados aún")
        self.paint_live()
        self.paint_cells()
        self.show_detail()

    def _paint_banks(self):
        live = self.live_check.isChecked()
        self.bank_title.setText(
            "Bancos de reparación: " + ("en vivo, desde que se conectó" if live
                                        else "periodo seleccionado"))
        for row, (name, rule) in enumerate(sorted(self.banks.items())):
            rates = waits = request = "-"
            extracted = returned = "sin dato"
            if live:
                snapshot, received = self.live.get(("banco", name), (None, 0.0))
                if snapshot and time.monotonic() - received <= snapshot["max_gap_s"] + 1:
                    if snapshot["status"] != "sin_dato":
                        extracted, returned = str(snapshot["extracted"]), str(snapshot["returned"])
                        waiting = snapshot["waiting_s"]
                        request = ("no" if not snapshot["requested"] else
                                   "sí" if waiting is None else f"sí, {waiting:.0f}s")
                extracted_h = returned_h = rates
            else:
                data = bank_summary(self.last_totals.get(name, {}))
                extracted_h = returned_h = rates
                if data:
                    extracted, returned = str(data["extracted"]), str(data["returned"])
                    if data["extracted_h"] is not None:
                        extracted_h = f"{data['extracted_h']:.0f}"
                        returned_h = f"{data['returned_h']:.0f}"
                    if data["wait_mean"] is not None:
                        waits = f"{data['wait_mean']:.0f}s / {data['wait_max']:.0f}s"
            values = [name, rule.lp, extracted, extracted_h, returned, returned_h, waits, request]
            for column, value in enumerate(values):
                self.bank_table.setItem(row, column, QTableWidgetItem(value))
            marker = self.markers.get(name)
            if marker:
                marker.setBrush(QBrush(NOT_EVALUABLE_GREY))
                marker.setToolTip(f"{name} | extraídas: {extracted} | devueltas: {returned}")

    def _paint_destackers(self):
        live = self.live_check.isChecked()
        self.destacker_title.setText(
            "Desapiladoras: " + ("situación actual" if live else "periodo seleccionado")
            + " · sin paleta = salida vacía más del hueco normal")
        for row, (name, rule) in enumerate(sorted(self.destackers.items())):
            values = [name, rule.next] + ["-"] * 7
            color, text = NO_DATA_GREY, "sin dato"
            if live:
                snapshot, received = self.live.get(("desapilador", name), (None, 0.0))
                if snapshot and time.monotonic() - received <= snapshot["max_gap_s"] + 1:
                    color, text = DEFAULT_GREEN, "alimentando"
                    if snapshot["status"] == "sin_dato":
                        color, text = NO_DATA_GREY, "sin dato"
                    elif snapshot["status"] == "fuera_auto":
                        color, text = OUT_OF_AUTO_GREY, LIVE_LABELS["fuera_auto"]
                    elif (snapshot["gap_s"] or 0) > rule.gap_s:
                        cause = (snapshot["cause"] or "").replace("_", " ")
                        color, text = severity_color(0.5), (
                            f"sin paleta {snapshot['gap_s']:.0f}s ({cause})")
                    if (snapshot["jam_s"] or 0) >= rule.jam_s:
                        color, text = severity_color(1.0), f"ATASCO {snapshot['jam_s']:.0f}s"
                values[2] = text
            else:
                data = destacker_summary(self.last_totals.get(name, {}), rule.gap_s)
                if data:
                    jams = data["jams"]
                    color = severity_color(
                        1.0 if jams else min(1.0, data["pct"] / self.scale_spin.value()))
                    text = f"sin paleta {data['pct']:.0f}% | atascos: {len(jams)}"
                    values[2:] = [
                        f"{data['starved_s'] / 60:.1f} min ({data['pct']:.0f}%)",
                        str(data["gaps"]),
                        *(f"{data['shares'][cause]:.0f}%" for cause in DESTACKER_CAUSES),
                        f"{len(jams)}, máx. {max(jams):.0f}s" if jams else "0"]
                else:
                    values[2] = "sin dato"
            for column, value in enumerate(values):
                self.destacker_table.setItem(row, column, QTableWidgetItem(value))
            marker = self.markers.get(name)
            if marker:
                marker.setBrush(QBrush(color))
                marker.setToolTip(f"{name} | {text}")

    def paint_cells(self):
        """Cada celda toma el peor color de las estaciones fusionadas en ella."""
        if self.bank_table is not None:
            self._paint_banks()
        if self.destacker_table is not None:
            self._paint_destackers()
        for item, names in self.cells:
            markers = [self.markers[name] for name in names]
            visible = [marker for marker in markers if marker.isVisible()]
            item.setVisible(bool(visible))
            if visible:
                item.setBrush(max((marker.brush() for marker in visible), key=color_rank))
                item.setToolTip("\n".join(marker.toolTip() for marker in visible))

    def period_changed(self):
        self.clear_results()
        self.status.setText("Periodo modificado; pulsa Calcular.")

    def refresh(self):
        start = self.start.dateTime().toPython()
        end = self.end.dateTime().toPython()
        self.live_check.setChecked(False)
        self.clear_results()
        if start >= end:
            self.status.setText("El inicio debe ser anterior al final.")
            return
        self.period_seconds = (end - start).total_seconds()
        self.button.setEnabled(False)
        self.now_button.setEnabled(False)
        self.start.setEnabled(False)
        self.end.setEnabled(False)
        self.status.setText("Calculando...")
        self.thread = QThread(self)
        self.reader = HeatmapReader(
            self.db_path,
            start.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            end.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            self.maps,
            {name: rule.version for name, rule in self.rules.items()
             if isinstance(rule, DwellRule)},
            {name: rule.version for name, rule in self.block_rules.items()},
        )
        self.reader.moveToThread(self.thread)
        self.thread.started.connect(self.reader.run)
        self.reader.finished.connect(self.on_result)
        self.reader.error.connect(self.on_error)
        self.reader.finished.connect(self.thread.quit)
        self.reader.error.connect(self.thread.quit)
        self.thread.finished.connect(self.reader.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.finished.connect(self.on_finished)
        self.thread.start()

    @Slot(object)
    def on_result(self, totals):
        self.last_totals = totals or {}
        self.recolor_markers()

    def recolor_markers(self):
        mode = self.mode_combo.currentData()
        base_time_s = self._base_time(mode)
        calculated = 0
        self.scale_spin.setEnabled(mode == "bloqueo")

        if self.live_check.isChecked():
            self.paint_live()
            return

        if mode == "bloqueo":
            for name, marker in self.markers.items():
                self._paint_block(name, marker, live=False)
            if self.last_totals:
                self.status.setText(self._block_status())
            self.paint_cells()
            self.show_detail()
            return

        for name, marker in self.markers.items():
            data = self.last_totals.get(name)
            rule = self.rules.get(name)
            if rule:
                episodes = (data or {}).get("episodes", [])
                style = dwell_history_style if isinstance(rule, DwellRule) else history_style
                # Solo cuentan las lecturas de las señales de la propia regla
                read_ok = any(episode[0] == "cobertura" for episode in episodes)
                color, text = style(episodes, read_ok, mode, base_time_s, rule.red_factor)
                calculated += read_ok
                marker.setBrush(QBrush(color))
                marker.setToolTip(f"{name} | {text} | base: {base_time_s:.1f}s")
                continue
            if self._unruled(name):
                marker.setBrush(QBrush(Qt.NoBrush))
                marker.setToolTip(f"{name}: sin regla")
                continue
            if not data or (data["valid"] <= 0 and data["tx_seconds"] <= 0):
                marker.setBrush(QBrush(NO_DATA_GREY))
                marker.setToolTip(f"{name}: sin dato en el periodo")
                continue

            calculated += 1
            valid = data["valid"]
            occupied = data["occupied"]
            tx_sec = data["tx_seconds"]
            tx_cnt = data["tx_count"]

            severity = compute_station_severity(
                mode=mode,
                base_time_s=base_time_s,
                valid_seconds=valid,
                occupied_seconds=occupied,
                transfer_seconds=tx_sec,
                transfer_count=tx_cnt,
            )
            r, g, b = severity_to_rgb(severity)
            fill = QColor(r, g, b, 190)
            marker.setBrush(QBrush(fill))

            occ_pct = (100.0 * occupied / valid) if valid > 0 else 0.0
            avg_tx = (tx_sec / tx_cnt) if tx_cnt > 0 else tx_sec
            marker.setToolTip(
                f"{name} | Severidad: {severity * 100:.0f}% | "
                f"Ocupación/Retención: {occ_pct:.1f}% ({occupied:.1f}s / {valid:.1f}s) | "
                f"Transferencia media: {avg_tx:.2f}s ({tx_cnt} ciclos, base: {base_time_s:.1f}s)"
            )

        if self.last_totals:
            total = len(self.rules) if self.rules else len(self.map_stations)
            label = "con regla y datos" if self.rules else "con actividad registrada"
            self.status.setText(
                f"{calculated} de {total} estaciones {label}. "
                f"Modo: {self.mode_combo.currentText()} | Tiempo base: {base_time_s:.1f} s."
            )
        self.paint_cells()
        self.show_detail()

    @Slot(str)
    def on_error(self, message):
        self.status.setText(f"Error al calcular el mapa: {message}")

    @Slot()
    def on_finished(self):
        self.thread = None
        self.reader = None
        self.button.setEnabled(True)
        self.now_button.setEnabled(True)
        self.start.setEnabled(True)
        self.end.setEnabled(True)

    def closeEvent(self, event):
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait()
        event.accept()

