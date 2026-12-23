"""
Analiza el L5X exportado y el PFD de una planta y propone sus reglas de mapa.
No modifica la configuración ni se conecta a ningún PLC.

    python herramientas/analizar_planta.py <planta> [--comparar] [--aplicar]

Genera en tmp_l5x/<planta>/: propuesta.json (reglas para plc_config.json) e
informe.txt (clasificación de cada tag del plano y celdas fusionadas).
--comparar muestra las diferencias con plantas/<planta>/plc_config.json.

Los criterios se basan en el estándar visto en Fuenlabrada: comprueba los
nombres de abajo antes de fiarte del resultado en otra planta.
"""
import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from limpiar_l5x import dividir_l5x, ruta_l5x  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PRESENT = r"(PALLET_DATA\.PalletPresent|Data_Present)"
ZONE_BITS = {"AUTO_ON": "AutoOn", "AUTO_RUN": "AutoRun", "ZONE_OK": "ZoneOK"}
UNLOAD_STEPS = {"800", "801"}
EXIT_TIMER_OFF = "9999"
CONDITIONS = {"XIC", "XIO", "EQU", "NEQ", "GRT", "GEQ", "LES", "LEQ", "LIM", "ONS", "CMP",
              "MEQ", "EQ", "NE", "GT", "GE", "LT", "LE", "OSR", "OSF"}
TEMPLATES = {
    "Sequence1": ("{name}.SEQ1", "DINT"),
    "State": ("{name}.STATE", "DINT"),
    "RedyToLoad": ("{name}.READY2LOAD", "BOOL"),
    "Loaded": ("{name}.LOADED", "BOOL"),
    "PalletPresent": ("{name}.PALLET_DATA.PalletPresent", "BOOL"),
    "EntryPresent": ("{name}.PALLET_DATA[0].PalletPresent", "BOOL"),
    "DataPresent": ("{name}.Data_Present", "BOOL"),
    "AutoOn": ("{name}.AUTO_ON", "BOOL"),
    "AutoRun": ("{name}.AUTO_RUN", "BOOL"),
    "ZoneOK": ("{name}.ZONE_OK", "BOOL"),
}


def parse(text):
    """Rung en texto neutro como lista de (instrucción, argumentos) y ramas."""
    def series(i, stop):
        items = []
        while i < len(text) and text[i] not in stop:
            if text[i] == "[":
                branches, i = [], i + 1
                while True:
                    branch, i = series(i, ",]")
                    branches.append(branch)
                    i += 1
                    if text[i - 1] == "]":
                        break
                items.append(("[", branches))
                continue
            match = re.compile(r"[A-Za-z_]\w*\(").match(text, i)
            if not match:
                i += 1
                continue
            depth, j = 1, match.end()
            while depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            items.append((match.group()[:-1], text[match.end():j - 1]))
            i = j
        return items, i
    return series(0, ";")[0]


def walk(items, path, found):
    """Anota cada instrucción con las condiciones que la preceden."""
    for name, args in items:
        if name == "[":
            ends = [walk(branch, list(path), found)[len(path):] for branch in args]
            if all(ends):
                path.append("[" + " , ".join("".join(end) for end in ends) + "]")
        else:
            found.append((name, args, list(path)))
            if name in CONDITIONS:
                path.append(f"{name}({args})")
    return path


def instructions_of(element):
    found = []
    for rung in element.iter("Rung"):
        text = "".join((rung.findtext("Text") or "").split())
        if text:
            walk(parse(text), [], found)
    return found


class Program:
    def __init__(self, folder):
        def load(name):
            return ET.parse(folder / name).getroot()

        aois = load("aois.xml")
        self.tags = {t.get("Name"): t for t in load("tags.xml").iter("Tag")}
        self.types = {}
        for root in (load("udts.xml"), aois):
            for dtype in root.iter("DataType"):
                self.types[dtype.get("Name")] = {m.get("Name"): m for m in dtype.iter("Member")}
        self.instructions = instructions_of(load("programs.xml"))
        self.aois = {}
        for aoi in aois.iter("AddOnInstructionDefinition"):
            params = [p.get("Name") for p in aoi.iter("Parameter")
                      if p.get("Required") == "true"
                      and p.get("Name") not in ("EnableIn", "EnableOut")]
            self.types[aoi.get("Name")] = {p.get("Name"): p for p in aoi.iter("Parameter")}
            self.aois[aoi.get("Name")] = (params, instructions_of(aoi))

        self.zones = {name for name, tag in self.tags.items()
                      if {"AUTO_ON", "ZONE_OK"} <= set(self.types.get(tag.get("DataType"), {}))}
        state_aois = {name for name, (_, body) in self.aois.items()
                      if {"1", "2", "3"} <= {a.split(",")[0] for n, a, _ in body
                                              if n == "MOV" and a.endswith(".STATE")}}
        self.stop_aois = {name for name in state_aois if any(
            n == "MOV" and a.startswith("800,") and a.endswith(".SEQ1")
            for n, a, _ in self.aois[name][1])}

        self.outputs = defaultdict(list)
        self.timers = defaultdict(set)
        self.calls = defaultdict(list)
        self.presence = defaultdict(set)
        self.copies = defaultdict(set)
        for name, args, path in self.instructions:
            parts = args.split(",")
            if name in ("OTE", "OTL", "OTU", "MOV", "CLR"):
                target = parts[-1]
                self.outputs[target].append(path)
                timer = re.fullmatch(r"(\w+)\.TIM\[1\]\.PRE", target)
                if timer:
                    self.timers[timer.group(1)].add(parts[0])
                written = re.fullmatch(rf"(\w+)\.{PRESENT}", target)
                if written and name in ("OTE", "OTL"):
                    self.presence[written.group(1)].add(written.group(2))
            elif name == "COP" and parts[0].endswith(".PALLET_DATA"):
                copied = re.fullmatch(r"(\w+)\.PALLET_DATA(\[0\])?", parts[1])
                if copied and not parts[0].startswith(f"{copied.group(1)}."):
                    self.presence[copied.group(1)].add("PALLET_DATA.PalletPresent")
                    self.copies[parts[0].split(".")[0]].add(copied.group(1))
            elif name in self.aois:
                params, body = self.aois[name]
                actual = dict(zip(params, parts[1:]))
                zone = next((value for value in actual.values() if value in self.zones), None)
                for value in actual.values():
                    if value != zone:
                        self.calls[value].append((name, zone))
                for op, out, _ in body:
                    written = re.fullmatch(rf"(\w+)\.{PRESENT}", out)
                    if op in ("OTE", "OTL") and written and written.group(1) in actual:
                        self.presence[actual[written.group(1)]].add(written.group(2))

    def stop_zone(self, station):
        return next((zone for aoi, zone in self.calls.get(station, [])
                     if aoi in self.stop_aois), None)

    def has(self, tag, path):
        """El tag y sus miembros existen y admiten acceso externo."""
        definition = self.tags.get(tag)
        if definition is None or definition.get("ExternalAccess") == "None":
            return False
        kind = definition.get("DataType")
        for member in path.split("."):
            entry = self.types.get(kind, {}).get(member.split("[")[0])
            if entry is None or entry.get("ExternalAccess") == "None":
                return False
            kind = entry.get("DataType")
        return True

    def computes_state(self, tag):
        if self.stop_zone(tag):
            return True
        table = {}
        for name, args, path in self.instructions:
            if name == "MOV" and args.endswith(f",{tag}.STATE"):
                text = "".join(path)
                # El dato de paleta es PalletPresent o Data_Present según la planta
                data = re.search(
                    rf"X(I[CO])\({tag}\.(?:PALLET_DATA\.PalletPresent|Data_Present)\)", text)
                cell = re.search(rf"X(I[CO])\({tag}\.PE\w*\)", text)
                if data and cell:
                    table[args.split(",")[0]] = (data.group(1), cell.group(1))
        return table == {"0": ("IO", "IO"), "1": ("IO", "IC"),
                         "2": ("IC", "IC"), "3": ("IC", "IO")}

    def presence_cells_written(self, tag):
        """Las fotocélulas que exige STATE para ver una paleta las escribe alguna lógica."""
        for name, args, path in self.instructions:
            if name == "MOV" and args in (f"1,{tag}.STATE", f"2,{tag}.STATE"):
                # Cada condición es obligatoria; dentro de una rama "[a , b]" basta una
                for condition in path:
                    cells = re.findall(rf"XIC\(({tag}\.PE\w*)\)", condition)
                    if cells and not any(self.outputs.get(cell) for cell in cells):
                        return False
        return not self.stop_zone(tag) or bool(self.outputs.get(f"{tag}.PE01"))

    def computes_photo_state(self, tag):
        return (self.has(tag, "STATE") and self.computes_state(tag)
                and self.presence_cells_written(tag))

    def writes_ready(self, tag):
        return self.has(tag, "READY2LOAD") and bool(
            self.stop_zone(tag) or self.outputs.get(f"{tag}.READY2LOAD"))

    def successors(self, station):
        """Destinos según las copias de PALLET_DATA y el enclavamiento LOADED/LOADING."""
        found = set(self.copies.get(station, ()))
        for path in self.outputs.get(f"{station}.UNLOADED", []):
            found |= set(re.findall(r"XIC\((\w+)\.LOADED\)", "".join(path)))
        for output, paths in self.outputs.items():
            if output.endswith(".LOADING") and any(
                    f"XIC({station}.UNLOADING)" in "".join(path) for path in paths):
                found.add(output.removesuffix(".LOADING"))
        return sorted(name for name in found - {station}
                      if self.computes_photo_state(name) or self.writes_ready(name))

    def block_rule(self, station):
        """Regla de retención; sin destinos identificados solo detecta paletas en tránsito."""
        if not self.computes_photo_state(station):
            return None
        zone = self.own_zone(station)
        mode = self.zone_mode(station, zone) if zone else []
        if not mode:
            return None
        following = self.successors(station)
        rule = {"station": station, "next": following, "zone": zone, "zone_fields": mode}
        for key, missing in (
                ("without_state", [n for n in following if not self.computes_photo_state(n)]),
                ("without_ready", [n for n in following if not self.writes_ready(n)])):
            if missing:
                rule[key] = missing
        return rule

    def destackers(self):
        """[desapiladora con su zona, modo y primera estación] según su secuencia."""
        piles, cycles, deliveries = set(), set(), {}
        for name, args, path in self.instructions:
            if name != "MOV" or not args.endswith(".SEQ1"):
                continue
            step, station = args.split(",")[0], args.split(",")[-1].removesuffix(".SEQ1")
            text = "".join(path)
            # Espera la pila de un transportador SC en el paso 200
            if (step == "300" and f"EQU({station}.SEQ1,200)" in text
                    and re.search(r"XIC\(\w+_SC\d+\.UNLOADING\)", text)):
                piles.add(station)
            # Tras entregar vuelve a sacar otra paleta de la misma pila
            if step == "600" and f"EQU({station}.SEQ1,900)" in text:
                cycles.add(station)
            if step.startswith("8") and f"EQU({station}.SEQ1,700)" in text:
                ready = re.search(r"XIC\((\w+)\.READY2LOAD\)", text)
                mode = re.search(r"XIC\((\w+)\.(AUTO_RUN|AUTO_ON)\)", text)
                if ready and mode:
                    deliveries[station] = (mode.group(1), ZONE_BITS[mode.group(2)], ready.group(1))
        found = []
        for station in sorted(piles & cycles & set(deliveries)):
            zone, mode, following = deliveries[station]
            next_zone = self.own_zone(following)
            if next_zone and self.has(following, "STATE"):
                found.append({"station": station, "zone": zone, "zone_fields": [mode],
                              "next": following, "next_zone": next_zone})
        return found

    def banks(self):
        """[(banco, LP, contador de devueltas)] según su petición y su contador."""
        found = []
        for target, paths in self.outputs.items():
            match = re.fullmatch(r"(\w+)\.BITS\.0", target)
            if not match:
                continue
            bank = match.group(1)
            metric = f"{bank}_CLASS"
            stations = set(re.findall(r"XIO\((\w+)\.PE01\)", "".join(map("".join, paths))))
            if len(stations) != 1 or not self.has(metric, "plccountprevious"):
                continue
            # El contador sube con un CTU propio o es la suma de los contadores por tipo
            if any(n == "CTU" and a.startswith(f"{metric}.palletcounters[0],")
                   for n, a, _ in self.instructions):
                counter = "palletcounters[0].ACC"
            elif any(n == "ADD" and a.endswith(f",{metric}.plccountcurrent")
                     for n, a, _ in self.instructions):
                counter = "plccountcurrent"
            else:
                continue
            found.append((bank, stations.pop(), counter))
        return sorted(found)

    def single_source(self, output, member):
        paths = self.outputs.get(output, [])
        if len(paths) == 1 and len(paths[0]) == 1:
            match = re.fullmatch(rf"XIC\((\w+)\.{member}\)", paths[0][0])
            if match:
                return match.group(1)

    def unsafe_writes(self, station):
        """Escrituras de SEQ1 que podrían sacarlo de la descarga en automático."""
        for path in self.outputs.get(f"{station}.SEQ1", []):
            text = "".join(path)
            manual = re.search(r"XIO\(\w+\.AUTO_ON\)|XIC\(\w+\.MANUAL_ON\)", text)
            steps = re.findall(
                rf"(?:EQU\({station}\.SEQ1,|XIC\({station}\.SEQ_STEP\[)(\d+)", text)
            if not manual and not (steps and path[0][0] != "[" and not UNLOAD_STEPS & set(steps)):
                return True
        return False

    def transfer_rule(self, station):
        """(regla, None) si admite la de espera y transferencia; si no, (None, motivos)."""
        if not self.stop_zone(station):
            return None, ["no usa el bloque STOP estándar"]
        previous = self.single_source(f"{station}.LOADING", "UNLOADING")
        following = self.single_source(f"{station}.UNLOADED", "LOADED")
        reasons = []
        if previous is None:
            reasons.append("sin un único anterior")
        if following is None:
            reasons.append("sin un único posterior")
        if self.timers.get(station) != {EXIT_TIMER_OFF}:
            reasons.append("salida por temporizador activa")
        if self.unsafe_writes(station):
            reasons.append("otras escrituras de SEQ1")
        for neighbour in filter(None, (previous, following)):
            if not self.computes_state(neighbour):
                reasons.append(f"{neighbour} no calcula STATE")
        zone = self.stop_zone(station)
        if not reasons:
            needed = [(station, "SEQ1"), (station, "STATE"), (previous, "STATE"),
                      (following, "STATE"), (following, "READY2LOAD"), (following, "LOADED"),
                      (zone, "AUTO_ON"), (zone, "ZONE_OK")]
            reasons = [f"falta {tag}.{m}" for tag, m in needed if not self.has(tag, m)]
            if not self.stop_zone(following) and not self.outputs.get(f"{following}.READY2LOAD"):
                reasons.append(f"nadie escribe {following}.READY2LOAD")
        if reasons:
            return None, reasons
        rule = station.lower().removeprefix("l1_")
        return {"id": rule, "version": 1, "previous": previous, "station": station,
                "next": following, "zone": zone, "complete_on_exit": True}, None

    def own_zone(self, station):
        """Zona cuyo modo gobierna la secuencia de la estación."""
        if self.stop_zone(station):
            return self.stop_zone(station)
        used = set()
        for name, args, path in self.instructions:
            if name == "MOV" and args.endswith(f",{station}.SEQ1"):
                used |= set(re.findall(r"X[IO][CO]\((\w+)\.(?:AUTO_ON|AUTO_RUN|ZONE_OK)\)",
                                       "".join(path)))
        used |= {zone for _, zone in self.calls.get(station, []) if zone}
        # Si intervienen varias zonas, la propia comparte más prefijo con la estación
        return max(used & self.zones, default=None,
                   key=lambda zone: len(os.path.commonprefix([zone, station])))

    def zone_mode(self, station, zone):
        bits = set()
        for aoi, used in self.calls.get(station, []):
            if aoi in self.stop_aois and used == zone:
                bits |= {"AUTO_ON", "ZONE_OK"}
        for name, args, path in self.instructions:
            if name == "MOV" and args.endswith(f",{station}.SEQ1"):
                bits |= set(re.findall(rf"XIC\({zone}\.(AUTO_ON|AUTO_RUN|ZONE_OK)\)",
                                       "".join(path)))
        return [ZONE_BITS[b] for b in ("AUTO_ON", "AUTO_RUN", "ZONE_OK") if b in bits]

    def mirror_of(self, station):
        """Estación cuyo Data_Present solo se copia en esta."""
        paths = self.outputs.get(f"{station}.Data_Present", [])
        # El bloque STOP ya calcula el dato; un peldaño que se copia a sí mismo no cuenta
        if not self.stop_zone(station) and len(paths) == 1 and len(paths[0]) == 1:
            match = re.fullmatch(r"XIC\((\w+)\.Data_Present\)", paths[0][0])
            if match and match.group(1) != station:
                return match.group(1)

    def dwell(self, station):
        """((zona, modo, señales), None) si admite permanencia; si no, (None, motivo)."""
        if self.mirror_of(station):
            return None, f"copia el dato de {self.mirror_of(station)}"
        definition = self.tags.get(station)
        kind = definition.get("DataType") if definition is not None else None
        pallet = self.types.get(kind, {}).get("PALLET_DATA")
        array = pallet is not None and (pallet.get("Dimension") or "0") != "0"
        signals = []
        if "PALLET_DATA.PalletPresent" in self.presence.get(station, ()):
            signals.append(("EntryPresent", "PALLET_DATA[0].PalletPresent") if array
                           else ("PalletPresent", "PALLET_DATA.PalletPresent"))
        if "Data_Present" in self.presence.get(station, ()):
            signals.append(("DataPresent", "Data_Present"))
        signals = [field for field, member in signals if self.has(station, member)]
        # La fotocélula separa paletas seguidas; el dato puede llegar antes que la paleta
        if (self.has(station, "STATE") and self.computes_state(station)
                and self.presence_cells_written(station)):
            signals = ["State"]
        if not signals:
            return None, "sin señal de presencia"
        zone = self.own_zone(station)
        mode = self.zone_mode(station, zone) if zone else []
        if not mode:
            return None, "sin modo de zona identificado"
        return (zone, tuple(mode), tuple(signals)), None


def pfd_cells(path, tags):
    sheet = openpyxl.load_workbook(path, data_only=True).active
    cells = []
    for row in sheet.iter_rows():
        for cell in row:
            names = [n for n in dict.fromkeys(re.findall(r"\w+", str(cell.value or "")))
                     if n in tags and n.count("_") >= 2]
            if names:
                cells.append(names)
    return cells


def analyse(program, cells):
    drawn = sorted({name for names in cells for name in names} - program.zones)
    transfer, dwell, rejected = [], {}, {}
    for station in drawn:
        rule, reasons = program.transfer_rule(station)
        if rule:
            transfer.append(rule)
            continue
        group, why = program.dwell(station)
        if group:
            dwell[station] = (group, reasons)
        else:
            rejected[station] = reasons + [why]
    return drawn, transfer, dwell, rejected


def group_blocks(blocks):
    """Agrupa las reglas de retención por zona y modo, como block_rules las espera."""
    groups = {}
    for rule in blocks:
        group = groups.setdefault((rule["zone"], tuple(rule["zone_fields"])), {
            "zone": rule["zone"], "zone_fields": rule["zone_fields"], "stations": {}})
        group["stations"][rule["station"]] = rule["next"]
        for key in ("without_state", "without_ready"):
            if key in rule:
                group[key] = sorted({*group.get(key, ()), *rule[key]})
    return [groups[key] for key in sorted(groups)]


def proposal(transfer, dwell, configured, blocks=(), banks=(), destackers=()):
    groups = defaultdict(list)
    for station, (group, _) in dwell.items():
        groups[group].append(station)
    needed = {n for r in transfer for n in (r["previous"], r["station"], r["next"], r["zone"])}
    templates = dict(TEMPLATES)
    counters = {counter for _, _, counter in banks}
    if len(counters) > 1:
        raise SystemExit(f"Los bancos usan contadores distintos: {counters}")
    if counters:
        templates.update({
            "BankRequest": ("{name}.BITS.0", "BOOL"),
            "BankReturned": (f"{{name}}_CLASS.{counters.pop()}", "DINT"),
            "BankReturnedPrevious": ("{name}_CLASS.plccountprevious", "DINT"),
        })
    return {
        "transfer_rules": transfer,
        "dwell_rules": [
            {"zone": zone, "zone_fields": list(mode), "presence_fields": list(signals),
             **({"presence_values": [1, 2], "version": 2} if signals == ("State",) else {}),
             "stations": sorted(stations)}
            for (zone, mode, signals), stations in sorted(groups.items())
        ],
        "block_rules": group_blocks(blocks),
        "destackers": list(destackers),
        "repair_banks": [{"station": bank, "lp": station} for bank, station, _ in banks],
        "field_templates": {name: {"tag": tag, "type": kind}
                            for name, (tag, kind) in templates.items()},
        "rule_only_stations": sorted(needed - configured),
    }


def report(program, cells, drawn, transfer, dwell, rejected):
    kinds = {r["station"]: "regla" for r in transfer} | {s: "permanencia" for s in dwell}
    lines = [f"Tags del plano: {len(drawn)} | regla: {len(transfer)} | "
             f"permanencia: {len(dwell)} | sin color: {len(rejected)}", ""]
    reasons = Counter("; ".join(r) for r in rejected.values())
    lines += ["Motivos sin color:"] + [f"  {count:3}  {why}" for why, count in reasons.most_common()]
    lines += ["", "Tag | tipo | clasificación | por qué no admite la regla completa"]
    for station in drawn:
        why = dwell[station][1] if station in dwell else rejected.get(station, [])
        tag = program.tags[station]
        lines.append(f"{station} | {tag.get('DataType')} | {kinds.get(station, 'sin color')} | "
                     f"{'; '.join(why)}")
    lines += ["", "Celdas fusionadas (tag: clasificación):"]
    for names in cells:
        if len(names) > 1:
            lines.append("  " + " | ".join(f"{n}: {kinds.get(n, '-')}" for n in names))
    return "\n".join(lines) + "\n"


def compare(current, proposed):
    def flatten(config):
        rules = {r["station"]: ("regla", r["previous"], r["next"], r["zone"])
                 for r in config.get("transfer_rules", [])}
        for group in config.get("dwell_rules", []):
            for station in group["stations"]:
                rules[station] = ("permanencia", group["zone"], tuple(group["zone_fields"]),
                                  tuple(group["presence_fields"]))
        return rules

    old, new = flatten(current), flatten(proposed)
    differences = [f"  {s}: configurado={old.get(s)} propuesto={new.get(s)}"
                   for s in sorted(old.keys() | new.keys()) if old.get(s) != new.get(s)]
    print(f"Comparación: {len(old)} reglas configuradas, {len(new)} propuestas, "
          f"{len(differences)} diferencias.")
    print("\n".join(differences))


def apply(config_path, proposed, drawing):
    """Copia la propuesta a una planta sin reglas; nunca sustituye las existentes."""
    if not config_path.exists():
        raise SystemExit("Crea antes la planta con herramientas/nueva_planta.py")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    plc = config["plcs"][0]
    if any(plc.get(key) for key in
           ("transfer_rules", "dwell_rules", "block_rules", "repair_banks", "destackers")):
        raise SystemExit("La planta ya tiene reglas: usa --comparar y edítalas a mano.")
    plc.update(proposed)
    config["general"]["pfd_xlsx"] = drawing.name
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("planta")
    parser.add_argument("--comparar", action="store_true")
    parser.add_argument("--aplicar", action="store_true",
                        help="escribe la propuesta en plc_config.json si aún no tiene reglas")
    args = parser.parse_args()

    plant = ROOT / "plantas" / args.planta
    source = ruta_l5x(plant)
    folder = ROOT / "tmp_l5x" / args.planta
    marker = folder / "programs.xml"
    if not marker.exists() or marker.stat().st_mtime < source.stat().st_mtime:
        dividir_l5x(source, folder)

    config_path = plant / "plc_config.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    plc = (config.get("plcs") or [{}])[0]
    pfd = config.get("general", {}).get("pfd_xlsx")
    drawings = [plant / pfd] if pfd and (plant / pfd).exists() else sorted(plant.glob("*.xlsx"))
    if len(drawings) != 1:
        raise SystemExit(f"Indica el plano en general.pfd_xlsx: hay {len(drawings)} candidatos.")

    program = Program(folder)
    cells = pfd_cells(drawings[0], program.tags)
    drawn, transfer, dwell, rejected = analyse(program, cells)
    configured = {s["name"] for s in plc.get("stations", []) if s.get("enabled", True)}
    banks = program.banks()
    destackers = program.destackers()
    proposed = proposal(transfer, dwell, configured,
                        [rule for rule in map(program.block_rule, drawn) if rule], banks,
                        destackers)

    (folder / "propuesta.json").write_text(json.dumps(proposed, indent=2), encoding="utf-8")
    (folder / "informe.txt").write_text(
        report(program, cells, drawn, transfer, dwell, rejected), encoding="utf-8")
    print(f"{len(transfer)} con regla, {len(dwell)} con permanencia, {len(rejected)} sin color, "
          f"{sum(len(g['stations']) for g in proposed['block_rules'])} evaluables para bloqueo, "
          f"{len(banks)} bancos de reparación, {len(destackers)} desapiladoras. Ver {folder}")
    if args.comparar:
        compare(plc, proposed)
    if args.aplicar:
        apply(config_path, proposed, drawings[0])
        print(f"Propuesta escrita en {config_path}: revísala antes de usarla.")


if __name__ == "__main__":
    main()
