"""
Crea la carpeta de una planta nueva con sus plantillas de configuración.

    python herramientas/nueva_planta.py <planta> [--ip 0.0.0.0] [--ip-pruebas 0.0.0.0]
"""
import argparse
import ipaddress
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def crear(name, ip, test_ip, root=ROOT):
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise SystemExit("Usa solo minúsculas, números y guion bajo en el nombre.")
    plant = root / "plantas" / name
    # La carpeta puede existir ya con el L5X y el plano dentro
    for existing in ("plc_config.json", "plc_test.json"):
        if (plant / existing).exists():
            raise SystemExit(f"{plant / existing} ya existe; no se modifica.")
    plc_name = f"PLC_{name.upper()}"
    config = {
        "general": {
            "default_refresh_ms": 500, "slow_refresh_ms": 3000, "pfd_xlsx": "",
            "default_base_time_s": 5.0, "min_refresh_ms": 100, "max_refresh_ms": 2000,
            "log_level": "INFO",
        },
        "plcs": [{
            "name": plc_name, "enabled": True, "ip": str(ipaddress.IPv4Address(ip)),
            "slot": 0, "timeout_ms": 1000, "stations": [], "transfer_rules": [],
            "dwell_rules": [], "field_templates": {}, "rule_only_stations": [],
        }],
    }
    test = {"plc_name": plc_name, "ip": str(ipaddress.IPv4Address(test_ip))}
    (plant / "data").mkdir(parents=True, exist_ok=True)
    for filename, content in (("plc_config.json", config), ("plc_test.json", test)):
        (plant / filename).write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
    return plant


def main():
    parser = argparse.ArgumentParser(description="Alta de una planta nueva")
    parser.add_argument("planta")
    parser.add_argument("--ip", default="0.0.0.0", help="IP del PLC de la planta")
    parser.add_argument("--ip-pruebas", default="0.0.0.0", help="IP del PLC de pruebas")
    args = parser.parse_args()
    plant = crear(args.planta, args.ip, args.ip_pruebas)
    print(f"Creada {plant}\n"
          "1. Copia en ella el .L5X exportado y el PFD .xlsx.\n"
          '2. Escribe el nombre del plano en general.pfd_xlsx de plc_config.json.\n'
          f"3. python herramientas/analizar_planta.py {args.planta}\n"
          "4. Revisa el informe y la propuesta antes de copiarla a plc_config.json.\n"
          f"5. python UI.py --planta {args.planta} --test")


if __name__ == "__main__":
    main()
