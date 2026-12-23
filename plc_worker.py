import time
from threading import Event
from PySide6.QtCore import QObject, Signal
from pycomm3 import LogixDriver


class PLCWorker(QObject):
    # =============================
    # SEÑALES
    # =============================
    data_read = Signal(str, dict, float, str)  # plc_name, values, latency_ms, timestamp
    error = Signal(str, str)                   # plc_name, message
    status_changed = Signal(bool)              # conectado / desconectado

    def __init__(self, plc):
        super().__init__()
        self.plc_def = plc          # SOLO definición (config, tags, groups)
        self._running = True
        self._stop_event = Event()
        self._connected = None
        self._plc = None            # LogixDriver PyComm3 (solo en este hilo)
        self._last_read_errors = {}

        # Cache de nombres de tags (no se recalcula cada ciclo)
        self._tag_names = [tag.name for tag in self.plc_def.tags]
        self._groups = {
            group: [tag.name for tag in self.plc_def.tags if tag.poll_group == group]
            for group in ("fast", "slow")
        }
        fast_zones = {
            station.zone for station in self.plc_def.stations
            if station.poll_group == "fast" and station.zone
            and "Sequence1" in station.fields
        }
        zone_tags = {
            field.tag
            for station in self.plc_def.stations if station.name in fast_zones
            for name, field in station.fields.items() if name in ("AutoOn", "AutoRun")
        }
        zone_ok_zones = {
            station.zone for station in self.plc_def.stations
            if station.name in self.plc_def.map_stations
            and "zone_ok" in self.plc_def.map_stations[station.name].required
            and station.poll_group == "fast" and station.zone
        }
        zone_tags.update(
            field.tag
            for station in self.plc_def.stations if station.name in zone_ok_zones
            for name, field in station.fields.items() if name == "ZoneOK"
        )
        stations_by_name = {station.name: station for station in self.plc_def.stations}
        zone_tags.update(
            stations_by_name[station].fields[field].tag
            for rule in (*self.plc_def.transfer_rules, *self.plc_def.block_rules,
                         *self.plc_def.bank_rules, *self.plc_def.destacker_rules)
            for station, field in rule.inputs()
        )
        self._groups["slow"] = [
            tag for tag in self._groups["slow"] if tag not in zone_tags
        ]
        self._groups["fast"] = [
            tag for tag in self._groups["fast"] if tag not in zone_tags
        ]
        self._groups["fast"].extend(
            tag.name for tag in self.plc_def.tags
            if tag.name in zone_tags and tag.name not in self._groups["fast"]
        )
        self._groups = {group: tags for group, tags in self._groups.items() if tags}

    def stop(self):
        self._running = False
        self._stop_event.set()

    @staticmethod
    def _timestamp():
        now = time.time()
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + f".{int((now % 1) * 1000):03d}"

    # ==================================================
    # CREAR Y ABRIR CONEXIÓN PYCOMM3 (SIEMPRE EN ESTE HILO)
    # ==================================================
    def _create_plc(self):
        path = f"{self.plc_def.ip}/{self.plc_def.slot}" if self.plc_def.slot else self.plc_def.ip
        timeout_s = getattr(self.plc_def, "timeout_ms", 1000) / 1000.0
        plc = LogixDriver(
            path,
            init_tags=True,
            init_program_tags=False,
            socket_timeout=timeout_s,
        )
        plc.open()
        return plc

    def _close_plc(self):
        if self._plc is not None:
            try:
                self._plc.close()
            except Exception:
                pass
            self._plc = None

    def run(self):
        print(f"[WORKER] Iniciado para PLC {self.plc_def.name}")

        if not self._groups:
            self.error.emit(self.plc_def.name, "No hay tags habilitados para lectura")
            return

        next_due = {group: 0.0 for group in self._groups}

        while self._running:
            start = time.perf_counter()
            due = [group for group, deadline in next_due.items() if start >= deadline]
            if not due:
                self._stop_event.wait(max(0.0, min(next_due.values()) - start))
                continue

            requested_tags = [tag for group in due for tag in self._groups[group]]
            values = {tag: None for tag in requested_tags}
            ok_reads = 0

            try:
                if self._plc is None:
                    self._plc = self._create_plc()

                # PyComm3 empaqueta todos los tags en 1 sola petición CIP
                results = self._plc.read(*requested_tags)

                # Si solo hay 1 tag devuelve un objeto Tag; si hay varios devuelve list[Tag]
                if not isinstance(results, list):
                    results = [results]

                errors = {tag: "sin respuesta" for tag in requested_tags}
                for res in results:
                    if res is None or res.tag not in values:
                        continue
                    if res.error is None:
                        values[res.tag] = res.value
                        errors.pop(res.tag, None)
                        ok_reads += 1
                    else:
                        errors[res.tag] = str(res.error)

                previous_errors = {
                    tag: self._last_read_errors[tag]
                    for tag in requested_tags if tag in self._last_read_errors
                }
                if errors != previous_errors:
                    if errors:
                        details = ", ".join(
                            f"{tag}: {status}" for tag, status in list(errors.items())[:5]
                        )
                        self.error.emit(
                            self.plc_def.name,
                            f"{len(errors)} lectura(s) fallidas: {details}",
                        )
                    for tag in requested_tags:
                        self._last_read_errors.pop(tag, None)
                    self._last_read_errors.update(errors)

                latency = (time.perf_counter() - start) * 1000
                connected_now = ok_reads > 0

                if connected_now != self._connected:
                    self._connected = connected_now
                    self.status_changed.emit(connected_now)

                if not connected_now:
                    values = {tag: None for tag in self._tag_names}
                self.data_read.emit(self.plc_def.name, values, latency, self._timestamp())

            except Exception as e:
                # Error grave de socket/CIP -> reset completo para reconectar en el siguiente ciclo
                if self._connected is not False:
                    self._connected = False
                    self.status_changed.emit(False)

                self.error.emit(self.plc_def.name, str(e))
                self.data_read.emit(
                    self.plc_def.name,
                    {tag: None for tag in self._tag_names},
                    (time.perf_counter() - start) * 1000,
                    self._timestamp(),
                )

                self._close_plc()
                self._last_read_errors.clear()

            finished = time.perf_counter()
            for group in due:
                interval_ms = (
                    self.plc_def.refresh_ms if group == "fast" else self.plc_def.slow_refresh_ms
                )
                next_due[group] = finished + interval_ms / 1000

        self._close_plc()
        print(f"[WORKER] Finalizado para PLC {self.plc_def.name}")
