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
# DB READER WORKER (READ ONLY)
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
# QUERY WINDOW
# =====================================================
class QueryWindow(QMainWindow):
    def __init__(self, db_path):
        super().__init__()

        self.db_path = db_path
        self.setWindowTitle("Histórico STATION")
        self.resize(1500, 800)
        self.setAttribute(Qt.WA_DeleteOnClose)

        # ---------------- UI ----------------
        central = QWidget(self)
        self.setCentralWidget(central)
        main_l = QVBoxLayout(central)

        # -------- Filters --------
        fl = QHBoxLayout()

        self.ed_plc = QLineEdit()
        self.ed_plc.setPlaceholderText("PLC")

        self.ed_station = QLineEdit()
        self.ed_station.setPlaceholderText("Station")

        self.ed_seq1 = QLineEdit()
        self.ed_seq1.setPlaceholderText("Sequence1")

        self.date_from = QDateEdit()
        self.date_from.setCalendarPopup(True)
        self.date_from.setDateTime(
            datetime.now().replace(hour=0, minute=0, second=0)
        )

        self.date_to = QDateEdit()
        self.date_to.setCalendarPopup(True)
        self.date_to.setDateTime(datetime.now())

        btn_run = QPushButton("Ejecutar consulta")
        btn_run.clicked.connect(self.run_query)

        fl.addWidget(QLabel("PLC:"))
        fl.addWidget(self.ed_plc)
        fl.addWidget(QLabel("Station:"))
        fl.addWidget(self.ed_station)
        fl.addWidget(QLabel("Seq1:"))
        fl.addWidget(self.ed_seq1)
        fl.addWidget(QLabel("Desde:"))
        fl.addWidget(self.date_from)
        fl.addWidget(QLabel("Hasta:"))
        fl.addWidget(self.date_to)
        fl.addWidget(btn_run)

        main_l.addLayout(fl)

        # -------- Table --------
        headers = [
            "Timestamp", "PLC", "Station",
            "Sequence1", "State", "AutoOn", "AutoRun", "ManualOn",
            "ZoneOK", "FaultActive"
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
        seq1 = self.ed_seq1.text().strip()

        ts_from = self.date_from.date().toString("yyyy-MM-dd") + " 00:00:00"
        ts_to = self.date_to.date().toString("yyyy-MM-dd") + " 23:59:59.999"

        sql = """
            SELECT
                timestamp,
                plc,
                station,
                sequence1,
                state,
                auto_on,
                auto_run,
                manual_on,
                zone_ok,
                fault_active
            FROM events
            WHERE entity = 'STATION'
              AND timestamp BETWEEN ? AND ?
        """

        params = [ts_from, ts_to]

        if plc:
            sql += " AND plc = ?"
            params.append(plc)

        if station:
            sql += " AND station = ?"
            params.append(station)

        if seq1:
            sql += " AND sequence1 = ?"
            params.append(seq1)

        sql += " ORDER BY timestamp DESC LIMIT 2000"

        self.lbl_status.setText("Consultando...")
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
        self.lbl_status.setText(f"{len(rows)} registros encontrados")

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
    w = QueryWindow(DB_PATH)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()