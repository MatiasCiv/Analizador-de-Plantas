"""
Genera la rutina de simulación de una planta a partir de su plc_config.json.

    python herramientas/generar_simulador.py <planta> [--salida F.L5X] [--sobrescribir]

La rutina contiene todos los tags que lee la app, con tipos propios, y recorre
por turnos las reglas de espera y descarga y las de permanencia. Antes de
guardarla se ejecuta en un modelo de scan contra los mismos calculadores que usa
la app. Solo para un PLC de pruebas aislado: no conectes ni descargues desde aquí.

Los valores de secuencia (200, 300, 500, 700) son los del estándar de Fuenlabrada.
"""
import argparse
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from plc_factory import create_plcs_from_config  # noqa: E402
from transfer_rules import BANK_FIELDS, DwellRule  # noqa: E402

# Tiempos en ms dentro de cada bloque; hay un bloque por grupo de reglas
BLOCK = 108000
WAITS = ((2000, 5000), (12000, 24000), (36000, 56000), (87000, 95000), (97000, 106000))
BLUE = (80000, 85000)
TRANSFERS = ((5000, 8000), (24000, 32000), (56000, 76000))
RETRY = (63000, 69000)
PULSE_MS, HOLD_MS = 50, 2000
DISCREPANCY = ((87000, 91000), (91000, 95000))
AUTO_OFF = (101000, 106000)
PRESENCE = ((10000, 13000), (30000, 40000), (60000, 80000))
STEPS = ((2000, 8000), (12000, 32000), (36000, 76000), (80000, 85000),
         (87000, 95000), (97000, 106000))
IDLE, LOADING, LOADED, BUSY = 200, 300, 500, 700
SCAN_MS = 25

PRESENCE_FIELDS = ("PalletPresent", "EntryPresent", "DataPresent")
ZONE_FIELDS = {"AutoOn", "AutoRun", "ManualOn", "ZoneOK"}
SHARED_RULE_SETTINGS = ("start_sequences", "active_sequences", "confirm_station", "confirm_field",
                        "occupied_states", "empty_states", "discrepancy_states")


def station_layout(plc):
    """{tag raíz: {campo de la app: (miembros, tipo)}} de lo que lee la app, salvo bancos."""
    layout = defaultdict(dict)
    for station in plc.stations:
        for field, definition in station.fields.items():
            if field in BANK_FIELDS:
                continue
            if ":" in definition.tag:
                raise SystemExit(f"Tags de programa no soportados: {definition.tag}")
            root, path = definition.tag.split(".", 1)
            layout[root][field] = (path, definition.type)
    return layout


def shape_of(fields):
    if ZONE_FIELDS & set(fields):
        return "Zone"
    return "Array" if any("[" in path for path, _ in fields.values()) else "Equip"


def build_types(name, paths, types):
    """Añade a types el UDT de {(miembro, índice)...: tipo} y los anidados."""
    plain, bits, nested, sizes = [], [], defaultdict(dict), {}
    for segments, kind in sorted(paths.items()):
        head, index = segments[0]
        if len(segments) > 1:
            nested[head][segments[1:]] = kind
            if index is not None:
                sizes[head] = max(sizes.get(head, 5), index + 1)
        elif kind == "BOOL":
            bits.append(head)
        else:
            plain.append((head, kind))
    children = {head: build_types(f"{name}_{head}"[:40], sub, types)
                for head, sub in nested.items()}

    element = ET.Element("DataType", {"Name": name, "Family": "NoFamily", "Class": "User"})
    members = ET.SubElement(element, "Members")

    def member(member_name, dtype, dimension=0, hidden=False, **extra):
        ET.SubElement(members, "Member", {
            "Name": member_name, "DataType": dtype, "Dimension": str(dimension),
            "Hidden": str(hidden).lower(), "ExternalAccess": "Read/Write", **extra})

    for head, kind in plain:
        member(head, kind, **({} if kind == "STRING" else {
            "Radix": "Float" if kind == "REAL" else "Decimal"}))
    for head, child in children.items():
        member(head, child, sizes.get(head, 0))
    # Cada BOOL va justo detrás del SINT oculto que lo aloja
    for start in range(0, len(bits), 8):
        host = f"ZZ_Bits{start // 8}"
        member(host, "SINT", hidden=True, Radix="Decimal")
        for number, bit in enumerate(bits[start:start + 8]):
            member(bit, "BIT", Radix="Decimal", Target=host, BitNumber=str(number))
    types.append(element)
    return name


def group_rules(transfer):
    """Reparte las reglas en grupos donde ninguna estación tenga dos papeles a la vez."""
    groups, members = [], []
    for rule in sorted(transfer, key=lambda r: r.station):
        roles = {rule.previous: "P", rule.station: "S", rule.next: "N"}
        for index, group in enumerate(groups):
            if all(group.get(name, role) == role for name, role in roles.items()):
                break
        else:
            index = len(groups)
            groups.append({})
            members.append([])
        groups[index].update(roles)
        members[index].append(rule.station)
    return groups or [{}], members or [[]]


def simulation_groups(plc):
    """Grupos de reglas; añade uno en reposo si una permanencia por STATE nunca queda libre."""
    transfer = [r for r in plc.transfer_rules if not isinstance(r, DwellRule)]
    groups, members = group_rules(transfer)
    if any(isinstance(r, DwellRule) and "State" in r.presence_fields
           and all(r.station in group for group in groups) for r in plc.transfer_rules):
        groups.append({})
        members.append([])
    return groups, members


def window(start, end):
    return f"GEQ(Sim_Clock.ACC,{start})LES(Sim_Clock.ACC,{end})"


def windows(*intervals):
    if len(intervals) == 1:
        return window(*intervals[0])
    return "[" + " ,".join(window(*i) for i in intervals) + "]"


def build(plc, plant, revision="36.00"):
    transfer = [r for r in plc.transfer_rules if not isinstance(r, DwellRule)]
    dwell = sorted(r.station for r in plc.transfer_rules if isinstance(r, DwellRule))
    for setting in SHARED_RULE_SETTINGS:
        if len({getattr(r, setting) for r in transfer}) > 1:
            raise SystemExit(f"El simulador exige el mismo {setting} en todas las reglas.")
    if transfer and transfer[0].confirm_station != "next":
        raise SystemExit("El simulador solo admite confirmación en la estación posterior.")

    layout = station_layout(plc)
    if not layout:
        raise SystemExit("La planta no tiene tags que leer: define antes sus reglas.")
    shapes = {root: shape_of(fields) for root, fields in layout.items()}
    fields_by_shape = defaultdict(dict)
    for root, fields in layout.items():
        for field, spec in fields.items():
            known = fields_by_shape[shapes[root]].setdefault(field, spec)
            if known != spec:
                raise SystemExit(f"{field} usa rutas distintas: {known} y {spec}")

    types = []
    type_of = {}
    for shape, fields in sorted(fields_by_shape.items()):
        paths = {}
        for path, kind in fields.values():
            segments = []
            for part in path.split("."):
                match = re.fullmatch(r"(\w+)(?:\[(\d+)\])?", part)
                segments.append((match.group(1), int(match.group(2)) if match.group(2) else None))
            paths[tuple(segments)] = kind
        type_of[shape] = build_types(f"SIMG_{shape}", paths, types)

    zones = sorted(r for r, shape in shapes.items() if shape == "Zone")
    equipment = sorted(r for r, shape in shapes.items() if shape != "Zone")
    groups, group_members = simulation_groups(plc)
    classes = {name: index % 3 + 1 for index, name in enumerate(dwell)}
    by_state = {r.station for r in plc.transfer_rules
                if isinstance(r, DwellRule) and "State" in r.presence_fields}
    first = transfer[0] if transfer else None
    occupied = (2 if 2 in first.occupied_states else first.occupied_states[0]) if first else 2
    empty = first.empty_states[0] if first else 0
    start_step = first.start_sequences[0] if first else 800
    retry_steps = [s for s in (first.active_sequences if first else ()) if s != start_step]

    rungs, program_tags = [], [("Sim_Clock", "TIMER")]

    def rung(text, comment=None):
        rungs.append((text, comment))

    def local(name, dtype):
        program_tags.append((name, dtype))
        return name

    for name in ("Sim_Group", "Sim_Step", "Sim_Scenario"):
        local(name, "DINT")
    flags = ("Sim_Wait", "Sim_Blue", "Sim_Transfer", "Sim_Pulse", "Sim_Hold", "Sim_AutoOff",
             "Sim_Busy", "Sim_Present1", "Sim_Present2", "Sim_Present3")
    for name in flags:
        local(name, "BOOL")

    listing = "\n".join(f"Grupo {g + 1} (Sim_Escenario {g + 1}x): " + ", ".join(names)
                        for g, names in enumerate(group_members) if names)
    listing += "".join(
        f"\nPermanencia {seconds} s: " + ", ".join(n for n in dwell if classes[n] == k)
        for k, seconds in ((1, 3), (2, 10), (3, 20)) if k in classes.values())
    rung(f"MOV({BLOCK},Sim_Clock.PRE);",
         f"SOLO SIMULACION AISLADA de {plant}, sin E/S. No ejecutar junto a otra rutina "
         f"que escriba estos tags. {len(groups)} grupo(s) de {BLOCK // 1000} s.\n"
         "Segundos del bloque: x1 espera 2-5 y descarga 5-8; x2 espera 12-24 y descarga "
         "24-32; x3 espera 36-56 y descarga 56-76 con reintento 63-69; x4 posterior no "
         "disponible 80-85; x5 discrepancia 87-95; x6 espera 97-101 y sin automatico "
         "101-106. LOADED dura 50 ms.\n" + listing)
    rung(f"XIO(Sim_Clock.DN)TON(Sim_Clock,{BLOCK},0);")
    rung("XIC(Sim_Clock.DN)ADD(Sim_Group,1,Sim_Group);")
    rung(f"GEQ(Sim_Group,{len(groups)})MOV(0,Sim_Group);")
    rung(windows(*WAITS) + "OTE(Sim_Wait);")
    rung(windows(BLUE) + "OTE(Sim_Blue);")
    rung(windows(*TRANSFERS) + "OTE(Sim_Transfer);")
    rung(windows(*((end, end + PULSE_MS) for _, end in TRANSFERS)) + "OTE(Sim_Pulse);")
    rung(windows(*((end, end + HOLD_MS) for _, end in TRANSFERS)) + "OTE(Sim_Hold);")
    rung(windows(AUTO_OFF) + "OTE(Sim_AutoOff);")
    rung("[XIC(Sim_Wait) ,XIC(Sim_Blue) ]OTE(Sim_Busy);")
    for k, interval in enumerate(PRESENCE, 1):
        rung(windows(interval) + f"OTE(Sim_Present{k});")

    # Una plantilla por tipo, papel y clase de permanencia. Los tags intermedios
    # pueden escribirse varias veces; cada tag que lee la app, una sola por scan.
    plan = {name: [(shapes[name], group.get(name, "Idle"), classes.get(name, 0), name in by_state)
                   for group in groups] for name in equipment}
    templates = {key: local(f"Sim_T{key[0]}_{key[1]}{key[2]}{'S' if key[3] else ''}",
                            type_of[key[0]])
                 for key in sorted({k for keys in plan.values() for k in keys})}
    for (shape, role, klass, state_presence), template in templates.items():
        fields = fields_by_shape[shape]

        def move(field, value, condition=""):
            if field in fields:
                rung(f"{condition}MOV({value},{template}.{fields[field][0]});")

        def output(field, condition=""):
            if field in fields:
                rung(f"{condition}OTE({template}.{fields[field][0]});")

        move("State", empty)
        move("Sequence1", IDLE)
        if role == "Idle":
            output("RedyToLoad")
        elif role == "P":
            move("State", occupied, "XIC(Sim_Busy)")
            move("Sequence1", BUSY, "XIC(Sim_Busy)")
            output("RedyToLoad", "XIO(Sim_Busy)")
        elif role == "S":
            move("State", occupied, "[XIC(Sim_Busy) ,XIC(Sim_Transfer) ]")
            move("Sequence1", BUSY, "[XIC(Sim_Busy) ,XIC(Sim_Transfer) ]")
            for interval, state in zip(DISCREPANCY, first.discrepancy_states):
                move("State", state, windows(interval))
            move("Sequence1", start_step, "XIC(Sim_Transfer)")
            if retry_steps:
                move("Sequence1", retry_steps[0], windows(RETRY))
            output("Unloading", "XIC(Sim_Transfer)")
            output("RedyToLoad", "XIO(Sim_Busy)XIO(Sim_Transfer)")
        else:
            move("Sequence1", LOADING, "XIC(Sim_Transfer)")
            move("State", occupied, "XIC(Sim_Hold)")
            move("Sequence1", BUSY, "XIC(Sim_Hold)")
            move("Sequence1", LOADED, "XIC(Sim_Pulse)")
            output("Loading", "XIC(Sim_Transfer)")
            output("Loaded", "XIC(Sim_Pulse)")
            output("RedyToLoad", "XIO(Sim_Transfer)XIO(Sim_Hold)XIO(Sim_Blue)")
        if klass:
            for field in PRESENCE_FIELDS:
                output(field, f"XIC(Sim_Present{klass})")
            # Con vecina en una regla de transferencia, STATE lo gobierna ese escenario
            if state_presence and role == "Idle":
                move("State", 2, f"XIC(Sim_Present{klass})")

    if zones:
        zone_fields = fields_by_shape["Zone"]
        template = local("Sim_TZone", type_of["Zone"])
        for field, condition in (("AutoOn", "XIO(Sim_AutoOff)"), ("AutoRun", "XIO(Sim_AutoOff)"),
                                 ("ManualOn", "XIC(Sim_AutoOff)"), ("ZoneOK", "")):
            if field in zone_fields:
                rung(f"{condition}OTE({template}.{zone_fields[field][0]});")

    rung("MOV(0,Sim_Step);")
    for number, interval in enumerate(STEPS, 1):
        rung(windows(interval) + f"MOV({number},Sim_Step);")
    rung("MOV(0,Sim_Scenario);")
    rung("NEQ(Sim_Step,0)[" + " ,".join(
        f"EQU(Sim_Group,{g})ADD(Sim_Step,{(g + 1) * 10},Sim_Scenario)"
        for g in range(len(groups))) + " ];")
    rung("MOV(Sim_Scenario,Sim_Escenario);")
    for name in zones:
        rung(f"COP(Sim_TZone,{name},1);")
    for name in equipment:
        sources = [templates[key] for key in plan[name]]
        if len(set(sources)) == 1:
            rung(f"COP({sources[0]},{name},1);")
        else:
            rung("[" + " ,".join(f"EQU(Sim_Group,{g})COP({source},{name},1)"
                                 for g, source in enumerate(sources)) + " ];")

    return to_xml(plant, revision, types, [(n, type_of[shapes[n]]) for n in equipment + zones],
                  program_tags, rungs)


def to_xml(plant, revision, types, controller_tags, program_tags, rungs):
    name = re.sub(r"\W", "_", f"SIM_{plant.upper()}")[:40]
    root = ET.Element("RSLogix5000Content", {
        "SchemaRevision": "1.0", "SoftwareRevision": revision, "TargetName": name,
        "TargetType": "Routine", "TargetSubType": "RLL", "ContainsContext": "true",
        "ExportDate": time.strftime("%a %b %d %H:%M:%S %Y"),
        "ExportOptions": "References NoRawData L5KData DecoratedData Context Dependencies "
                         "ForceProtectedEncoding AllProjDocTrans",
    })
    controller = ET.SubElement(root, "Controller", {"Use": "Context", "Name": "SIM_TEST_ONLY"})
    ET.SubElement(controller, "DataTypes", {"Use": "Context"}).extend(types)

    def tag(parent, tag_name, dtype, access, **extra):
        radix = {"Radix": "Decimal"} if dtype == "DINT" else {}
        ET.SubElement(parent, "Tag", {"Name": tag_name, "TagType": "Base", "DataType": dtype,
                                      **radix, "Constant": "false", "ExternalAccess": access,
                                      **extra})

    tags = ET.SubElement(controller, "Tags", {"Use": "Context"})
    for tag_name, dtype in controller_tags + [("Sim_Escenario", "DINT")]:
        tag(tags, tag_name, dtype, "Read/Write", Class="Standard")
    programs = ET.SubElement(controller, "Programs", {"Use": "Context"})
    program = ET.SubElement(programs, "Program", {"Use": "Context", "Name": "MainProgram"})
    local_tags = ET.SubElement(program, "Tags", {"Use": "Context"})
    for tag_name, dtype in program_tags:
        tag(local_tags, tag_name, dtype, "None")
    routines = ET.SubElement(program, "Routines", {"Use": "Context"})
    routine = ET.SubElement(routines, "Routine", {"Use": "Target", "Name": name, "Type": "RLL"})
    content = ET.SubElement(routine, "RLLContent")
    for number, (text, comment) in enumerate(rungs):
        node = ET.SubElement(content, "Rung", {"Number": str(number), "Type": "N"})
        if comment:
            ET.SubElement(node, "Comment").text = comment
        ET.SubElement(node, "Text").text = text
    ET.indent(root, space="  ")
    return root


def parse(text):
    def series(i, stop):
        items = []
        while i < len(text) and text[i] not in stop:
            if text[i] == " ":
                i += 1
            elif text[i] == "[":
                branches, i = [], i + 1
                while True:
                    branch, i = series(i, ",]")
                    branches.append(branch)
                    i += 1
                    if text[i - 1] == "]":
                        break
                items.append(("[", branches))
            else:
                match = re.compile(r"([A-Z]+)\(([^()]*)\)").match(text, i)
                assert match, f"rung no reconocido: {text}"
                items.append((match.group(1), match.group(2).split(",")))
                i = match.end()
        return items, i
    items, end = series(0, ";")
    assert text[end:] == ";", text
    return items


def check(root, plc):
    """Ejecuta la rutina en un modelo de scan y pasa sus muestras por las reglas de la app."""
    types = {
        t.get("Name"): {
            m.get("Name") + (f"[{i}]" if int(m.get("Dimension")) else ""): m.get("DataType")
            for m in t.find("Members") for i in range(max(int(m.get("Dimension")), 1))}
        for t in root.findall("./Controller/DataTypes/DataType")}
    controller = {t.get("Name"): t.get("DataType") for t in root.findall("./Controller/Tags/Tag")}
    local = {t.get("Name"): t.get("DataType")
             for t in root.findall("./Controller/Programs/Program/Tags/Tag")}

    def leaves(dtype):
        for member, kind in types[dtype].items():
            if kind in types:
                yield from (f"{member}.{path}" for path in leaves(kind))
            elif not member.startswith("ZZ_"):
                yield member

    bank_tags = {definition.tag for station in plc.stations
                 for field, definition in station.fields.items() if field in BANK_FIELDS}
    for definition in plc.tags:
        if definition.name in bank_tags:
            continue
        parts = definition.name.split(".")
        dtype = controller[parts[0]]
        for part in parts[1:]:
            dtype = types[dtype][part]
        assert dtype == {"BOOL": "BIT"}.get(definition.type, definition.type), definition.name

    program = [parse(r.findtext("Text")) for r in root.findall(".//Routine/RLLContent/Rung")]
    stations = [n for n, dtype in controller.items() if dtype in types]
    copy_paths = {dtype: list(leaves(dtype)) for dtype in types}
    state, written = {}, {}

    def value(arg):
        return int(arg) if re.fullmatch(r"-?\d+", arg) else state.get(arg, 0)

    def run(items, signal=True):
        for op, args in items:
            if op == "[":
                signal = any([run(branch, signal) for branch in args])
            elif op in ("GEQ", "LES", "EQU", "NEQ"):
                left, right = value(args[0]), value(args[1])
                signal = signal and {"GEQ": left >= right, "LES": left < right,
                                     "EQU": left == right, "NEQ": left != right}[op]
            elif op == "XIC":
                signal = signal and bool(value(args[0]))
            elif op == "XIO":
                signal = signal and not value(args[0])
            elif op == "OTE":
                state[args[0]] = signal
            elif op == "TON":
                timer = args[0]
                state[f"{timer}.ACC"] = min(value(f"{timer}.ACC") + SCAN_MS,
                                            value(f"{timer}.PRE")) if signal else 0
                state[f"{timer}.DN"] = signal and state[f"{timer}.ACC"] >= value(f"{timer}.PRE")
            elif signal and op == "MOV":
                state[args[1]] = value(args[0])
            elif signal and op == "ADD":
                state[args[2]] = value(args[0]) + value(args[1])
            elif signal and op == "COP":
                source, target = args[0], args[1]
                assert local[source] == controller[target], f"COP entre tipos: {args}"
                written[target] = written.get(target, 0) + 1
                for path in copy_paths[local[source]]:
                    state[f"{target}.{path}"] = state.get(f"{source}.{path}", 0)
            else:
                assert op in ("MOV", "ADD", "COP"), op
        return signal

    fields = {(s.name, f): d.tag for s in plc.stations for f, d in s.fields.items()}
    trackers = [rule.tracker("sim") for rule in plc.transfer_rules]
    episodes = [{} for _ in trackers]
    layout_groups = simulation_groups(plc)[0]
    groups = len(layout_groups)
    base = datetime(2026, 1, 1)
    for step in range(groups * (BLOCK + SCAN_MS) // SCAN_MS + 40):
        written.clear()
        for items in program:
            run(items)
        assert all(written.get(name) == 1 for name in stations), "un tag se escribe más de una vez"
        now = step * SCAN_MS
        if now % 500 == 225:
            snapshot = {tag.name: state.get(tag.name, 0) for tag in plc.tags}
            for tracker, found in zip(trackers, episodes):
                rows, _ = tracker.update(base + timedelta(milliseconds=now),
                                         lambda s, f: snapshot[fields[(s, f)]], 1.5)
                for row in rows:
                    found[(row["kind"], row["start_ts"])] = row

    end = str(base + timedelta(milliseconds=groups * BLOCK))
    dwell_index = 0
    dwell_order = sorted(r.station for r in plc.transfer_rules if isinstance(r, DwellRule))
    for tracker, found in zip(trackers, episodes):
        by_kind = defaultdict(list)
        for (kind, start), row in sorted(found.items(), key=lambda item: item[0][1]):
            if start < end:
                by_kind[kind].append(row)
        rule = tracker.rule
        if isinstance(rule, DwellRule):
            seconds = (3.0, 10.0, 20.0)[dwell_order.index(rule.station) % 3]
            checked = by_kind["permanencia"]
            expected = groups
            if "State" in rule.presence_fields:
                # Solo los bloques en los que ninguna regla de transferencia mueve su STATE
                idle = [g for g, group in enumerate(layout_groups) if rule.station not in group]
                checked = [r for r in checked if int(
                    (datetime.fromisoformat(r["start_ts"]) - base).total_seconds()
                    * 1000 // (BLOCK + SCAN_MS)) in idle]
                expected = len(idle)
            stays = [(r["status"], r["duration_s"]) for r in checked]
            assert stays == [("completo", seconds)] * expected, (rule.station, stays)
            dwell_index += 1
            continue
        waits = [(r["status"], r["duration_s"]) for r in by_kind["espera"]]
        assert waits == [("completo", 3.0), ("completo", 12.0), ("completo", 20.0),
                         ("completo", 8.0), ("interrumpido", 3.5)], (rule.station, waits)
        moves = [(r["status"], r["duration_s"]) for r in by_kind["transferencia"]]
        assert [d for _, d in moves] == [3.0, 8.0, 20.0], (rule.station, moves)
        if rule.complete_on_exit:
            assert all(s == "completo" for s, _ in moves), (rule.station, moves)
        if rule.discrepancy_states:
            faults = [r["duration_s"] for r in by_kind["discrepancia"]]
            assert faults == [8.0], (rule.station, faults)
    return (f"{len(plc.tags)} tags con tipo correcto; {len(trackers) - dwell_index} reglas de "
            f"espera y descarga y {dwell_index} de permanencia verificadas en {groups} grupo(s).")


def main():
    parser = argparse.ArgumentParser(description="Genera la simulación de una planta")
    parser.add_argument("planta")
    parser.add_argument("--salida", type=Path, help="por defecto sim_<planta>.L5X")
    parser.add_argument("--revision", default="36.00", help="versión de Studio 5000")
    parser.add_argument("--sobrescribir", action="store_true")
    args = parser.parse_args()

    out = args.salida or ROOT / f"sim_{args.planta}.L5X"
    if out.exists() and not args.sobrescribir:
        raise SystemExit(f"{out} ya existe; usa --sobrescribir o --salida.")
    plc = create_plcs_from_config(str(ROOT / "plantas" / args.planta / "plc_config.json"))[0]
    root = build(plc, args.planta, args.revision)
    summary = check(root, plc)
    out.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
    print(f"{out}\n{summary}\nComprobado solo en un modelo offline: falta importarlo y "
          "ejecutarlo en el PLC de pruebas.")


if __name__ == "__main__":
    main()
