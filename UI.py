import argparse
import ipaddress
import json
import sys
import time
from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QTextEdit,
    QSlider,
    QCheckBox,
    QScrollArea,
    QMessageBox,
)

from db_worker import DBWorker
from fifo_buffer import FIFOBuffer
from PySide6.QtCore import QThread
import os
from ui_tools import safe_log, should_log_event, create_plc_visual_card
from plc_worker import PLCWorker
from plc_factory import create_plcs_from_config
from query_ui import QueryWindow
from heatmap_ui import HeatmapWindow
from datetime import datetime


class MainWindow(QMainWindow):
    def __init__(self, plcs, db_path=None, test_mode=False):
        super().__init__()
        self.plcs = plcs
        self.visual_widgets = {}
        self.query_window = None
        self.heatmap_window = None
        self.plc_threads = {}
        self.plc_workers = {}
        self.use_last_value_filter = True
        self.plc_status_labels = {}
        self.plc_latency_labels = {}

        self.event_cache = {
            "last_value": {},
            "last_time": {}
        }

        # =============================
        # MODELO RUNTIME POR TAG (DESDE PLCDefinition)
        # =============================
        self.entity_by_tag = {}
        self.entity_context = {}
        self.trackers = {
            plc.name: [rule.tracker(plc.name)
                       for rule in (*plc.transfer_rules, *plc.block_rules, *plc.bank_rules,
                                    *plc.destacker_rules)]
            for plc in self.plcs
        }
        self.live_snapshots = {}

        for plc in self.plcs:
            for tag, info in plc.entity_by_tag.items():
                self.entity_by_tag[(plc.name, tag)] = {
                    "plc": plc.name,
                    **info,
                }


        # =============================
        # HILO SQLITE
        # =============================

        BASE_DIR = os.path.dirname(os.path.abspath(__file__))
        DATA_DIR = os.path.join(BASE_DIR, "data")
        DB_PATH = db_path or os.path.join(DATA_DIR, "scada.db")
        self.db_path = DB_PATH
        safe_log(self, f"[DB] Ruta de base de datos: {DB_PATH}")

        # Asegurar carpeta
        os.makedirs(DATA_DIR, exist_ok=True)

        self.db_thread = QThread()
        self.db_worker = DBWorker(DB_PATH)
        self.db_worker.moveToThread(self.db_thread)

        self.db_thread.started.connect(self.db_worker.init_db)
        self.db_worker.error.connect(
            lambda e: self.log(f"[ERROR][DB] {e}")
        )

        self.db_thread.start()

        # Buffer FIFO para eventos
        self.fifo = FIFOBuffer(max_size=50)
        self.chk_use_last_value = QCheckBox("Filtrar el guardado por último valor")
        self.chk_use_last_value.setChecked(True)  # ✅ por defecto ACTIVADO   
        self.chk_use_last_value.toggled.connect(self._on_toggle_last_value_filter)
        

        # =============================
        # UI BÁSICA
        # =============================
        self.setWindowTitle("SCADA HMI - PRUEBAS" if test_mode else "SCADA HMI")
        self.resize(1400, 900)

        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # =============================
        # ZONA PLCs
        # =============================
        plc_container = QWidget()
        plc_layout = QVBoxLayout(plc_container)

        for plc in self.plcs:
            row = QWidget()
            row_l = QHBoxLayout(row)

            btn_c = QPushButton("Conectar")
            btn_d = QPushButton("Desconectar")

            lbl_name = QLabel(plc.name)
            lbl_name.setFixedWidth(200)

            lbl_status = QLabel("Desconectado")
            lbl_status.setFixedWidth(120)

            lbl_latency = QLabel("Lat: --- ms")
            lbl_latency.setFixedWidth(120)

            self.plc_status_labels[plc.name] = lbl_status
            self.plc_latency_labels[plc.name] = lbl_latency

            speed_lbl = QLabel(f"SEQ: {plc.refresh_ms} ms")
            zone_lbl = QLabel(f"Zona: {plc.slow_refresh_ms} ms")
            speed_sl = QSlider(Qt.Horizontal)
            speed_sl.setMinimum(1)
            speed_sl.setMaximum(20)
            speed_sl.setValue(plc.refresh_ms // 100)
            speed_sl.setFixedWidth(180)

            btn_c.clicked.connect(
                lambda _, p=plc: self.on_connect_plc(p)
            )
            btn_d.clicked.connect(
                lambda _, p=plc: self.on_disconnect_plc(p)
            )
            speed_sl.valueChanged.connect(
                lambda v, p=plc, lbl=speed_lbl:
                self.on_speed_changed(p, lbl, v)
            )

            row_l.addWidget(btn_c)
            row_l.addWidget(btn_d)
            row_l.addWidget(lbl_name)
            row_l.addWidget(lbl_status)
            row_l.addWidget(lbl_latency)
            row_l.addWidget(speed_lbl)
            row_l.addWidget(speed_sl)
            row_l.addWidget(zone_lbl)
            row_l.addStretch()

            plc_layout.addWidget(row)

        main_layout.addWidget(plc_container)

        # ==================================================
        # BOTÓN CONSULTAS / HISTÓRICO
        # ==================================================
        btn_queries = QPushButton("📊 Consultas / Histórico")
        btn_queries.setFixedHeight(32)
        btn_queries.clicked.connect(self.open_query_window)

        

        main_layout.addWidget(btn_queries)
        btn_heatmap = QPushButton("Mapa de calor")
        btn_heatmap.clicked.connect(self.open_heatmap)
        main_layout.addWidget(btn_heatmap)
        main_layout.addWidget(self.chk_use_last_value)

        # =============================
        # CARDS
        # =============================
        cards = self._create_visual_cards()
        main_layout.addWidget(cards)

       

        # =============================
        # LOG
        # =============================
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)

        filters = QHBoxLayout()
        self.chk_log_latency = QCheckBox("Latencia")
        self.chk_log_latency.setChecked(True)
        filters.addWidget(self.chk_log_latency)
        filters.addStretch()

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)

        log_layout.addLayout(filters)
        log_layout.addWidget(self.log_text)

        main_layout.addWidget(log_box)

        self.log("Aplicación iniciada")

    # ==================================================
    # CARDS
    # ==================================================

    def _create_visual_cards(self):
        container = QWidget()
        layout = QHBoxLayout(container)

        for plc in self.plcs:
            card, refs = create_plc_visual_card(plc)

            layout.addWidget(card)

            # Integrar referencias en el diccionario principal
            self.visual_widgets.update(refs)

        return container


    # ==================================================
    # PLC CONTROL
    # ==================================================
    def on_connect_plc(self, plc):
        if plc.name in self.plc_workers:
            return

        self.plc_status_labels[plc.name].setText("Conectando...")

        t = QThread()
        w = PLCWorker(plc)
        w.moveToThread(t)

        w.data_read.connect(self.on_data_read)
        w.error.connect(self.on_plc_error)
        w.status_changed.connect(
            lambda ok, p=plc.name:
            self.plc_status_labels[p].setText(
                "Conectado" if ok else "Desconectado"
            )
        )

        t.started.connect(w.run)

        self.plc_threads[plc.name] = t
        self.plc_workers[plc.name] = w

        t.start()

    def on_disconnect_plc(self, plc):
        if plc.name not in self.plc_workers:
            return

        worker = self.plc_workers.pop(plc.name)
        thread = self.plc_threads.pop(plc.name)

        worker.stop()
        thread.quit()
        thread.wait()

        worker.deleteLater()
        thread.deleteLater()

        self.on_data_read(plc.name, {tag.name: None for tag in plc.tags}, None)
        self.plc_status_labels[plc.name].setText("Desconectado")
        self.plc_latency_labels[plc.name].setText("Lat: --- ms")

    # ==================================================
    # EVENTOS
    # ==================================================

    def on_data_read(self, plc_name, values, latency, timestamp=None):
        # =============================
        # 1️⃣ LATENCIA
        # =============================
        if latency is not None and plc_name in self.plc_latency_labels and self.chk_log_latency.isChecked():
            self.plc_latency_labels[plc_name].setText(
                f"Lat: {latency:.0f} ms"
            )
            self.log(f"[LATENCY] {plc_name} {latency:.0f} ms")

        # =============================
        # 2️⃣ VISUALIZACIÓN + CONTEXTO
        # =============================
        updated_stations = set()
        for tag, value in values.items():
            key = (plc_name, tag)

            # --- Visualización ---
            if key in self.visual_widgets:
                widget_info = self.visual_widgets[key]
                lbl = widget_info["label"]
                tag_type = widget_info.get("type", "").upper()

                if value is None:
                    text = "Sin dato"
                elif tag_type == "STRING" and isinstance(value, (bytes, bytearray)):
                    text = self.plc_bytes_rockwell_string(value)
                elif isinstance(value, bool):
                    text = "ON" if value else "OFF"
                else:
                    text = str(value)

                lbl.setText(text)

            # --- Contexto por station ---
            info = self.entity_by_tag.get(key)
            if not info:
                continue

            station = info["station"]
            field = info["field"]
            updated_stations.add(station)

            ctx = self.entity_context.setdefault((plc_name, station), {})
            if isinstance(value, (bytes, bytearray)):
                ctx[field] = self.plc_bytes_rockwell_string(value)
            else:
                ctx[field] = value

        # =============================
        # 3️⃣ REGISTRO EN SQLITE (EVENTO)
        # =============================
        if timestamp is None:
            now = time.time()
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + f".{int((now % 1) * 1000):03d}"

        for plc in self.plcs:
            if plc.name != plc_name:
                continue

            stations_by_name = {station.name: station for station in plc.stations}
            for station in plc.stations:
                if station.name not in updated_stations:
                    continue
                ctx = self.entity_context.get((plc_name, station.name))
                if not ctx:
                    continue

                ctx = ctx.copy()
                if station.zone:
                    zone = stations_by_name.get(station.zone)
                    for field_name in ("AutoOn", "AutoRun", "ZoneOK"):
                        field = zone.fields.get(field_name) if zone else None
                        ctx[field_name] = values.get(field.tag) if field else None

                key_field = station.key_field
                key_value = ctx.get(key_field)

                save_event = should_log_event(

                    self.event_cache,
                    plc_name,
                    station.name,
                    ctx,
                    use_last_value=self.use_last_value_filter,  # ✅ TU CHECKBOX
                    ignore_fields=[
                        "Tim0", "Tim1", "Tim2", "Tim3", "Tim4"
                     ]
                )
                sequence = station.fields.get("Sequence1")
                heatmap_rule = plc.map_stations.get(station.name)
                heatmap_sample = (
                    heatmap_rule is not None
                    and sequence is not None
                    and sequence.tag in values
                )
                if not save_event and not heatmap_sample:
                    continue
                
                record = {
                    # ==================================
                    # Identificación común del evento
                    # ==================================
                    "timestamp": timestamp,
                    "plc": plc_name,
                    "station": station.name,
                    "entity": station.entity,
                    "_save_event": save_event,
                    "_heatmap_sample": heatmap_sample,
                    "_heatmap_rule": heatmap_rule,
                    "_max_gap_ms": int(3 * (plc.refresh_ms + max(latency or 0, 0))),

                    # ==================================
                    # PALLET (solo se rellena si entity == PALLET)
                    # ==================================
                    "pallet_no": key_value if station.entity == "PALLET" else None,
                    "manual_class": ctx.get("ManualClass") if station.entity == "PALLET" else None,
                    "ai_class": ctx.get("AIClass") if station.entity == "PALLET" else None,
                    "type_pallet": ctx.get("TypePallet") if station.entity == "PALLET" else None,

                    # ==================================
                    # STATION (solo se rellena si entity == STATION)
                    # ==================================
                    "sequence1": ctx.get("Sequence1") if station.entity == "STATION" else None,
                    "sequence2": ctx.get("Sequence2") if station.entity == "STATION" else None,

                    "vdf_speed": ctx.get("VDF_Speed") if station.entity == "STATION" else None,
                    "vdf_status": ctx.get("VDF_Status") if station.entity == "STATION" else None,
                    "state": ctx.get("State") if station.entity == "STATION" else None,
                    "auto_on": ctx.get("AutoOn"),
                    "auto_run": ctx.get("AutoRun"),
                    "manual_on": ctx.get("ManualOn"),
                    "zone_ok": ctx.get("ZoneOK"),
                    "fault_active": ctx.get("FaultActive"),

                    
                    # ==================================
                    # NUEVOS DATOS VDF / DRIVE
                    # ==================================
                    "aceltime1": ctx.get("aceltime") if station.entity == "STATION" else None,
                    "deceltime1": ctx.get("deceltime") if station.entity == "STATION" else None,
                    "currentlimit": ctx.get("currentlimit") if station.entity == "STATION" else None,
                    "outputcurrent": ctx.get("outputcurrent") if station.entity == "STATION" else None,
                    "freqcommand": ctx.get("freqcommand") if station.entity == "STATION" else None,

                    # BOOL → SQLite INTEGER (0 / 1)
                    "brake_enabled": (int(ctx.get("brake_enabled"))if station.entity == "STATION" and ctx.get("brake_enabled") is not None else None),


                    # BOOL → SQLite INTEGER (0 / 1)
                    "loading": int(ctx.get("Loading")) if station.entity == "STATION" and ctx.get("Loading") is not None else None,
                    "loaded": int(ctx.get("Loaded")) if station.entity == "STATION" and ctx.get("Loaded") is not None else None,
                    "unloading": int(ctx.get("Unloading")) if station.entity == "STATION" and ctx.get("Unloading") is not None else None,
                    "unloaded": int(ctx.get("Unloaded")) if station.entity == "STATION" and ctx.get("Unloaded") is not None else None,
                    "ready_to_load": int(ctx.get("RedyToLoad")) if station.entity == "STATION" and ctx.get("RedyToLoad") is not None else None,
                    "ready_to_unload": int(ctx.get("ReadyToUnload")) if station.entity == "STATION" and ctx.get("ReadyToUnload") is not None else None,

                    # Timers (NO disparan evento, solo contexto)
                    "tim0": ctx.get("Tim0") if station.entity == "STATION" else None,
                    "tim1": ctx.get("Tim1") if station.entity == "STATION" else None,
                    "tim2": ctx.get("Tim2") if station.entity == "STATION" else None,
                    "tim3": ctx.get("Tim3") if station.entity == "STATION" else None,
                    "tim4": ctx.get("Tim4") if station.entity == "STATION" else None,
                }

                # 🔴 AQUÍ SE ENVÍA AL FIFO
                self.fifo.push(record)

            self._update_transfer_rules(plc, values, latency, timestamp)

        self.flush_fifo()


    def _update_transfer_rules(self, plc, values, latency, timestamp):
        stations = {station.name: station for station in plc.stations}

        def read(station, field):
            return values.get(stations[station].fields[field].tag)

        snapshots = {}
        for tracker in self.trackers.get(plc.name, []):
            # Ciclos sin ninguna señal de la regla (grupo lento) no son muestras
            if not any(stations[s].fields[f].tag in values for s, f in tracker.rule.inputs()):
                continue
            rows, snapshot = tracker.update(
                datetime.fromisoformat(timestamp), read,
                3 * (plc.refresh_ms + max(latency or 0, 0)) / 1000,
            )
            for row in rows:
                record = "_bank" if "bank" in row else "_episode"
                self.fifo.push({record: row, "_save_event": False})
            if snapshot:
                # La retención convive con la regla de color de la misma estación
                key = snapshot["station"]
                if snapshot.get("kind") in ("bloqueo", "banco", "desapilador"):
                    key = (snapshot["kind"], key)
                snapshots[key] = snapshot

        if snapshots:
            received = time.monotonic()
            self.live_snapshots.update(
                {station: (snapshot, received) for station, snapshot in snapshots.items()}
            )
            if self.heatmap_window is not None:
                self.heatmap_window.update_live(self.live_snapshots)


    def flush_fifo(self):
        if self.fifo.size() == 0:
            return

        batch = self.fifo.flush()
        if not self.db_worker.insert_many(batch):
            self.fifo.restore(batch)

        
 



    def closeEvent(self, event):
        if self.heatmap_window is not None:
            self.heatmap_window.close()
        for plc in self.plcs:
            if plc.name in self.plc_workers:
                self.on_disconnect_plc(plc)

        self.db_thread.quit()
        self.db_thread.wait()

        # Flush final
        self.flush_fifo()
        if self.fifo.size() > 0:
            self.log("[ERROR][DB] No se pudieron guardar los registros pendientes.")
            event.ignore()
            return

        # Cerrar DB
        self.db_worker.close()

        event.accept()


    def plc_bytes_rockwell_string(self, value):
        if not isinstance(value, (bytes, bytearray)):
            return str(value)

        if len(value) < 2:
            return ""

        # ✅ Layout confirmado en tu PLC
        length = int.from_bytes(
            value[0:2],   # o implícito si el PLC no manda LEN explícito
            byteorder="little",
            signed=False
        )

        if length <= 0:
            return ""

        data = value[2:2 + length]

        return data.decode("ascii", errors="ignore").strip("\x00").strip()



    def on_plc_error(self, plc_name, message):
        self.log(f"[ERROR] {plc_name}: {message}")

    def on_speed_changed(self, plc, lbl, value):
        plc.refresh_ms = value * 100
        lbl.setText(f"SEQ: {plc.refresh_ms} ms")
        

 
    def open_query_window(self):
        if self.query_window is not None:
            self.query_window.raise_()
            self.query_window.activateWindow()
            return

        self.query_window = QueryWindow(self.db_path)
        self.query_window.destroyed.connect(self._on_query_window_closed)
        self.query_window.show()

    def open_heatmap(self):
        if self.heatmap_window is not None:
            self.heatmap_window.raise_()
            self.heatmap_window.activateWindow()
            return
        try:
            rules = [(plc.name, rule) for plc in self.plcs for rule in plc.transfer_rules]
            self.heatmap_window = HeatmapWindow(
                self.db_path,
                rules=rules,
                pfd_path=next((plc.pfd_path for plc in self.plcs if plc.pfd_path), None),
                base_time_s=self.plcs[0].base_time_s if self.plcs else 5.0,
                maps={plc.name: plc.map_stations for plc in self.plcs},
                block_rules=[(plc.name, rule) for plc in self.plcs for rule in plc.block_rules],
                bank_rules=[(plc.name, rule) for plc in self.plcs for rule in plc.bank_rules],
                destacker_rules=[(plc.name, rule)
                                 for plc in self.plcs for rule in plc.destacker_rules],
            )
            self.heatmap_window.update_live(self.live_snapshots)
        except FileNotFoundError as error:
            self.log(f"[ERROR][MAPA] {error}")
            QMessageBox.critical(self, "Error del mapa", str(error))
            return
        self.heatmap_window.destroyed.connect(self._on_heatmap_window_closed)
        self.heatmap_window.show()

    def _on_heatmap_window_closed(self):
        self.heatmap_window = None


    def _on_query_window_closed(self):
        self.query_window = None

        
    def _on_toggle_last_value_filter(self, checked: bool):
        self.use_last_value_filter = checked
        state = "ON" if checked else "OFF"
        self.log(f"[CONFIG] Filtro último valor: {state}")


    def log(self, msg):
        safe_log(self, msg)


def load_test_plcs(config_path, test_config_path):
    plcs = create_plcs_from_config(config_path)
    with open(test_config_path, "r", encoding="utf-8") as file:
        test_config = json.load(file)
    name = test_config["plc_name"]
    ip = str(ipaddress.IPv4Address(test_config["ip"]))
    matches = [plc for plc in plcs if plc.name == name]
    if len(matches) != 1:
        raise ValueError(f"Se esperaba un único PLC configurado con nombre {name}")
    if any(plc.ip == ip for plc in plcs):
        raise ValueError("La IP de prueba coincide con una IP de producción configurada")
    matches[0].ip = ip
    return matches


def main():
    parser = argparse.ArgumentParser(description="Lectura de estados PLC")
    parser.add_argument("--planta", type=str, default=None, help="Nombre de carpeta en plantas/<planta>/")
    parser.add_argument("--test", action="store_true", help="Usar PLC y base de datos de pruebas")
    args, qt_args = parser.parse_known_args()
    app = QApplication([sys.argv[0], *qt_args])

    try:
        with open("style.qss", "r", encoding="utf-8") as f:
            app.setStyleSheet(f.read())
    except Exception as e:
        print(f"[WARN] No se pudo cargar style.qss: {e}")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    if args.planta:
        plant_dir = os.path.join(base_dir, "plantas", args.planta)
        config_path = os.path.join(plant_dir, "plc_config.json")
        test_config_path = os.path.join(plant_dir, "plc_test.json")
        data_dir = os.path.join(plant_dir, "data")
    else:
        config_path = os.path.join(base_dir, "config", "plc_config.json")
        test_config_path = os.path.join(base_dir, "config", "plc_test.json")
        data_dir = os.path.join(base_dir, "data")

    os.makedirs(data_dir, exist_ok=True)
    if args.test:
        plcs = load_test_plcs(config_path, test_config_path)
        db_path = os.path.join(data_dir, "scada_test.db")
    else:
        plcs = create_plcs_from_config(config_path)
        db_path = os.path.join(data_dir, "scada.db")

    w = MainWindow(plcs, db_path=db_path, test_mode=args.test)
    w.show()
    sys.exit(app.exec())



if __name__ == "__main__":
    main()