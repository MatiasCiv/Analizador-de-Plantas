import re
import openpyxl
from openpyxl.utils import get_column_letter
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPen
from PySide6.QtWidgets import QGraphicsScene

# Palabras de una celda; solo cuentan como estación las que la planta declara
WORD_PATTERN = re.compile(r"\w+")

# Factores de conversión de unidades Excel a píxeles de pantalla
COL_WIDTH_SCALE = 9.0
ROW_HEIGHT_SCALE = 0.85
DEFAULT_COL_WIDTH = 8.43
DEFAULT_ROW_HEIGHT = 15.0

def _excel_color_to_qcolor(fill) -> QColor:
    """Convierte el relleno de fondo de una celda Excel a QColor tenue de fondo."""
    if not fill or fill.fill_type is None:
        return QColor(245, 245, 245, 120)
    fg = fill.fgColor
    if fg and fg.type == "rgb" and fg.rgb and len(fg.rgb) == 8:
        hex_rgb = fg.rgb[2:]  # Quitar canal alfa ARGB de Excel
        if hex_rgb != "000000":
            c = QColor(f"#{hex_rgb}")
            c.setAlpha(110)
            return c
    return QColor(220, 220, 220, 140)

class StationMarker:
    """
    Color y texto de una estación. Sus celdas pueden estar compartidas con otras
    (estación fusionada); quien pinta decide cómo combinarlas.
    """

    def __init__(self, brush):
        self.items = []
        self._brush = brush
        self._tooltip = ""
        self._visible = True

    def setBrush(self, brush):
        self._brush = brush

    def setVisible(self, visible):
        self._visible = visible

    def setToolTip(self, text):
        self._tooltip = text

    def brush(self):
        return self._brush

    def toolTip(self):
        return self._tooltip

    def isVisible(self):
        return self._visible


def render_xlsx_to_scene(
    xlsx_path: str,
    scene: QGraphicsScene,
    known_stations: set[str],
    default_station_color: QColor,
    sheet_name: str | None = None,
) -> dict[str, object]:
    """
    Renderiza una hoja Excel de PFD directamente en una QGraphicsScene de PySide6
    y devuelve el diccionario {nombre_estacion: StationMarker} perfectamente alineado.
    """
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    ws = wb[sheet_name] if sheet_name else wb.active

    max_row = ws.max_row
    max_col = ws.max_column

    # 1. Calcular coordenadas X acumuladas por columna real de Excel
    col_x = [0.0] * (max_col + 2)
    for c in range(1, max_col + 1):
        letter = get_column_letter(c)
        dim = ws.column_dimensions.get(letter)
        w = dim.width if (dim and dim.width is not None) else DEFAULT_COL_WIDTH
        col_x[c + 1] = col_x[c] + (w * COL_WIDTH_SCALE)

    # 2. Calcular coordenadas Y acumuladas por fila real de Excel
    row_y = [0.0] * (max_row + 2)
    for r in range(1, max_row + 1):
        dim = ws.row_dimensions.get(r)
        h = dim.height if (dim and dim.height is not None) else DEFAULT_ROW_HEIGHT
        row_y[r + 1] = row_y[r] + (h * ROW_HEIGHT_SCALE)

    # 3. Mapear celdas combinadas (merged cells)
    merged_lookup = {}
    skip_cells = set()
    for m_range in ws.merged_cells.ranges:
        merged_lookup[(m_range.min_row, m_range.min_col)] = (
            m_range.min_row, m_range.min_col, m_range.max_row, m_range.max_col
        )
        for r in range(m_range.min_row, m_range.max_row + 1):
            for c in range(m_range.min_col, m_range.max_col + 1):
                if (r, c) != (m_range.min_row, m_range.min_col):
                    skip_cells.add((r, c))

    markers = {}
    font = QFont("Segoe UI", 7)
    border_pen_static = QPen(QColor(180, 180, 180, 140), 0.8)
    border_pen_station = QPen(QColor("#2c3e50"), 1.8)

    # 4. Dibujar celdas y vincular estaciones
    for r in range(1, max_row + 1):
        for c in range(1, max_col + 1):
            if (r, c) in skip_cells:
                continue

            r1, c1, r2, c2 = merged_lookup.get((r, c), (r, c, r, c))
            x = col_x[c1]
            y = row_y[r1]
            w = col_x[c2 + 1] - x
            h = row_y[r2 + 1] - y

            cell = ws.cell(row=r1, column=c1)
            text = str(cell.value).strip() if cell.value is not None else ""

            # Buscar si la celda representa una o varias estaciones conocidas
            matches = list(dict.fromkeys(
                m for m in WORD_PATTERN.findall(text) if m in known_stations))

            if matches:
                # Un solo rectángulo por celda, compartido por las estaciones fusionadas
                rect_item = scene.addRect(
                    x, y, w, h,
                    border_pen_station,
                    QBrush(default_station_color),
                )
                rect_item.setZValue(2)
                for st_name in matches:
                    marker = markers.setdefault(
                        st_name, StationMarker(QBrush(default_station_color)))
                    marker.items.append(rect_item)
                    marker.setToolTip(f"{st_name}: estado nominal")
            else:
                # Dibujar celda de fondo del plano (si tiene texto o color)
                has_fill = cell.fill and cell.fill.fill_type is not None
                if text or has_fill:
                    bg_rect = scene.addRect(
                        x, y, w, h,
                        border_pen_static,
                        QBrush(_excel_color_to_qcolor(cell.fill)),
                    )
                    bg_rect.setZValue(0)

            # Añadir texto legible encima de la celda
            if text:
                txt_item = scene.addText(text, font)
                txt_item.setDefaultTextColor(QColor("#1a1a1a"))
                txt_item.setPos(x + 2, y + 1)
                txt_item.setZValue(3)

    return markers
