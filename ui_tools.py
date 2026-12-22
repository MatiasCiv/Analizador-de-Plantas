# ui_tools.py

import time
# ui_tools.py

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QGroupBox,
    QScrollArea, QLabel
)
from PySide6.QtCore import Qt





def create_plc_visual_card(plc):
    """
    Crea una tarjeta visual para un PLC.
    Devuelve:
      - widget de la tarjeta
      - diccionario { (plc_name, tag) : widget_info }
    """

    visual_refs = {}

    # =============================
    # CONTENEDOR PLC
    # =============================
    plc_box = QGroupBox(plc.name)
    plc_box.setStyleSheet("""
        QGroupBox {
            font-size: 18px;
            font-weight: bold;
            padding-top: 24px;
        }
        QGroupBox::title {
            subcontrol-origin: margin;
            subcontrol-position: top center;
            padding: 0 10px;
        }
    """)


    plc_layout = QVBoxLayout(plc_box)
    plc_layout.setSpacing(12)

    # =============================
    # SCROLL INTERNO
    # =============================
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.NoFrame)

    content = QWidget()
    content_layout = QVBoxLayout(content)
    content_layout.setSpacing(16)

    # =============================
    # VARIABLES
    # =============================
    for station in plc.stations:
        for field_name, field in station.fields.items():

            box = QWidget()
            v = QVBoxLayout(box)
            v.setSpacing(6)

            # --- Nombre (station + field) ---
            zone = f" ({station.zone})" if station.zone else ""
            lbl_name = QLabel(f"{station.name}{zone} · {field_name}")
            lbl_name.setAlignment(Qt.AlignCenter)
            lbl_name.setWordWrap(True)
            lbl_name.setStyleSheet("""
                font-size: 13px;
                color: #444444;
            """)

            # --- Valor principal ---
            lbl_value = QLabel("---")
            lbl_value.setAlignment(Qt.AlignCenter)
            lbl_value.setStyleSheet("""
                font-size: 20px;
                font-weight: bold;
                color: #000000;
            """)

            v.addWidget(lbl_name)
            v.addWidget(lbl_value)
            content_layout.addWidget(box)

            # Guardar referencia para actualización
            visual_refs[(plc.name, field.tag)] = {
                "label": lbl_value,
                "type": field.type,
            }

    for station_name in plc.unavailable_stations:
        label = QLabel(f"{station_name} · Sin dato (estado no validado)")
        label.setWordWrap(True)
        content_layout.addWidget(label)

    content_layout.addStretch()
    scroll.setWidget(content)
    plc_layout.addWidget(scroll)

    return plc_box, visual_refs

# ==================================================
# EVENT LOGIC
# ==================================================


def should_log_event(
    cache,
    plc_name,
    station_name,
    current_ctx,
    *,
    use_last_value=True,
    ignore_fields=None,
):
    """
    Decide si registrar un estado de STATION.

    - use_last_value = True  → registrar SOLO si cambia algo
    - use_last_value = False → registrar SIEMPRE (cada ciclo)

    current_ctx: dict con TODOS los fields actuales
    """

    key = (plc_name, station_name)
    last_ctx = cache.get(key)

    # Campos que NO disparan evento (timers)
    ignore_fields = ignore_fields or []

    # ✅ MODO CONTINUO: registrar siempre
    if not use_last_value:
        cache[key] = current_ctx.copy()
        return True

    # ✅ PRIMER REGISTRO: siempre
    if last_ctx is None:
        cache[key] = current_ctx.copy()
        return True

    # ✅ MODO CHANGE‑BASED: comparar estados
    for field, value in current_ctx.items():
        if field in ignore_fields:
            continue

        if last_ctx.get(field) != value:
            cache[key] = current_ctx.copy()
            return True

    # ❌ No hay cambios relevantes
    return False




# ==================================================
# LOGGING
# ==================================================

def safe_log(ui, msg):
    """
    Log seguro: imprime por consola si la UI aún no está lista.
    """

    ts = time.strftime("%H:%M:%S")

    if not hasattr(ui, "log_text"):
        print(f"[{ts}] {msg}")
        return

    # Filtros visuales (si existen)
    if msg.startswith("[STATUS]") and hasattr(ui, "chk_log_status"):
        if not ui.chk_log_status.isChecked():
            return

    if msg.startswith("[LATENCY]") and hasattr(ui, "chk_log_latency"):
        if not ui.chk_log_latency.isChecked():
            return

    if msg.startswith("[VALUE]") and hasattr(ui, "chk_log_values"):
        if not ui.chk_log_values.isChecked():
            return

    if msg.startswith("[ARRAY]") and hasattr(ui, "chk_log_arrays"):
        if not ui.chk_log_arrays.isChecked():
            return

    ui.log_text.append(f"[{ts}] {msg}")


    