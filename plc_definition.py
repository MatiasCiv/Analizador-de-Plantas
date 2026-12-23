from dataclasses import dataclass
from typing import Dict, Optional, List


# =============================
# MODELO DE PROCESO
# =============================

@dataclass(frozen=True)
class FieldDefinition:
    name: str
    tag: str
    type: str
    elements: Optional[int] = None


@dataclass
class StationDefinition:
    name: str
    entity: str
    key_field: str
    fields: Dict[str, FieldDefinition]
    zone: Optional[str] = None
    poll_group: str = "fast"


# =============================
# MODELO DE COMUNICACIÓN
# =============================

@dataclass(frozen=True)
class TagDefinition:
    name: str
    type: str
    elements: Optional[int] = None
    poll_group: str = "fast"


# =============================
# DEFINICIÓN DE PLC (NÚCLEO)
# =============================

class PLCDefinition:
    def __init__(
        self,
        name: str,
        ip: str,
        slot: int,
        timeout_ms: int,
        refresh_ms: int,
        stations: List[StationDefinition],
        unavailable_stations: Optional[List[str]] = None,
        slow_refresh_ms: int = 3000,
        transfer_rules: Optional[list] = None,
        pfd_path: Optional[str] = None,
        base_time_s: float = 5.0,
        map_stations: Optional[dict] = None,
        block_rules: Optional[list] = None,
        bank_rules: Optional[list] = None,
        destacker_rules: Optional[list] = None,
    ):
        # =============================
        # CONFIGURACIÓN BÁSICA
        # =============================
        self.name = name
        self.ip = ip
        self.slot = slot
        self.timeout_ms = timeout_ms
        self.refresh_ms = refresh_ms
        self.slow_refresh_ms = slow_refresh_ms

        # =============================
        # MODELO DE PROCESO
        # =============================
        self.stations = stations
        self.unavailable_stations = unavailable_stations or []
        self.transfer_rules = transfer_rules or []
        self.block_rules = block_rules or []
        self.bank_rules = bank_rules or []
        self.destacker_rules = destacker_rules or []
        self.pfd_path = pfd_path
        self.base_time_s = base_time_s
        self.map_stations = map_stations or {}

        # =============================
        # DERIVADOS RUNTIME
        # =============================
        self.tags: List[TagDefinition] = []
        self.entity_by_tag: Dict[str, dict] = {}

        self._build_runtime_structures()

    def _build_runtime_structures(self):
        seen_tags = set()

        for station in self.stations:
            # Validar key_field SOLO si la entidad NO es STATION
            if station.entity != "STATION":
                if station.key_field not in station.fields:
                    raise ValueError(
                        f"Station {station.name}: key_field '{station.key_field}' no existe"
                    )

            for field_name, field in station.fields.items():
                tag_name = field.tag

                if tag_name in seen_tags:
                    raise ValueError(
                        f"Tag duplicado en PLC {self.name}: {tag_name}"
                    )

                seen_tags.add(tag_name)

                # 1️⃣ Lista plana de tags (para el PLCWorker)
                self.tags.append(
                    TagDefinition(
                        name=tag_name,
                        type=field.type,
                        elements=field.elements,
                        poll_group=station.poll_group,
                    )
                )

                # 2️⃣ Mapa semántico por tag (UI / eventos / contexto)
                self.entity_by_tag[tag_name] = {
                    "station": station.name,
                    "field": field_name,
                    "entity": station.entity,
                    "key": station.key_field,
                }
