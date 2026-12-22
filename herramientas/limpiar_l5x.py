"""
Extrae del L5X los XML ligeros que usa el análisis, sin hardware ni históricos.

    python herramientas/limpiar_l5x.py <planta>
"""
import sys
import os
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def ruta_l5x(plant_dir):
    """El único programa exportado de la carpeta de la planta."""
    programs = sorted(Path(plant_dir).glob("*.[Ll]5[Xx]"))
    if len(programs) != 1:
        raise SystemExit(f"Se esperaba un único .L5X en {plant_dir}; hay {len(programs)}.")
    return programs[0]


def dividir_l5x(ruta_l5x, carpeta_salida="tmp_l5x"):
    if not os.path.exists(ruta_l5x):
        print(f"Error: No se encuentra '{ruta_l5x}'")
        sys.exit(1)

    os.makedirs(carpeta_salida, exist_ok=True)
    print(f"Procesando '{ruta_l5x}' -> '{carpeta_salida}/'...")

    tree = ET.parse(ruta_l5x)
    controller = tree.getroot().find("Controller")
    if controller is None:
        print("Error: Nodo <Controller> no encontrado.")
        sys.exit(1)

    # Limpiar atributos visuales innecesarios
    for elem in controller.iter():
        for attr in ["X", "Y", "Width", "Height", "OperandExpanded"]:
            elem.attrib.pop(attr, None)

    # 1. Extraer DataTypes (UDTs) - clave para verificar miembros reales por planta
    udts = controller.find("DataTypes")
    if udts is not None:
        ET.ElementTree(udts).write(os.path.join(carpeta_salida, "udts.xml"), encoding="utf-8", xml_declaration=True)

    # 2. Extraer AOIs
    aois = controller.find("AddOnInstructionDefinitions")
    if aois is not None:
        ET.ElementTree(aois).write(os.path.join(carpeta_salida, "aois.xml"), encoding="utf-8", xml_declaration=True)

    # 3. Extraer Tags (filtrando históricos gigantes HISTO_*)
    tags = controller.find("Tags")
    if tags is not None:
        for tag in list(tags.findall("Tag")):
            if tag.get("Name", "").startswith("HISTO_"):
                tags.remove(tag)
        ET.ElementTree(tags).write(os.path.join(carpeta_salida, "tags.xml"), encoding="utf-8", xml_declaration=True)

    # 4. Extraer Programs
    programs = controller.find("Programs")
    if programs is not None:
        ET.ElementTree(programs).write(os.path.join(carpeta_salida, "programs.xml"), encoding="utf-8", xml_declaration=True)

    print(f"Archivos generados en '{carpeta_salida}/': udts.xml, aois.xml, tags.xml, programs.xml")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    planta = sys.argv[1]
    dividir_l5x(ruta_l5x(ROOT / "plantas" / planta), ROOT / "tmp_l5x" / planta)
