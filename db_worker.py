import sqlite3
import uuid
from datetime import datetime
from PySide6.QtCore import QObject, Signal, Slot

from heatmap import bucket_contributions, sample_from_record


class DBWorker(QObject):
    error = Signal(str)

    def __init__(self, db_path):
        super().__init__()
        self.db_path = db_path
        self.conn = None
        self.cursor = None
        self.ready = False
        self.capture_id = uuid.uuid4().hex
        self.capture_started = datetime.now().isoformat(" ", timespec="microseconds")
        self._heatmap_previous = {}
        self._heatmap_clock_reversed = set()

    @Slot()
    def init_db(self):
        try:
            self.conn = sqlite3.connect(
                self.db_path,
                timeout=10,
                check_same_thread=False
            )
            self.cursor = self.conn.cursor()

            # Optimizaciones SQLite
            self.cursor.execute("PRAGMA journal_mode=WAL;")
            self.cursor.execute("PRAGMA synchronous=NORMAL;")

            # ✅ TABLA ÚNICA DE EVENTOS (PALLET + STATION)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    timestamp TEXT NOT NULL,
                    plc TEXT NOT NULL,
                    station TEXT NOT NULL,
                    entity TEXT NOT NULL,

                    -- PALLET
                    pallet_no TEXT,
                    manual_class INTEGER,
                    ai_class INTEGER,
                    type_pallet INTEGER,

                    -- STATION
                    sequence1 INTEGER,
                    sequence2 INTEGER,
                    vdf_speed INTEGER,
                    vdf_status INTEGER,
                    state INTEGER,
                                
                    aceltime1 INTEGER,
                    deceltime1 INTEGER,
                    currentlimit INTEGER,
                    outputcurrent INTEGER,
                    freqcommand INTEGER,
                    brake_enabled INTEGER,
  

                    loading INTEGER,
                    loaded INTEGER,
                    unloading INTEGER,
                    unloaded INTEGER,
                    ready_to_load INTEGER,
                    ready_to_unload INTEGER,

                    tim0 INTEGER,
                    tim1 INTEGER,
                    tim2 INTEGER,
                    tim3 INTEGER,
                    tim4 INTEGER
                )
            """)

            existing_columns = {
                row[1] for row in self.cursor.execute("PRAGMA table_info(events)")
            }
            for name in ("auto_on", "auto_run", "manual_on", "zone_ok", "fault_active"):
                if name not in existing_columns:
                    self.cursor.execute(f"ALTER TABLE events ADD COLUMN {name} INTEGER")

            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS heatmap_samples (
                    timestamp TEXT NOT NULL,
                    plc TEXT NOT NULL,
                    station TEXT NOT NULL,
                    sequence1 INTEGER,
                    auto_on INTEGER,
                    auto_run INTEGER,
                    max_gap_ms INTEGER NOT NULL
                )
            """)
            self.cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_heatmap_samples_time
                ON heatmap_samples (plc, station, timestamp)
            """)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS heatmap_buckets (
                    capture_id TEXT NOT NULL,
                    capture_started TEXT NOT NULL,
                    plc TEXT NOT NULL,
                    station TEXT NOT NULL,
                    bucket_start TEXT NOT NULL,
                    valid_seconds REAL NOT NULL,
                    waiting_seconds REAL NOT NULL,
                    PRIMARY KEY (capture_id, plc, station, bucket_start)
                )
            """)
            self.cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_heatmap_buckets_time
                ON heatmap_buckets (plc, bucket_start, station)
            """)

            self.conn.commit()
            self.ready = True
            print("[DB] Tabla 'events' creada/verificada correctamente")

        except Exception as e:
            print("[DB] ERROR init_db:", e)
            self.error.emit(str(e))


    def insert_many(self, records):
        if not records:
            return True

        if not self.ready:
            self.error.emit("La base de datos no está inicializada; registros pendientes.")
            return False

        sql = """
            INSERT INTO events (
                timestamp,
                plc,
                station,
                entity,

                pallet_no,
                manual_class,
                ai_class,
                type_pallet,

                sequence1,
                sequence2,
                vdf_speed,
                vdf_status,
                state,
                auto_on,
                auto_run,
                manual_on,
                zone_ok,
                fault_active,

                aceltime1,
                deceltime1,
                currentlimit,
                outputcurrent,
                freqcommand,
                brake_enabled,

                loading,
                loaded,
                unloading,
                unloaded,
                ready_to_load,
                ready_to_unload,

                tim0,
                tim1,
                tim2,
                tim3,
                tim4
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """

        try:
            previous = self._heatmap_previous.copy()
            clock_reversed = self._heatmap_clock_reversed.copy()
            buckets = []
            for record in records:
                if not record.get("_heatmap_sample", False):
                    continue
                station = record["station"]
                if record["plc"] is None or record.get("_heatmap_rule") is None:
                    raise ValueError(f"Estación de mapa no configurada: {record['plc']}/{station}")
                current = sample_from_record(record)
                key = (record["plc"], station)
                old = previous.get(key)
                if old is not None and current.timestamp < old.timestamp:
                    clock_reversed.add(key)
                    continue
                if old is not None and key in clock_reversed:
                    if current.timestamp > old.timestamp:
                        previous[key] = current
                        clock_reversed.remove(key)
                    continue
                if old is not None:
                    for start, valid, waiting in bucket_contributions(
                            old, current, record["_heatmap_rule"]):
                        buckets.append((
                            self.capture_id, self.capture_started, record["plc"], station,
                            start.strftime("%Y-%m-%d %H:%M:%S.000"), valid, waiting,
                        ))
                previous[key] = current

            values = [
                (
                    r.get("timestamp"),
                    r.get("plc"),
                    r.get("station"),
                    r.get("entity"),

                    r.get("pallet_no"),
                    r.get("manual_class"),
                    r.get("ai_class"),
                    r.get("type_pallet"),

                    r.get("sequence1"),
                    r.get("sequence2"),
                    r.get("vdf_speed"),
                    r.get("vdf_status"),
                    r.get("state"),
                    r.get("auto_on"),
                    r.get("auto_run"),
                    r.get("manual_on"),
                    r.get("zone_ok"),
                    r.get("fault_active"),

                    r.get("aceltime1"),
                    r.get("deceltime1"),
                    r.get("currentlimit"),
                    r.get("outputcurrent"),
                    r.get("freqcommand"),
                    r.get("brake_enabled"),


                    r.get("loading"),
                    r.get("loaded"),
                    r.get("unloading"),
                    r.get("unloaded"),
                    r.get("ready_to_load"),
                    r.get("ready_to_unload"),

                    r.get("tim0"),
                    r.get("tim1"),
                    r.get("tim2"),
                    r.get("tim3"),
                    r.get("tim4")
                )
                for r in records if r.get("_save_event", True)
            ]

            self.cursor.executemany(sql, values)
            self._save_episodes([r["_episode"] for r in records if "_episode" in r])
            self._save_bank_events([r["_bank"] for r in records if "_bank" in r])
            self.cursor.executemany("""
                INSERT INTO heatmap_buckets
                    (capture_id, capture_started, plc, station, bucket_start,
                     valid_seconds, waiting_seconds)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(capture_id, plc, station, bucket_start) DO UPDATE SET
                    valid_seconds = valid_seconds + excluded.valid_seconds,
                    waiting_seconds = waiting_seconds + excluded.waiting_seconds
            """, buckets)
            self.conn.commit()
            self._heatmap_previous = previous
            self._heatmap_clock_reversed = clock_reversed
            return True

        except Exception as e:
            self.conn.rollback()
            self.error.emit(str(e))
            return False

    def _save_episodes(self, episodes):
        # La tabla solo se crea en plantas que tienen reglas de transferencia
        if not episodes:
            return
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS heatmap_episodes (
                capture_id TEXT NOT NULL,
                plc TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                rule_version INTEGER NOT NULL,
                station TEXT NOT NULL,
                kind TEXT NOT NULL,
                start_ts TEXT NOT NULL,
                end_ts TEXT NOT NULL,
                duration_s REAL NOT NULL,
                start_known INTEGER NOT NULL,
                status TEXT NOT NULL,
                close_reason TEXT,
                state_seconds TEXT NOT NULL,
                PRIMARY KEY (capture_id, plc, rule_id, kind, start_ts)
            )
        """)
        self.cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_heatmap_episodes_time
            ON heatmap_episodes (plc, start_ts)
        """)
        self.cursor.executemany("""
            INSERT INTO heatmap_episodes VALUES (
                :capture_id, :plc, :rule_id, :rule_version, :station, :kind, :start_ts,
                :end_ts, :duration_s, :start_known, :status, :close_reason, :state_seconds
            )
            ON CONFLICT(capture_id, plc, rule_id, kind, start_ts) DO UPDATE SET
                end_ts = excluded.end_ts,
                duration_s = excluded.duration_s,
                status = excluded.status,
                close_reason = excluded.close_reason,
                state_seconds = excluded.state_seconds
        """, [dict(episode, capture_id=self.capture_id) for episode in episodes])

    def _save_bank_events(self, events):
        if not events:
            return
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS bank_events (
                capture_id TEXT NOT NULL,
                plc TEXT NOT NULL,
                bank TEXT NOT NULL,
                kind TEXT NOT NULL,
                ts TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                wait_s REAL,
                PRIMARY KEY (capture_id, plc, bank, kind, ts)
            )
        """)
        self.cursor.executemany("""
            INSERT OR REPLACE INTO bank_events VALUES (
                :capture_id, :plc, :bank, :kind, :ts, :quantity, :wait_s
            )
        """, [dict(event, capture_id=self.capture_id) for event in events])

    def close(self):
        self.ready = False
        if self.cursor:
            self.cursor.close()
        if self.conn:
            self.conn.close()
        self.cursor = None
        self.conn = None