# config_loader_v2.py

import json
from dataclasses import dataclass
from typing import Dict, List, Optional


# ==================================================
# DEFINICIONES DE MODELO V2 (SOLO CONFIG)
# ==================================================

@dataclass
class FieldDefinitionV2:
    name: str
    tag: str
    type: str
    elements: Optional[int] = None


@dataclass
class StationDefinitionV2:
    plc_name: str
    name: str
    entity: str
    key_field: str
    fields: Dict[str, FieldDefinitionV2]


@dataclass
class PLCDefinitionV2:
    name: str
    ip: str
    slot: int
    timeout_ms: int
    stations: List[StationDefinitionV2]


@dataclass
class ConfigV2:
    general: dict
    plcs: List[PLCDefinitionV2]


# ==================================================
# EXCEPCIÓN ESPECÍFICA
# ==================================================

class ConfigV2Error(Exception):
    pass


# ==================================================
# CARGA Y VALIDACIÓN DEL JSON V2
# ==================================================

def load_config_v2(path: str) -> ConfigV2:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if "plcs" not in data:
        raise ConfigV2Error("Falta clave raíz 'plcs'")

    general = data.get("general", {})

    plcs: List[PLCDefinitionV2] = []

    for plc_cfg in data["plcs"]:
        if not plc_cfg.get("enabled", True):
            continue

        plc_name = plc_cfg.get("name")
        if not plc_name:
            raise ConfigV2Error("PLC sin nombre")

        stations_cfg = plc_cfg.get("stations", [])
        stations: List[StationDefinitionV2] = []

        seen_tags = set()

        for st_cfg in stations_cfg:
            st_name = st_cfg.get("name")
            entity = st_cfg.get("entity")
            key = st_cfg.get("key")
            fields_cfg = st_cfg.get("fields")

            if not st_name or not entity or not key:
                raise ConfigV2Error(
                    f"Station inválida en PLC {plc_name}: faltan campos obligatorios"
                )

            if not isinstance(fields_cfg, dict) or not fields_cfg:
                raise ConfigV2Error(
                    f"Station {st_name} en PLC {plc_name} no tiene fields válidos"
                )

            fields: Dict[str, FieldDefinitionV2] = {}

            for field_name, field_cfg in fields_cfg.items():
                tag = field_cfg.get("tag")
                ftype = field_cfg.get("type")
                elements = field_cfg.get("elements")

                if not tag or not ftype:
                    raise ConfigV2Error(
                        f"Field inválido {field_name} en station {st_name}"
                    )

                # Validación crítica: no duplicar tags dentro del PLC
                if tag in seen_tags:
                    raise ConfigV2Error(
                        f"Tag duplicado '{tag}' en PLC {plc_name}"
                    )
                seen_tags.add(tag)

                fields[field_name] = FieldDefinitionV2(
                    name=field_name,
                    tag=tag,
                    type=ftype,
                    elements=elements
                )


            # Validar key_field SOLO si la entidad NO es STATION
            if entity != "STATION":
                if key not in fields:
                    raise ConfigV2Error(
                        f"Key '{key}' no existe como field en station {st_name}"
                    )


            stations.append(
                StationDefinitionV2(
                    plc_name=plc_name,
                    name=st_name,
                    entity=entity,
                    key_field=key,
                    fields=fields
                )
            )

        plcs.append(
            PLCDefinitionV2(
                name=plc_name,
                ip=plc_cfg.get("ip"),
                slot=plc_cfg.get("slot", 0),
                timeout_ms=plc_cfg.get("timeout_ms", 1000),
                stations=stations
            )
        )

    return ConfigV2(
        general=general,
        plcs=plcs
    )