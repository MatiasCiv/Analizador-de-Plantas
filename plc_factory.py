import json
import os
from typing import List

from plc_definition import (
    PLCDefinition,
    StationDefinition,
    FieldDefinition,
)
from heatmap import load_map_stations
from transfer_rules import BankRule, BlockRule, DestackerRule, DwellRule, TransferRule


class PLCConfigError(Exception):
    pass


def _options(cfg):
    return {key: tuple(value) if isinstance(value, list) else value
            for key, value in cfg.items()}


def _parse_rules(plc_cfg) -> list:
    """Reglas de transferencia más las de permanencia, agrupadas por zona en dwell_rules."""
    try:
        rules = [TransferRule(**_options(cfg)) for cfg in plc_cfg.get("transfer_rules", [])]
        for group in plc_cfg.get("dwell_rules", []):
            shared = _options(group)
            for station in shared.pop("stations"):
                rules.append(DwellRule(id=f"perm_{station.lower()}", station=station, **shared))
    except (TypeError, KeyError, AttributeError) as error:
        raise PLCConfigError(f"Regla inválida: {error}")
    return rules


def _parse_block_rules(plc_cfg) -> list:
    """Reglas de retención agrupadas por zona: stations es {estación: [destinos]}."""
    rules = []
    try:
        for group in plc_cfg.get("block_rules", []):
            shared = _options(group)
            missing = {key: shared.pop(key, ()) for key in ("without_state", "without_ready")}
            for station, following in shared.pop("stations").items():
                rules.append(BlockRule(
                    id=f"bloq_{station.lower()}", station=station, next=tuple(following),
                    **{key: tuple(n for n in following if n in names)
                       for key, names in missing.items()},
                    **shared))
    except (TypeError, KeyError, AttributeError) as error:
        raise PLCConfigError(f"Regla de bloqueo inválida: {error}")
    if any(rule.jam_s <= 0 for rule in rules):
        raise PLCConfigError("jam_s debe ser positivo")
    return rules


def _parse_destacker_rules(plc_cfg) -> list:
    try:
        return [DestackerRule(id=f"desap_{cfg['station'].lower()}", **_options(cfg))
                for cfg in plc_cfg.get("destackers", [])]
    except (TypeError, KeyError, AttributeError) as error:
        raise PLCConfigError(f"Desapiladora inválida: {error}")


def _parse_bank_rules(plc_cfg) -> list:
    try:
        return [BankRule(id=f"banco_{cfg['station'].lower()}", **cfg)
                for cfg in plc_cfg.get("repair_banks", [])]
    except (TypeError, KeyError, AttributeError) as error:
        raise PLCConfigError(f"Banco inválido: {error}")


def _add_rule_only_stations(plc_cfg, rules, stations):
    """
    Completa lo que las reglas piden leer en las estaciones de rule_only_stations y
    de permanencia (y sus zonas), con los campos definidos o según field_templates.
    """
    names = set(plc_cfg.get("rule_only_stations", []))
    for rule in rules:
        if isinstance(rule, DwellRule):
            names |= {rule.station, rule.zone}
        elif isinstance(rule, BlockRule):
            names |= {rule.station, rule.zone, *rule.next}
        elif isinstance(rule, BankRule):
            names.add(rule.station)
        elif isinstance(rule, DestackerRule):
            names |= {rule.station, rule.zone, rule.next, rule.next_zone}
    templates = plc_cfg.get("field_templates", {})
    defined = {cfg.get("name"): cfg.get("fields", {}) for cfg in plc_cfg.get("stations", [])}
    by_name = {station.name: station for station in stations}
    zones = {rule.station: rule.zone for rule in rules}

    for rule in rules:
        for name, field_name in rule.inputs():
            station = by_name.get(name)
            if name not in names or (station and field_name in station.fields):
                continue
            field_cfg = defined.get(name, {}).get(field_name) or templates.get(field_name)
            if not field_cfg:
                raise PLCConfigError(f"Sin definición ni plantilla para {name}.{field_name}")
            if not station:
                station = by_name[name] = StationDefinition(
                    name=name, entity="STATION", key_field="TIME", fields={},
                    zone=zones.get(name), poll_group="fast",
                )
                stations.append(station)
            station.fields[field_name] = FieldDefinition(
                name=field_name,
                tag=field_cfg["tag"].replace("{name}", name),
                type=field_cfg["type"],
            )


def _validate_rules(rules, stations) -> list:
    by_name = {station.name: station for station in stations}
    seen_ids, seen_stations = set(), set()
    for rule in rules:
        for station, field in rule.inputs():
            if station not in by_name or field not in by_name[station].fields:
                raise PLCConfigError(
                    f"Regla {rule.id}: falta {station}.{field} en las estaciones habilitadas"
                )
        if getattr(rule, "red_factor", 3.0) <= 1:
            raise PLCConfigError(f"Regla {rule.id}: red_factor debe ser mayor que 1")
        if rule.id in seen_ids or rule.station in seen_stations:
            raise PLCConfigError(f"Regla duplicada: {rule.id} ({rule.station})")
        seen_ids.add(rule.id)
        seen_stations.add(rule.station)
    return rules


def create_plcs_from_config(path: str) -> List[PLCDefinition]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if "plcs" not in data:
        raise PLCConfigError("Falta clave raíz 'plcs'")

    general = data.get("general", {})

    default_refresh_ms = general.get("default_refresh_ms", 2000)
    slow_refresh_ms = general.get("slow_refresh_ms", 3000)
    if not isinstance(slow_refresh_ms, int) or slow_refresh_ms <= 0:
        raise PLCConfigError("slow_refresh_ms debe ser un entero positivo")

    base_time_s = general.get("default_base_time_s", 5.0)
    if not isinstance(base_time_s, (int, float)) or base_time_s <= 0:
        raise PLCConfigError("default_base_time_s debe ser un número positivo")
    pfd_path = None
    if general.get("pfd_xlsx"):
        candidate = os.path.join(os.path.dirname(os.path.abspath(path)), general["pfd_xlsx"])
        pfd_path = candidate if os.path.exists(candidate) else None

    plcs: List[PLCDefinition] = []

    for plc_cfg in data["plcs"]:
        if not plc_cfg.get("enabled", True):
            continue

        name = plc_cfg.get("name")
        ip = plc_cfg.get("ip")
        slot = plc_cfg.get("slot", 0)
        timeout_ms = plc_cfg.get("timeout_ms", 1000)
        refresh_ms = plc_cfg.get("refresh_ms", default_refresh_ms)
        if not isinstance(refresh_ms, int) or refresh_ms <= 0:
            raise PLCConfigError(f"Intervalo de lectura inválido en PLC {name}")

        if not name or not ip:
            raise PLCConfigError("PLC sin nombre o IP")

        stations_cfg = plc_cfg.get("stations", [])
        stations: List[StationDefinition] = []

        for st_cfg in stations_cfg:
            if not st_cfg.get("enabled", True):
                continue
            st_name = st_cfg.get("name")
            entity = st_cfg.get("entity")
            key = st_cfg.get("key")
            fields_cfg = st_cfg.get("fields")
            poll_group = st_cfg.get("poll_group", "fast")
            if poll_group not in ("fast", "slow"):
                raise PLCConfigError(f"Grupo de lectura inválido en station {st_name}: {poll_group}")

            if not st_name or not entity or not key:
                raise PLCConfigError(
                    f"Station inválida en PLC {name}: faltan campos obligatorios"
                )

            if not isinstance(fields_cfg, dict) or not fields_cfg:
                raise PLCConfigError(
                    f"Station {st_name} en PLC {name} no tiene fields válidos"
                )

            fields = {}

            for field_name, field_cfg in fields_cfg.items():
                tag = field_cfg.get("tag")
                ftype = field_cfg.get("type")
                elements = field_cfg.get("elements")

                if not tag or not ftype:
                    raise PLCConfigError(
                        f"Field inválido {field_name} en station {st_name}"
                    )

                fields[field_name] = FieldDefinition(
                    name=field_name,
                    tag=tag,
                    type=ftype,
                    elements=elements,
                )

            stations.append(
                StationDefinition(
                    name=st_name,
                    entity=entity,
                    key_field=key,
                    fields=fields,
                    zone=st_cfg.get("zone"),
                    poll_group=poll_group,
                )
            )

        rules = _parse_rules(plc_cfg)
        block_rules = _parse_block_rules(plc_cfg)
        bank_rules = _parse_bank_rules(plc_cfg)
        destacker_rules = _parse_destacker_rules(plc_cfg)
        _add_rule_only_stations(
            plc_cfg, rules + block_rules + bank_rules + destacker_rules, stations)

        map_stations = {}
        if plc_cfg.get("map_file"):
            map_path = os.path.join(os.path.dirname(os.path.abspath(path)), plc_cfg["map_file"])
            try:
                map_stations = load_map_stations(map_path)
            except (OSError, KeyError, ValueError, TypeError) as error:
                raise PLCConfigError(f"map_file inválido en PLC {name}: {error}")

        plcs.append(
            PLCDefinition(
                name=name,
                ip=ip,
                slot=slot,
                timeout_ms=timeout_ms,
                refresh_ms=refresh_ms,
                stations=stations,
                unavailable_stations=plc_cfg.get("unavailable_stations", []),
                slow_refresh_ms=slow_refresh_ms,
                transfer_rules=_validate_rules(rules, stations),
                block_rules=_validate_rules(block_rules, stations),
                bank_rules=_validate_rules(bank_rules, stations),
                destacker_rules=_validate_rules(destacker_rules, stations),
                pfd_path=pfd_path,
                base_time_s=float(base_time_s),
                map_stations=map_stations,
            )
        )

    return plcs