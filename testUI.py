import sys
import sqlite3
from PySide6.QtCore import Qt, QThread, Signal, Slot, QObject
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QDateEdit,
)
from datetime import datetime
import os


# =====================================================
# DB READER WORKER
# =====================================================
class DBReaderWorker(QObject):
    result_ready = Signal(list)
    error = Signal(str)

    def __init__(self, db_path):
        super().__init__()
        self.db_path = db_path

    @Slot(str, tuple)
    def run_query(self, sql, params):
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            cursor = conn.cursor()
            cursor.execute(sql, params)
            rows = cursor.fetchall()
            conn.close()
            self.result_ready.emit(rows)
        except Exception as e:
            self.error.emit(str(e))


# =====================================================
# SEQUENCE DURATION WINDOW
# =====================================================
class SequenceDurationWindow(QMainWindow):
    def __init__(self, db_path):
        super().__init__()

        self.db_path = db_path
        self.setWindowTitle("Duración del Rango de Etapas (STATION)")
        self.resize(1200, 600)
        self.setAttribute(Qt.WA_DeleteOnClose)

        # ---------------- UI ----------------
        central = QWidget(self)
        self.setCentralWidget(central)
        main_l = QVBoxLayout(central)

        # -------- Filters --------
        fl = QHBoxLayout()

        self.ed_plc = QLineEdit()
        self.ed_plc.setPlaceholderText("PLC")
        self.ed_plc.setMaximumWidth(80)

        self.ed_station = QLineEdit()
        self.ed_station.setPlaceholderText("Station")
        self.ed_station.setMaximumWidth(100)

        # NUEVOS CAMPOS DE ETAPAS
        self.ed_seq_start = QLineEdit()
        self.ed_seq_start.setPlaceholderText("Ej: 200")
        self.ed_seq_start.setText("200")
        self.ed_seq_start.setMaximumWidth(70)

        self.ed_seq_end = QLineEdit()
        self.ed_seq_end.setPlaceholderText("Ej: 600")
        self.ed_seq_end.setText("600")
        self.ed_seq_end.setMaximumWidth(70)

        self.date_from = QDateEdit()
        self.date_from.setCalendarPopup(True)
        self.date_from.setDateTime(
            datetime.now().replace(hour=0, minute=0, second=0)
        )

        self.date_to = QDateEdit()
        self.date_to.setCalendarPopup(True)
        self.date_to.setDateTime(datetime.now())

        btn_run = QPushButton("Calcular Ciclo")
        btn_run.clicked.connect(self.run_query)

        fl.addWidget(QLabel("PLC:"))
        fl.addWidget(self.ed_plc)
        fl.addWidget(QLabel("Station:"))
        fl.addWidget(self.ed_station)
        fl.addWidget(QLabel("Etapa Inicial:"))
        fl.addWidget(self.ed_seq_start)
        fl.addWidget(QLabel("Etapa Final:"))
        fl.addWidget(self.ed_seq_end)
        fl.addWidget(QLabel("Desde:"))
        fl.addWidget(self.date_from)
        fl.addWidget(QLabel("Hasta:"))
        fl.addWidget(self.date_to)
        fl.addWidget(btn_run)

        main_l.addLayout(fl)

        # -------- Table --------
        headers = [
            "Station",
            "Etapa Inicio",
            "Etapa Fin",
            "Hora Entrada Inicio",
            "Hora Entrada Fin",
            "Tiempo de Ciclo (s)"
        ]

        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setStretchLastSection(True)
        main_l.addWidget(self.table)

        self.lbl_status = QLabel("")
        main_l.addWidget(self.lbl_status)

        # ---------------- DB THREAD ----------------
        self.db_thread = QThread()
        self.db_worker = DBReaderWorker(self.db_path)
        self.db_worker.moveToThread(self.db_thread)
        self.db_worker.result_ready.connect(self.on_result)
        self.db_worker.error.connect(self.on_error)
        self.db_thread.start()

    # =====================================================
    # QUERY LOGIC
    # =====================================================
    def run_query(self):
        plc = self.ed_plc.text().strip()
        station = self.ed_station.text().strip()
        seq_start = self.ed_seq_start.text().strip()
        seq_end = self.ed_seq_end.text().strip()

        if not seq_start or not seq_end:
            QMessageBox.warning(self, "Campos vacíos", "Debes definir una etapa inicial y final.")
            return

        ts_from = self.date_from.date().toString("yyyy-MM-dd") + " 00:00:00"
        ts_to = self.date_to.date().toString("yyyy-MM-dd") + " 23:59:59.999"

        # SQL AVANZADA PARA CALCULAR TIEMPO ENTRE ETAPAS NO CONSECUTIVAS
        sql = """
            WITH Filtrados AS (
                -- 1. Extraemos solo los eventos válidos de las estaciones en el tiempo indicado
                SELECT plc, station, sequence1, timestamp
                FROM events
                WHERE entity = 'STATION'
                  AND timestamp BETWEEN ? AND ?
            ),
            Marcados AS (
                -- 2. Identificamos cuándo se inicia un ciclo (cuando entramos a la etapa origen)
                SELECT plc, station, sequence1, timestamp,
                       SUM(CASE WHEN sequence1 = ? THEN 1 ELSE 0 END) OVER (
                           PARTITION BY station 
                           ORDER BY timestamp
                       ) AS ciclo_id
                FROM Filtrados
            ),
            Agrupados AS (
                -- 3. Buscamos el tiempo mínimo de entrada a la etapa inicial y etapa final por cada ciclo
                SELECT 
                    station,
                    ciclo_id,
                    MIN(CASE WHEN sequence1 = ? THEN timestamp END) AS t_inicial,
                    MIN(CASE WHEN sequence1 = ? THEN timestamp END) AS t_final,
                    ? AS e_inicio,
                    ? AS e_fin
                FROM Marcados
                GROUP BY plc, station, ciclo_id
            )
            -- 4. Filtramos los ciclos donde efectivamente se recorrieron ambas etapas en orden cronológico
            SELECT 
                station,
                e_inicio,
                e_fin,
                t_inicial,
                t_final,
                ROUND((julianday(t_final) - julianday(t_inicial)) * 86400, 3) AS duration_seconds
            FROM Agrupados
            WHERE t_inicial IS NOT NULL 
              AND t_final IS NOT NULL 
              AND t_final > t_inicial
        """

        params = [ts_from, ts_to, seq_start, seq_start, seq_end, seq_start, seq_end]

        # Inyección dinámica de filtros opcionales
        if plc:
            # Reemplazamos la condición final inyectando el filtro antes del ordenamiento si es necesario
            sql = f"SELECT * FROM ({sql}) WHERE 1=1"
            sql += " AND station IN (SELECT station FROM events WHERE plc = ?)"
            params.append(plc)
            
        if station:
            if "WHERE 1=1" not in sql:
                sql = f"SELECT * FROM ({sql}) WHERE station = ?"
            else:
                sql += " AND station = ?"
            params.append(station)
        else:
            if "WHERE 1=1" not in sql:
                sql = f"SELECT * FROM ({sql})"

        sql += " ORDER BY t_inicial DESC LIMIT 1000"

        self.lbl_status.setText("Calculando rangos de ciclo...")
        self.db_worker.run_query(sql, tuple(params))

    @Slot(list)
    def on_result(self, rows):
        self.table.setRowCount(0)
        for row in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for col, value in enumerate(row):
                self.table.setItem(
                    r, col,
                    QTableWidgetItem("" if value is None else str(value))
                )
        self.lbl_status.setText(f"{len(rows)} ciclos medidos encontrados")

    @Slot(str)
    def on_error(self, msg):
        QMessageBox.critical(self, "Error DB", msg)
        self.lbl_status.setText("Error en consulta")

    def closeEvent(self, event):
        self.db_thread.quit()
        self.db_thread.wait()
        event.accept()


# =====================================================
# MAIN
# =====================================================
def main():
    app = QApplication(sys.argv)
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    DB_PATH = os.path.join(BASE_DIR, "data", "scada.db")
    w = SequenceDurationWindow(DB_PATH)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
