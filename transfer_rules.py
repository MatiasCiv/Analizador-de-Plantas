"""Motor de episodios de espera y transferencia definido por el JSON de planta."""
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class TransferRule:
    id: str
    station: str
    previous: str
    next: str
    zone: str
    version: int = 1
    zone_fields: tuple = ("AutoOn", "ZoneOK")
    occupied_states: tuple = (1, 2, 3)
    discrepancy_states: tuple = (1, 3)
    empty_states: tuple = (0,)
    start_sequences: tuple = (800,)
    active_sequences: tuple = (800, 801)
    confirm_station: str = "next"
    confirm_field: str = "Loaded"
    confirm_values: tuple = (True,)
    # Para confirmaciones demasiado breves para el sondeo: salir de
    # active_sequences sin ir a reset_sequences también completa la transferencia.
    complete_on_exit: bool = False
    reset_sequences: tuple = (0, 100)
    red_factor: float = 3.0

    @property
    def confirm_name(self):
        return getattr(self, self.confirm_station)

    def inputs(self):
        """Pares (estación, field) que la regla necesita en cada ciclo rápido."""
        return (
            (self.previous, "State"),
            (self.station, "State"),
            (self.station, "Sequence1"),
            (self.next, "State"),
            (self.next, "RedyToLoad"),
            (self.confirm_name, self.confirm_field),
            *((self.zone, field) for field in self.zone_fields),
        )

    def tracker(self, plc_name):
        return RuleTracker(plc_name, self)


@dataclass(frozen=True)
class DwellRule:
    """Permanencia de paleta, para estaciones que no admiten regla de transferencia."""
    id: str
    station: str
    zone: str
    presence_fields: tuple = ("PalletPresent",)
    # Valores que significan "hay paleta": True en un BOOL, [1, 2] en STATE (fotocélula)
    presence_values: tuple = (True,)
    zone_fields: tuple = ("AutoOn", "ZoneOK")
    version: int = 1
    red_factor: float = 3.0

    def inputs(self):
        return (
            *((self.station, field) for field in self.presence_fields),
            *((self.zone, field) for field in self.zone_fields),
        )

    def tracker(self, plc_name):
        return DwellTracker(plc_name, self)


@dataclass(frozen=True)
class BlockRule:
    """Retención: hay paleta y un destino vacío y listo, o la paleta quedó en tránsito."""
    id: str
    station: str
    next: tuple
    zone: str
    zone_fields: tuple = ("AutoOn", "ZoneOK")
    # Destinos sin READY2LOAD: basta con que estén vacíos
    without_ready: tuple = ()
    # Destinos sin STATE (p. ej. norias): libres solo según READY2LOAD
    without_state: tuple = ()
    occupied_states: tuple = (1, 2, 3)
    pallet_states: tuple = (1, 2)
    transit_states: tuple = (3,)
    empty_states: tuple = (0,)
    jam_s: float = 10.0
    version: int = 1

    def inputs(self):
        return (
            (self.station, "State"),
            *((name, "State") for name in self.next if name not in self.without_state),
            *((name, "RedyToLoad") for name in self.next if name not in self.without_ready),
            *((self.zone, field) for field in self.zone_fields),
        )

    def tracker(self, plc_name):
        return BlockTracker(plc_name, self)


@dataclass(frozen=True)
class DestackerRule:
    """Falta de paletas a la salida de una desapiladora y el paso en que estaba."""
    id: str
    station: str
    next: str
    zone: str
    next_zone: str
    zone_fields: tuple = ("AutoRun",)
    next_zone_fields: tuple = ("AutoOn", "ZoneOK")
    supply_steps: tuple = (200,)
    loading_steps: tuple = (300, 350, 500)
    work_steps: tuple = (600, 605, 606, 610, 620, 630, 800)
    delivery_steps: tuple = (640, 700, 810, 900)
    empty_states: tuple = (0,)
    gap_s: float = 10.0
    jam_s: float = 15.0
    version: int = 1

    def inputs(self):
        return (
            (self.station, "Sequence1"),
            (self.next, "State"),
            *((self.zone, field) for field in self.zone_fields),
            *((self.next_zone, field) for field in self.next_zone_fields),
        )

    def cause(self, step):
        for name, steps in (("sin_pila", self.supply_steps), ("cargando", self.loading_steps),
                            ("desapilando", self.work_steps), ("entregando", self.delivery_steps)):
            if step in steps:
                return name
        return "otro"

    def tracker(self, plc_name):
        return DestackerTracker(plc_name, self)


BANK_FIELDS = ("BankRequest", "BankReturned", "BankReturnedPrevious")


@dataclass(frozen=True)
class BankRule:
    """Banco de reparación: extracciones por su petición y devoluciones por su contador."""
    id: str
    station: str
    lp: str = ""
    zone: str = None
    version: int = 1

    def inputs(self):
        return tuple((self.station, field) for field in BANK_FIELDS)

    def tracker(self, plc_name):
        return BankTracker(plc_name, self)


def wait_severity(seconds, base_s, red_factor):
    """0 hasta el tiempo base, lineal hasta 1 en red_factor veces el tiempo base."""
    return min(1.0, max(0.0, (seconds - base_s) / (base_s * (red_factor - 1))))


def _text(timestamp):
    return timestamp.isoformat(" ", timespec="milliseconds")


class RuleTracker:
    def __init__(self, plc_name, rule):
        self.plc_name = plc_name
        self.rule = rule
        self.last_ts = None
        self.open = {}
        # None significa que la condición anterior no se observó
        self.previous = {"ocupacion": None, "espera": None, "discrepancia": None,
                         "cobertura": None}
        self.previous_sequence = None
        self.confirm_armed = False
        self.last_transfer_s = None
        self.last_transfer_inferred = False

    def update(self, timestamp, read, max_gap_s):
        """
        read(estación, field) devuelve el valor de este ciclo o None.
        Devuelve (filas de episodios a guardar, estado en vivo).
        """
        rule = self.rule
        if self.last_ts is not None and timestamp <= self.last_ts:
            return [], None
        rows = []
        if self.last_ts is not None and (timestamp - self.last_ts).total_seconds() > max_gap_s:
            self._interrupt(rows, "hueco")

        mode = self._zone_mode(read)

        known_states = rule.occupied_states + rule.empty_states

        def state_of(station):
            value = read(station, "State")
            return value if value in known_states else None

        previous = state_of(rule.previous)
        current = state_of(rule.station)
        following = state_of(rule.next)
        ready = read(rule.next, "RedyToLoad")
        occupied = None if mode or current is None else current in rule.occupied_states
        discrepancy = None if mode or current is None else current in rule.discrepancy_states
        waiting = None
        status = mode or "sin_dato"
        if not mode and None not in (previous, current, following, ready):
            blocked = (previous in rule.occupied_states and current in rule.occupied_states
                       and following in rule.empty_states)
            waiting = blocked and bool(ready)
            status = "espera" if waiting else "vacia_no_disponible" if blocked else "sin_condicion"

        for kind, condition in (("ocupacion", occupied), ("espera", waiting),
                                ("discrepancia", discrepancy)):
            self._condition(rows, kind, condition, timestamp, current, mode or "sin_dato")
        transfer_status = self._transfer(rows, timestamp, read, mode)
        self._coverage(rows, timestamp, mode, (
            previous, current, following, ready, read(rule.station, "Sequence1"),
            read(rule.confirm_name, rule.confirm_field),
        ))
        self.last_ts = timestamp

        open_wait = self.open.get("espera")
        open_transfer = self.open.get("transferencia")
        snapshot = {
            "station": rule.station,
            "status": status,
            "state": current,
            "wait_s": open_wait["duration_s"] if open_wait else None,
            "transfer_status": transfer_status,
            "transfer_s": open_transfer["duration_s"] if open_transfer else None,
            "last_transfer_s": self.last_transfer_s,
            "last_transfer_inferred": self.last_transfer_inferred,
            "red_factor": rule.red_factor,
            "max_gap_s": max_gap_s,
        }
        return rows, snapshot

    def _coverage(self, rows, timestamp, mode, values):
        """Tramos en los que la regla pudo evaluarse: sin ellos no hay verde en el histórico."""
        complete = not mode and None not in values
        self._condition(rows, "cobertura", True if complete else None, timestamp, "leida",
                        mode or "sin_dato")

    def _zone_mode(self, read):
        """None si la zona está en el modo exigido; si no, el motivo de exclusión."""
        values = [read(self.rule.zone, field) for field in self.rule.zone_fields]
        if any(value is None for value in values):
            return "sin_dato"
        return None if all(values) else "fuera_auto"

    def _new_episode(self, kind, timestamp, start_known):
        return {
            "plc": self.plc_name, "rule_id": self.rule.id, "rule_version": self.rule.version,
            "station": self.rule.station, "kind": kind, "start_ts": _text(timestamp),
            "start": timestamp, "end_ts": _text(timestamp), "duration_s": 0.0,
            "start_known": int(start_known), "status": "abierto", "close_reason": None,
            "states": {},
        }

    @staticmethod
    def _extend(episode, timestamp):
        episode["end_ts"] = _text(timestamp)
        episode["duration_s"] = (timestamp - episode["start"]).total_seconds()

    @staticmethod
    def _row(episode):
        row = {key: value for key, value in episode.items()
               if key not in ("start", "states", "last_state")}
        row["state_seconds"] = json.dumps(episode["states"])
        return row

    def _close(self, rows, kind, status, reason=None):
        episode = self.open.pop(kind)
        episode["status"] = status
        episode["close_reason"] = reason
        rows.append(self._row(episode))
        return episode

    def _interrupt(self, rows, reason):
        for kind in list(self.open):
            self._close(rows, kind, "incompleto" if kind == "transferencia" else "interrumpido", reason)
        self.previous = dict.fromkeys(self.previous)
        self.previous_sequence = None

    def _condition(self, rows, kind, condition, timestamp, state, unknown_reason):
        episode = self.open.get(kind)
        if condition is None:
            # El tiempo termina en la última muestra válida: no se extrapola
            if episode:
                self._close(rows, kind, "interrumpido", unknown_reason)
        else:
            if episode:
                seconds = (timestamp - self.last_ts).total_seconds()
                key = str(episode["last_state"])
                episode["states"][key] = episode["states"].get(key, 0.0) + seconds
                self._extend(episode, timestamp)
            elif condition:
                episode = self.open[kind] = self._new_episode(
                    kind, timestamp, self.previous[kind] is False,
                )
            if condition:
                episode["last_state"] = state
                rows.append(self._row(episode))
            elif episode:
                self._close(rows, kind, "completo" if episode["start_known"] else "parcial")
        self.previous[kind] = condition

    def _complete(self, rows, inferred_reason=None):
        """inferred_reason es None cuando se ha observado la señal de confirmación."""
        episode = self.open["transferencia"]
        if not episode["start_known"]:
            self._close(rows, "transferencia", "incompleto", "inicio_no_observado")
            return
        self.last_transfer_s = episode["duration_s"]
        self.last_transfer_inferred = inferred_reason is not None
        self._close(rows, "transferencia", "completo", inferred_reason)

    def _transfer(self, rows, timestamp, read, mode):
        rule = self.rule
        sequence = read(rule.station, "Sequence1")
        confirm = read(rule.confirm_name, rule.confirm_field)
        episode = self.open.get("transferencia")
        if mode or sequence is None or confirm is None:
            reason = mode or "sin_dato"
            if episode:
                self._close(rows, "transferencia", "incompleto", reason)
            self.previous_sequence = None
            return reason

        active = sequence in rule.active_sequences
        confirmed = confirm in rule.confirm_values
        if episode:
            self._extend(episode, timestamp)
            if confirmed and self.confirm_armed:
                self._complete(rows)
            elif not active:
                if not rule.complete_on_exit:
                    self._close(rows, "transferencia", "incompleto", "sin_confirmacion")
                elif sequence in rule.reset_sequences:
                    self._close(rows, "transferencia", "incompleto", "reinicio")
                else:
                    supported = read(rule.next, "State") in rule.occupied_states
                    self._complete(
                        rows, "por_secuencia" if supported else "por_secuencia_sin_apoyo")
            else:
                self.confirm_armed = self.confirm_armed or not confirmed
                rows.append(self._row(episode))
        elif active and self.previous_sequence not in rule.active_sequences:
            start_known = self.previous_sequence is not None and sequence in rule.start_sequences
            episode = self.open["transferencia"] = self._new_episode(
                "transferencia", timestamp, start_known,
            )
            # Una confirmación ya activa al empezar no confirma esta transferencia
            self.confirm_armed = not confirmed
            rows.append(self._row(episode))
        self.previous_sequence = sequence
        return "en_curso" if "transferencia" in self.open else "sin_transferencia"


class DwellTracker(RuleTracker):
    """Mide cuánto permanece una paleta: cualquiera de las señales de presencia activa."""

    def __init__(self, plc_name, rule):
        super().__init__(plc_name, rule)
        self.previous = {"permanencia": None, "cobertura": None}

    def update(self, timestamp, read, max_gap_s):
        rule = self.rule
        if self.last_ts is not None and timestamp <= self.last_ts:
            return [], None
        rows = []
        if self.last_ts is not None and (timestamp - self.last_ts).total_seconds() > max_gap_s:
            self._interrupt(rows, "hueco")

        mode = self._zone_mode(read)
        present = [read(rule.station, field) for field in rule.presence_fields]
        occupied = None
        if not mode:
            if any(value in rule.presence_values for value in present):
                occupied = True
            elif all(value is not None for value in present):
                occupied = False
        self._condition(rows, "permanencia", occupied, timestamp, "ocupada", mode or "sin_dato")
        self._coverage(rows, timestamp, mode, (occupied,))
        self.last_ts = timestamp

        episode = self.open.get("permanencia")
        status = mode or {True: "ocupada", False: "libre", None: "sin_dato"}[occupied]
        return rows, {
            "station": rule.station,
            "kind": "permanencia",
            "status": status,
            "dwell_s": episode["duration_s"] if episode else None,
            "red_factor": rule.red_factor,
            "max_gap_s": max_gap_s,
        }


class BlockTracker(RuleTracker):
    """Guarda cada retención completa; el tiempo base se resta al consultar."""

    KINDS = ("bloqueo", "atasco", "paso", "con_paleta", "cobertura_bloqueo")

    def __init__(self, plc_name, rule):
        super().__init__(plc_name, rule)
        self.previous = dict.fromkeys(self.KINDS)

    def _blocked(self, state, read):
        rule = self.rule
        if state not in rule.occupied_states:
            return False
        in_transit = state in rule.transit_states
        if not rule.next:
            return in_transit
        for name in rule.next:
            if name not in rule.without_state:
                if read(name, "State") not in rule.empty_states:
                    continue
                if in_transit or name in rule.without_ready:
                    return True
            elif in_transit:
                return True
            if name not in rule.without_ready and read(name, "RedyToLoad"):
                return True
        return False

    def update(self, timestamp, read, max_gap_s):
        rule = self.rule
        if self.last_ts is not None and timestamp <= self.last_ts:
            return [], None
        rows = []
        if self.last_ts is not None and (timestamp - self.last_ts).total_seconds() > max_gap_s:
            self._interrupt(rows, "hueco")

        mode = self._zone_mode(read)
        state = None if mode else read(rule.station, "State")
        if state not in (0, 1, 2, 3):
            state = None
        # Si falta cualquier señal no se evalúa: contar solo parte dejaría la estación en verde
        complete = state is not None and all(
            read(station, field) is not None for station, field in rule.inputs())
        blocked = self._blocked(state, read) if complete else None
        conditions = {
            "bloqueo": blocked,
            "atasco": None if state is None else state in rule.transit_states,
            "paso": state in rule.pallet_states if complete else None,
            "con_paleta": state in rule.occupied_states if complete else None,
            "cobertura_bloqueo": True if complete else None,
        }
        for kind, condition in conditions.items():
            self._condition(rows, kind, condition, timestamp, state, mode or "sin_dato")
        self.last_ts = timestamp

        def duration(kind):
            episode = self.open.get(kind)
            return episode["duration_s"] if episode else None

        status = mode or ("sin_dato" if not complete else "bloqueada" if blocked else "libre")
        # Los pasos normales por STATE 3 no son atascos: solo se guardan los largos
        rows = [row for row in rows
                if row["kind"] != "atasco" or row["duration_s"] >= rule.jam_s]
        return rows, {
            "station": rule.station,
            "kind": "bloqueo",
            "status": status,
            "blocked_s": duration("bloqueo"),
            "transit_s": duration("atasco"),
            "jam_limit_s": rule.jam_s,
            "max_gap_s": max_gap_s,
        }


class DestackerTracker(RuleTracker):
    """Guarda cada hueco a la salida con los segundos que corresponden a cada causa."""

    def __init__(self, plc_name, rule):
        super().__init__(plc_name, rule)
        self.previous = dict.fromkeys(("sin_paleta", "atasco_desapilado", "cobertura_desapilado"))
        self.step = None

    def update(self, timestamp, read, max_gap_s):
        rule = self.rule
        if self.last_ts is not None and timestamp <= self.last_ts:
            return [], None
        rows = []
        if self.last_ts is not None and (timestamp - self.last_ts).total_seconds() > max_gap_s:
            self._interrupt(rows, "hueco")

        flags = [read(rule.zone, field) for field in rule.zone_fields]
        flags += [read(rule.next_zone, field) for field in rule.next_zone_fields]
        step = read(rule.station, "Sequence1")
        state = read(rule.next, "State")
        mode = ("sin_dato" if any(flag is None for flag in flags)
                else None if all(flags) else "fuera_auto")
        complete = not mode and step is not None and state is not None
        empty = state in rule.empty_states if complete else None
        cause = rule.cause(step)
        self._condition(rows, "sin_paleta", empty, timestamp, cause, mode or "sin_dato")
        # El atasco se mide paso a paso: avanzar de paso reinicia la cuenta
        if step != self.step and "atasco_desapilado" in self.open:
            self._extend(self.open["atasco_desapilado"], timestamp)
            self._close(rows, "atasco_desapilado", "completo")
            self.previous["atasco_desapilado"] = False
        waiting = step in rule.supply_steps or cause == "otro"
        self._condition(rows, "atasco_desapilado", empty and not waiting if complete else None,
                        timestamp, step, mode or "sin_dato")
        self._condition(rows, "cobertura_desapilado", True if complete else None, timestamp,
                        "leida", mode or "sin_dato")
        self.step = step
        self.last_ts = timestamp

        rows = [row for row in rows
                if row["kind"] != "atasco_desapilado" or row["duration_s"] >= rule.jam_s]
        gap, jam = self.open.get("sin_paleta"), self.open.get("atasco_desapilado")
        status = mode or ("sin_dato" if not complete else "sin_paleta" if empty else "alimentando")
        return rows, {
            "station": rule.station,
            "kind": "desapilador",
            "status": status,
            "cause": cause if empty else None,
            "gap_s": gap["duration_s"] if gap else None,
            "jam_s": jam["duration_s"] if jam else None,
            "max_gap_s": max_gap_s,
        }


class BankTracker(RuleTracker):
    """La petición solo se libera al completar la extracción; el contador acumula las devueltas."""

    def __init__(self, plc_name, rule):
        super().__init__(plc_name, rule)
        self.previous = {"cobertura_banco": None}
        self.request = None
        self.request_read = False
        self.request_since = None
        self.counter = None
        self.extracted = 0
        self.returned = 0

    def _event(self, kind, timestamp, quantity, wait_s=None):
        return {"plc": self.plc_name, "bank": self.rule.station, "kind": kind,
                "ts": _text(timestamp), "quantity": quantity, "wait_s": wait_s}

    def update(self, timestamp, read, max_gap_s):
        rule = self.rule
        if self.last_ts is not None and timestamp <= self.last_ts:
            return [], None
        rows = []
        if self.last_ts is not None and (timestamp - self.last_ts).total_seconds() > max_gap_s:
            self._interrupt(rows, "hueco")
            self.request_read, self.request_since = False, None
        request, returned, previous = (read(rule.station, field) for field in BANK_FIELDS)
        complete = None not in (request, returned, previous)
        self._condition(rows, "cobertura_banco", True if complete else None, timestamp,
                        "leida", "sin_dato")

        if request is None:
            self.request_since = None
        elif request:
            # Solo se mide la espera si se ha visto empezar
            if self.request_read and not self.request:
                self.request_since = timestamp
            self.request = True
        else:
            # Aunque haya huecos, 1 -> 0 es una extracción: nada más libera la petición
            if self.request:
                wait = ((timestamp - self.request_since).total_seconds()
                        if self.request_since else None)
                rows.append(self._event("extraida", timestamp, 1, wait))
                self.extracted += 1
            self.request, self.request_since = False, None
        self.request_read = request is not None

        if returned is not None and previous is not None:
            if self.counter is not None:
                last, last_previous = self.counter
                # El cambio de turno pone el contador a cero y pasa el total a previous
                if returned < last or previous != last_previous:
                    delta = max(0, previous - last) + returned
                else:
                    delta = returned - last
                if delta > 0:
                    rows.append(self._event("devuelta", timestamp, delta))
                    self.returned += delta
            self.counter = (returned, previous)
        self.last_ts = timestamp

        return rows, {
            "station": rule.station,
            "kind": "banco",
            "status": "leyendo" if complete else "sin_dato",
            "extracted": self.extracted,
            "returned": self.returned,
            "requested": request,
            "waiting_s": ((timestamp - self.request_since).total_seconds()
                          if request and self.request_since else None),
            "max_gap_s": max_gap_s,
        }
