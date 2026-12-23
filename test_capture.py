import json
import os
import sqlite3
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QBrush
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QDateTime, Qt

import UI
from db_worker import DBWorker
from herramientas.analizar_planta import Program, apply
from herramientas.generar_simulador import build, check
from herramientas.nueva_planta import crear
from heatmap import Sample, bucket_contributions, load_map_stations
from heatmap_ui import (
    NO_DATA_GREY, HeatmapReader, HeatmapWindow, bank_summary, block_history, block_history_style,
    destacker_summary, dwell_history_style, history_style, live_style, severity_color,
)
from plc_definition import FieldDefinition, PLCDefinition, StationDefinition
from plc_factory import PLCConfigError, create_plcs_from_config
from plc_worker import PLCWorker
from transfer_rules import BlockRule, DestackerRule, DwellRule, RuleTracker, TransferRule


def plc_result(tag, value, error=None):
    return SimpleNamespace(tag=tag, value=value, error=error)


FUENLABRADA = os.path.join("plantas", "fuenlabrada")
STATIONS = load_map_stations(os.path.join(FUENLABRADA, "mapa.json"))


class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_partial_read_clears_failed_values_and_keeps_array_path(self):
        station = StationDefinition(
            "station", "STATION", "TIME",
            {
                "Sequence1": FieldDefinition("Sequence1", "Equipment[0].SEQ1", "DINT"),
                "State": FieldDefinition("State", "Equipment[0].STATE", "DINT"),
            },
        )
        plc = PLCDefinition("test", "127.0.0.1", 0, 1000, 100, [station])
        responses = [
            [
                plc_result("Equipment[0].SEQ1", 500),
                plc_result("Equipment[0].STATE", 1),
            ],
            [
                plc_result("Equipment[0].SEQ1", 800),
                plc_result("Equipment[0].STATE", None, "failed"),
            ],
            [
                plc_result("Equipment[0].SEQ1", None, "failed"),
                plc_result("Equipment[0].STATE", None, "failed"),
            ],
        ]

        class FakePLC:
            def read(self, *tags):
                self.last_tags = list(tags)
                result = responses.pop(0)
                if not responses:
                    worker.stop()
                return result

            def close(self):
                pass

        fake = FakePLC()
        worker = PLCWorker(plc)
        worker._create_plc = lambda: fake
        samples, errors, statuses = [], [], []
        worker.data_read.connect(lambda name, values, latency, timestamp: samples.append(values))
        worker.error.connect(lambda name, message: errors.append(message))
        worker.status_changed.connect(statuses.append)

        worker.run()

        self.assertEqual(fake.last_tags, ["Equipment[0].SEQ1", "Equipment[0].STATE"])
        self.assertEqual(samples[0]["Equipment[0].STATE"], 1)
        self.assertEqual(samples[1], {"Equipment[0].SEQ1": 800, "Equipment[0].STATE": None})
        self.assertEqual(samples[2], {"Equipment[0].SEQ1": None, "Equipment[0].STATE": None})
        self.assertEqual(len(errors), 2)
        self.assertEqual(statuses, [True, False])

    def test_slow_group_has_own_interval_and_reads_never_overlap(self):
        fast = StationDefinition("fast", "STATION", "TIME", {
            "Sequence1": FieldDefinition("Sequence1", "fast.SEQ1", "DINT")
        })
        slow = StationDefinition("slow", "STATION", "TIME", {
            "AutoOn": FieldDefinition("AutoOn", "slow.AUTO_ON", "BOOL")
        }, poll_group="slow")
        plc = PLCDefinition("test", "127.0.0.1", 0, 1000, 30, [fast, slow],
                            slow_refresh_ms=150)
        worker = PLCWorker(plc)
        calls = []

        class FakePLC:
            def read(self, *tags):
                calls.append((time.monotonic(), list(tags)))
                time.sleep(0.02)
                if calls[-1][0] - calls[0][0] >= 0.40:
                    worker.stop()
                results = [plc_result(tag, 1) for tag in tags]
                return results[0] if len(results) == 1 else results

            def close(self):
                pass

        worker._create_plc = FakePLC
        worker.run()
        self.assertEqual(set(calls[0][1]), {"fast.SEQ1", "slow.AUTO_ON"})
        fast_times = [at for at, tags in calls if "fast.SEQ1" in tags]
        slow_times = [at for at, tags in calls if "slow.AUTO_ON" in tags]
        self.assertGreaterEqual(len(fast_times), 5)
        self.assertGreaterEqual(len(slow_times), 2)
        self.assertTrue(all(b - a >= 0.14 for a, b in zip(slow_times, slow_times[1:])))
        self.assertTrue(all(b[0] - a[0] >= 0.019 for a, b in zip(calls, calls[1:])))

    def test_existing_database_is_extended_without_losing_rows(self):
        columns = (
            "timestamp TEXT, plc TEXT, station TEXT, entity TEXT, pallet_no TEXT, "
            "manual_class INTEGER, ai_class INTEGER, type_pallet INTEGER, "
            "sequence1 INTEGER, sequence2 INTEGER, vdf_speed INTEGER, vdf_status INTEGER, "
            "state INTEGER, aceltime1 INTEGER, deceltime1 INTEGER, currentlimit INTEGER, "
            "outputcurrent INTEGER, freqcommand INTEGER, brake_enabled INTEGER, "
            "loading INTEGER, loaded INTEGER, unloading INTEGER, unloaded INTEGER, "
            "ready_to_load INTEGER, ready_to_unload INTEGER, tim0 INTEGER, tim1 INTEGER, "
            "tim2 INTEGER, tim3 INTEGER, tim4 INTEGER"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            conn = sqlite3.connect(path)
            conn.execute(f"CREATE TABLE events ({columns})")
            conn.execute("INSERT INTO events (timestamp, plc, station, entity) VALUES ('old', 'p', 's', 'STATION')")
            conn.commit()
            conn.close()
            worker = DBWorker(path)
            worker.init_db()
            self.assertTrue(worker.insert_many([{
                "timestamp": "new", "plc": "p", "station": "zone", "entity": "STATION",
                "auto_on": True, "auto_run": False, "zone_ok": None,
            }]))
            rows = worker.conn.execute(
                "SELECT timestamp, auto_on, auto_run, zone_ok FROM events ORDER BY rowid"
            ).fetchall()
            self.assertEqual(rows, [("old", None, None, None), ("new", 1, 0, None)])
            worker.close()

    def test_ui_modes_and_unknown_value_are_persisted(self):
        station = StationDefinition(
            "station", "STATION", "TIME",
            {"Sequence1": FieldDefinition("Sequence1", "Equipment[0].SEQ1", "DINT")},
            zone="zone",
        )
        plc = PLCDefinition("test", "127.0.0.1", 0, 1000, 2000, [station], ["RB1"])
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            window = UI.MainWindow([plc], db_path=path, test_mode=True)
            deadline = time.monotonic() + 5
            while not window.db_worker.ready and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            try:
                self.assertTrue(window.db_worker.ready)
                self.assertEqual(window.db_path, path)
                self.assertIn("PRUEBAS", window.windowTitle())
                tag = "Equipment[0].SEQ1"
                window.on_data_read("test", {tag: 500}, 1.0)
                window.on_data_read("test", {tag: 500}, 1.0)
                window.on_data_read("test", {tag: None}, 1.0)
                window.chk_use_last_value.setChecked(False)
                window.on_data_read("test", {tag: None}, 1.0)
                self.assertEqual(
                    window.db_worker.conn.execute("SELECT sequence1 FROM events ORDER BY rowid").fetchall(),
                    [(500,), (None,), (None,)],
                )
                self.assertEqual(window.visual_widgets[("test", tag)]["label"].text(), "Sin dato")
                with patch.object(window.db_worker, "insert_many", return_value=False):
                    window.on_data_read("test", {tag: 800}, 1.0)
                self.assertEqual(window.fifo.size(), 1)
                window.flush_fifo()
                self.assertEqual(window.fifo.size(), 0)
                self.assertEqual(
                    window.db_worker.conn.execute("SELECT sequence1 FROM events ORDER BY rowid DESC LIMIT 1").fetchone(),
                    (800,),
                )
                window.db_path = path
                window.open_query_window()
                window.query_window.run_query()
                self.assertEqual(window.query_window.table.rowCount(), 4)
                self.assertEqual(window.query_window.table.columnCount(), 10)
            finally:
                if window.query_window is not None:
                    window.query_window.close()
                window.close()
                self.app.processEvents()

    def test_default_config_loads_its_read_groups(self):
        plcs = create_plcs_from_config(os.path.join("config", "plc_config.json"))
        self.assertEqual([plc.name for plc in plcs], ["PLC_FUENLABRADA"])
        self.assertEqual(len(plcs[0].unavailable_stations), 6)
        self.assertEqual(plcs[0].refresh_ms, 500)
        self.assertEqual(plcs[0].slow_refresh_ms, 3000)
        self.assertEqual(sum(tag.poll_group == "fast" for tag in plcs[0].tags), 272)
        self.assertEqual(sum(tag.poll_group == "slow" for tag in plcs[0].tags), 55)
        self.assertNotIn("L1_RL0_RB1.SEQ1", [tag.name for tag in plcs[0].tags])
        for station in plcs[0].stations:
            if "Sequence1" in station.fields:
                self.assertIsNotNone(station.zone)
                self.assertEqual(station.poll_group, "fast")
            else:
                self.assertEqual(station.poll_group, "slow")

    def test_test_profile_uses_separate_address_and_preserves_production(self):
        config_path = os.path.join("config", "plc_config.json")
        production = create_plcs_from_config(config_path)
        test = UI.load_test_plcs(config_path, os.path.join("config", "plc_test.json"))
        self.assertEqual(len(test), 1)
        self.assertEqual(test[0].ip, "192.168.1.200")
        self.assertNotEqual(production[0].ip, test[0].ip)
        self.assertEqual([tag.name for tag in production[0].tags],
                         [tag.name for tag in test[0].tags])
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.json")
            with open(path, "w", encoding="utf-8") as file:
                json.dump({"plc_name": production[0].name, "ip": production[0].ip}, file)
            with self.assertRaisesRegex(ValueError, "coincide"):
                UI.load_test_plcs(config_path, path)

    def test_partial_group_only_records_stations_actually_read(self):
        fast = StationDefinition("fast", "STATION", "TIME", {
            "Sequence1": FieldDefinition("Sequence1", "fast.SEQ1", "DINT")
        })
        slow = StationDefinition("slow", "STATION", "TIME", {
            "AutoOn": FieldDefinition("AutoOn", "slow.AUTO_ON", "BOOL")
        }, poll_group="slow")
        plc = PLCDefinition("test", "127.0.0.1", 0, 1000, 300, [fast, slow])
        with tempfile.TemporaryDirectory() as directory:
            window = UI.MainWindow([plc], db_path=os.path.join(directory, "test.db"), test_mode=True)
            deadline = time.monotonic() + 5
            while not window.db_worker.ready and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            try:
                self.assertTrue(window.db_worker.ready)
                window.chk_use_last_value.setChecked(False)
                window.on_data_read("test", {"fast.SEQ1": 500}, 1, "2026-01-01 10:00:00.000")
                window.on_data_read("test", {"slow.AUTO_ON": True}, 1, "2026-01-01 10:00:01.000")
                window.on_data_read("test", {"fast.SEQ1": 700}, 1, "2026-01-01 10:00:02.000")
                rows = window.db_worker.conn.execute(
                    "SELECT station, timestamp, sequence1, auto_on FROM events ORDER BY rowid"
                ).fetchall()
                self.assertEqual(rows, [
                    ("fast", "2026-01-01 10:00:00.000", 500, None),
                    ("slow", "2026-01-01 10:00:01.000", None, 1),
                    ("fast", "2026-01-01 10:00:02.000", 700, None),
                ])
            finally:
                window.close()
                self.app.processEvents()

    def test_zone_auto_is_read_with_each_fast_sequence_cycle(self):
        fast = StationDefinition("fast", "STATION", "TIME", {
            "Sequence1": FieldDefinition("Sequence1", "fast.SEQ1", "DINT")
        }, zone="zone")
        zone = StationDefinition("zone", "STATION", "TIME", {
            "AutoOn": FieldDefinition("AutoOn", "zone.AUTO_ON", "BOOL"),
            "AutoRun": FieldDefinition("AutoRun", "zone.AUTO_RUN", "BOOL"),
            "ZoneOK": FieldDefinition("ZoneOK", "zone.ZONE_OK", "BOOL"),
        }, poll_group="slow")
        plc = PLCDefinition("test", "127.0.0.1", 0, 1000, 1, [fast, zone],
                            slow_refresh_ms=1000)
        worker = PLCWorker(plc)
        calls = []

        class FakePLC:
            def read(self, *tags):
                calls.append(list(tags))
                if len(calls) == 2:
                    worker.stop()
                return [plc_result(tag, 1) for tag in tags]

            def close(self):
                pass

        worker._create_plc = FakePLC
        worker.run()
        self.assertEqual(set(calls[0]), {"fast.SEQ1", "zone.AUTO_ON", "zone.AUTO_RUN", "zone.ZONE_OK"})
        self.assertEqual(set(calls[1]), {"fast.SEQ1", "zone.AUTO_ON", "zone.AUTO_RUN"})
        self.assertEqual(len(calls[0]), len(set(calls[0])))

    def test_required_zone_ok_is_read_with_fast_station(self):
        fast = StationDefinition("L1_KL2_CC1S1", "STATION", "TIME", {
            "Sequence1": FieldDefinition("Sequence1", "stop.SEQ1", "DINT")
        }, zone="zone")
        zone = StationDefinition("zone", "STATION", "TIME", {
            "AutoOn": FieldDefinition("AutoOn", "zone.AUTO_ON", "BOOL"),
            "AutoRun": FieldDefinition("AutoRun", "zone.AUTO_RUN", "BOOL"),
            "ZoneOK": FieldDefinition("ZoneOK", "zone.ZONE_OK", "BOOL"),
        }, poll_group="slow")
        plc = PLCDefinition("PLC_FUENLABRADA", "127.0.0.1", 0, 1000, 300, [fast, zone],
                            map_stations=STATIONS)
        worker = PLCWorker(plc)
        self.assertIn("zone.ZONE_OK", worker._groups["fast"])
        self.assertNotIn("zone.ZONE_OK", worker._groups.get("slow", []))

    def test_station_event_and_summaries_use_same_cycle_auto(self):
        station = StationDefinition("L1_KL2_CC2", "STATION", "TIME", {
            "Sequence1": FieldDefinition("Sequence1", "cc2.SEQ1", "DINT")
        }, zone="zone")
        zone = StationDefinition("zone", "STATION", "TIME", {
            "AutoOn": FieldDefinition("AutoOn", "zone.AUTO_ON", "BOOL"),
            "AutoRun": FieldDefinition("AutoRun", "zone.AUTO_RUN", "BOOL"),
        }, poll_group="slow")
        plc = PLCDefinition("PLC_FUENLABRADA", "127.0.0.1", 0, 1000, 300, [station, zone],
                            map_stations=STATIONS)
        with tempfile.TemporaryDirectory() as directory:
            window = UI.MainWindow([plc], db_path=os.path.join(directory, "test.db"), test_mode=True)
            deadline = time.monotonic() + 5
            while not window.db_worker.ready and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            try:
                self.assertTrue(window.db_worker.ready)
                values = {"cc2.SEQ1": 700, "zone.AUTO_ON": True, "zone.AUTO_RUN": True}
                window.on_data_read(plc.name, values, 10, "2026-01-01 10:00:00.000")
                window.on_data_read(plc.name, values, 10, "2026-01-01 10:00:00.300")
                values["zone.AUTO_RUN"] = None
                window.on_data_read(plc.name, values, 10, "2026-01-01 10:00:00.600")
                events = window.db_worker.conn.execute(
                    "SELECT sequence1, auto_on, auto_run FROM events "
                    "WHERE station = 'L1_KL2_CC2' ORDER BY rowid"
                ).fetchall()
                buckets = window.db_worker.conn.execute(
                    "SELECT valid_seconds, waiting_seconds FROM heatmap_buckets"
                ).fetchall()
                self.assertEqual(events, [(700, 1, 1), (700, 1, None)])
                self.assertIsNone(window.db_worker.conn.execute(
                    "SELECT name FROM sqlite_master WHERE name = 'heatmap_episodes'"
                ).fetchone())
                self.assertEqual(len(buckets), 1)
                self.assertAlmostEqual(buckets[0][0], 0.3)
                self.assertAlmostEqual(buckets[0][1], 0.3)
            finally:
                window.close()
                self.app.processEvents()

    def test_heatmap_splits_buckets_and_excludes_unknown_modes_and_gaps(self):
        rule = STATIONS["L1_KL2_CC1S1"]
        def sample(timestamp, seq=700, on=1, run=0, ok=1):
            return Sample(datetime.fromisoformat(timestamp), seq, on, run, ok, 2000)

        before = sample("2026-01-01 10:00:09.500")
        after = sample("2026-01-01 10:00:10.500")
        pieces = bucket_contributions(before, after, rule)
        self.assertEqual([(x[0].second, x[1], x[2]) for x in pieces],
                         [(0, 0.5, 0.5), (10, 0.5, 0.5)])
        self.assertEqual(bucket_contributions(after, sample("2026-01-01 10:00:11.500", ok=None), rule), [])
        self.assertEqual(bucket_contributions(after, sample("2026-01-01 10:00:11.500", on=0), rule), [])
        self.assertEqual(bucket_contributions(after, sample("2026-01-01 10:00:13.500"), rule), [])
        self.assertEqual(bucket_contributions(after, sample("2026-01-01 10:00:11.500", seq=None), rule), [])

    def test_wait_is_measured_without_subtracting_transfer_reference(self):
        first = Sample(datetime.fromisoformat("2026-01-01 10:00:00"), 700, 1, 1, 1, 2000)
        second = Sample(datetime.fromisoformat("2026-01-01 10:00:01"), 200, 1, 1, 1, 2000)
        self.assertEqual(bucket_contributions(first, second, STATIONS["L1_KL2_CC2"])[0][1:],
                         (1.0, 1.0))

    def test_clock_reversal_does_not_count_the_same_time_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            db = DBWorker(os.path.join(directory, "test.db"))
            db.init_db()
            try:
                for second in ("01.000", "02.000", "01.500", "01.900", "02.100", "02.400"):
                    self.assertTrue(db.insert_many([{
                        "timestamp": f"2026-01-01 10:00:{second}", "plc": "PLC_FUENLABRADA",
                        "station": "L1_KL2_CC2", "sequence1": 700, "auto_run": 1,
                        "_heatmap_sample": True, "_max_gap_ms": 2000, "_save_event": False,
                        "_heatmap_rule": STATIONS["L1_KL2_CC2"],
                    }]))
                valid, waiting = db.conn.execute(
                    "SELECT valid_seconds, waiting_seconds FROM heatmap_buckets"
                ).fetchone()
                self.assertAlmostEqual(valid, 1.3)
                self.assertAlmostEqual(waiting, 1.3)
            finally:
                db.close()

    def test_failed_bucket_transaction_can_be_retried_without_losing_interval(self):
        with tempfile.TemporaryDirectory() as directory:
            db = DBWorker(os.path.join(directory, "test.db"))
            db.init_db()
            try:
                record = {
                    "timestamp": "2026-01-01 10:00:00.000", "plc": "PLC_FUENLABRADA",
                    "station": "L1_KL2_CC2", "sequence1": 700, "auto_run": 1,
                    "_heatmap_sample": True, "_max_gap_ms": 2000, "_save_event": False,
                    "_heatmap_rule": STATIONS["L1_KL2_CC2"],
                }
                self.assertTrue(db.insert_many([record]))
                record = dict(record, timestamp="2026-01-01 10:00:01.000")
                db.conn.execute("""
                    CREATE TRIGGER fail_bucket BEFORE INSERT ON heatmap_buckets
                    BEGIN SELECT RAISE(FAIL, 'test failure'); END
                """)
                self.assertFalse(db.insert_many([record]))
                db.conn.execute("DROP TRIGGER fail_bucket")
                self.assertTrue(db.insert_many([record]))
                self.assertEqual(db.conn.execute(
                    "SELECT valid_seconds, waiting_seconds FROM heatmap_buckets"
                ).fetchone(), (1.0, 1.0))
            finally:
                db.close()

    def test_many_samples_are_summarized_into_fixed_buckets(self):
        with tempfile.TemporaryDirectory() as directory:
            db = DBWorker(os.path.join(directory, "test.db"))
            db.init_db()
            try:
                from datetime import timedelta
                start = datetime.fromisoformat("2026-01-01 10:00:00")
                records = [{
                    "timestamp": (start + timedelta(milliseconds=300 * i)).isoformat(" "),
                    "plc": "PLC_FUENLABRADA", "station": "L1_KL2_CC2",
                    "sequence1": 700 if i < 50 else 200, "auto_run": 1,
                    "_heatmap_sample": True, "_max_gap_ms": 1000, "_save_event": False,
                    "_heatmap_rule": STATIONS["L1_KL2_CC2"],
                } for i in range(101)]
                self.assertTrue(db.insert_many(records))
                count, valid, waiting = db.conn.execute(
                    "SELECT COUNT(*), SUM(valid_seconds), SUM(waiting_seconds) FROM heatmap_buckets"
                ).fetchone()
                self.assertEqual(count, 3)
                self.assertAlmostEqual(valid, 30)
                self.assertAlmostEqual(waiting, 15)
            finally:
                db.close()

    def test_heatmap_window_uses_full_buckets_without_duplicates_or_legacy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            db = DBWorker(path)
            db.init_db()
            db.conn.executemany(
                "INSERT INTO heatmap_samples VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(f"2026-01-01 10:00:{second:02d}.000", "PLC_FUENLABRADA",
                  "L1_KL2_CC2", 700, 1, 1, 2000)
                 for second in (0, 1, 2, 10, 11)],
            )
            db.conn.executemany(
                "INSERT INTO heatmap_buckets VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("older", "2026-01-01 09:00:00", "PLC_FUENLABRADA", "L1_KL2_CC2",
                     "2026-01-01 10:00:10.000", 10, 9),
                    ("newer", "2026-01-01 09:01:00", "PLC_FUENLABRADA", "L1_KL2_CC2",
                     "2026-01-01 10:00:10.000", 10, 4),
                    ("newer", "2026-01-01 09:01:00", "PLC_FUENLABRADA", "L1_SI_SC1",
                     "2026-01-01 10:00:20.000", 10, 1),
                    ("newer", "2026-01-01 09:01:00", "PLC_FUENLABRADA", "L1_KL2_CC3",
                     "2026-01-01 10:00:50.000", 10, 10),
                ],
            )
            db.conn.commit()
            window = HeatmapWindow(
                path, maps={"PLC_FUENLABRADA": STATIONS},
                pfd_path=os.path.join(FUENLABRADA, "FUENLABRADA (ES) - PFD 20260114.xlsx"),
            )
            try:
                window.start.setDateTime(QDateTime.fromString("2026-01-01 10:00:00", "yyyy-MM-dd HH:mm:ss"))
                window.end.setDateTime(QDateTime.fromString("2026-01-01 10:00:55", "yyyy-MM-dd HH:mm:ss"))
                window.refresh()
                deadline = time.monotonic() + 5
                while window.thread is not None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertIsNone(window.thread)
                self.assertIn("2 de 139", window.status.text())
                self.assertIn("40.0% (4.0s / 10.0s)", window.markers["L1_KL2_CC2"].toolTip())
                self.assertEqual(window.markers["L1_KL2_CC2"].brush().color().name(),
                                 severity_color(0.4).name())
                self.assertEqual(window.markers["L1_SI_SC1"].brush().color().name(),
                                 severity_color(0.1).name())
                self.assertEqual(window.markers["L1_KL2_CC3"].brush().color().name(), "#a0a0a0")
                window.layer.setCurrentIndex(window.layer.findData("acumulacion"))
                self.assertTrue(window.markers["L1_SI_SC1"].isVisible())
                self.assertFalse(window.markers["L1_KL2_CC2"].isVisible())
                window.end.setDateTime(QDateTime.fromString("2026-01-01 10:00:56", "yyyy-MM-dd HH:mm:ss"))
                self.assertEqual(window.markers["L1_SI_SC1"].brush().color().name(), "#a0a0a0")
                self.assertIn("Periodo modificado", window.status.text())
            finally:
                window.close()
                db.close()
                self.app.processEvents()

    def test_all_mapped_stations_flow_from_read_to_map_offline(self):
        from datetime import timedelta
        plc = create_plcs_from_config(os.path.join("config", "plc_config.json"))[0]
        tags = PLCWorker(plc)._groups["fast"]
        with tempfile.TemporaryDirectory() as directory:
            window = UI.MainWindow([plc], db_path=os.path.join(directory, "test.db"), test_mode=True)
            deadline = time.monotonic() + 5
            while not window.db_worker.ready and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            try:
                self.assertTrue(window.db_worker.ready)
                start = datetime.fromisoformat("2026-01-01 10:00:00")
                for i in range(51):
                    by_field = {"Sequence1": 700 if i < 17 else 200,
                                "RedyToLoad": i >= 17, "FaultActive": False}
                    values = {tag: by_field.get(plc.entity_by_tag[tag]["field"], 1) for tag in tags}
                    timestamp = (start + timedelta(milliseconds=300 * i)).isoformat(" ", timespec="milliseconds")
                    window.on_data_read(plc.name, values, 1, timestamp)
                window.open_heatmap()
                heatmap = window.heatmap_window
                heatmap.start.setDateTime(QDateTime.fromString("2026-01-01 10:00:00", "yyyy-MM-dd HH:mm:ss"))
                heatmap.end.setDateTime(QDateTime.fromString("2026-01-01 10:00:15", "yyyy-MM-dd HH:mm:ss"))
                heatmap.refresh()
                deadline = time.monotonic() + 5
                while heatmap.thread is not None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertIsNone(heatmap.thread)
                captured = {
                    station.name for station in plc.stations
                    if "Sequence1" in station.fields and station.name in plc.map_stations
                }
                self.assertIn(f"{len(captured)} de {len(plc.map_stations)}", heatmap.status.text())
                for name, marker in heatmap.markers.items():
                    if name in captured:
                        self.assertEqual(marker.brush().color().name(),
                                         severity_color(0.51).name(), name)
                        self.assertIn("51.0% (5.1s / 10.0s)", marker.toolTip())
                    else:
                        self.assertEqual(marker.brush().color().name(), "#a0a0a0", name)
            finally:
                window.close()
                self.app.processEvents()


PLANT_CONFIG = os.path.join("plantas", "fuenlabrada", "plc_config.json")
RULE = TransferRule("r", station="cur", previous="prev", next="next", zone="zone")


def feed(tracker, second, max_gap_s=2.0, **changes):
    values = {
        "prev_state": 2, "state": 2, "seq": 700, "next_state": 0,
        "ready": True, "loaded": False, "auto": True, "ok": True, **changes,
    }
    names = {
        ("prev", "State"): "prev_state", ("cur", "State"): "state",
        ("cur", "Sequence1"): "seq", ("next", "State"): "next_state",
        ("next", "RedyToLoad"): "ready", ("next", "Loaded"): "loaded",
        ("zone", "AutoOn"): "auto", ("zone", "ZoneOK"): "ok",
    }
    timestamp = datetime.fromisoformat("2026-01-01 10:00:00") + timedelta(seconds=second)
    return tracker.update(timestamp, lambda s, f: values[names[(s, f)]], max_gap_s)


def last_rows(results):
    """Estado final de cada episodio, igual que el upsert de SQLite."""
    return {(row["kind"], row["start_ts"]): row for rows, _ in results for row in rows}


def episodes(results, kind):
    return [row for (name, _), row in last_rows(results).items() if name == kind]


class TransferRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_wait_keeps_counting_across_states_1_2_3(self):
        tracker = RuleTracker("p", RULE)
        results = [feed(tracker, 0, prev_state=0)]
        results += [feed(tracker, i, state=state) for i, state in enumerate((1, 2, 3, 3), 1)]
        results.append(feed(tracker, 5, state=0))
        (wait,) = episodes(results, "espera")
        self.assertEqual((wait["duration_s"], wait["status"]), (4.0, "completo"))
        self.assertEqual(json.loads(wait["state_seconds"]), {"1": 1.0, "2": 1.0, "3": 2.0})
        self.assertEqual([x["duration_s"] for x in episodes(results, "discrepancia")], [1.0, 2.0])

    def test_wait_requires_the_three_stations_and_ready_next(self):
        for changes, status in (
            ({"ready": False}, "vacia_no_disponible"),
            ({"prev_state": 0}, "sin_condicion"),
            ({"next_state": 2}, "sin_condicion"),
            ({"ready": None}, "sin_dato"),
            ({"state": 7}, "sin_dato"),
            ({"auto": False}, "fuera_auto"),
        ):
            rows, live = feed(RuleTracker("p", RULE), 0, **changes)
            self.assertEqual((live["status"], live["wait_s"]), (status, None), changes)
            self.assertNotIn("espera", [row["kind"] for row in rows])

    def test_unknown_start_and_interruptions_are_not_extrapolated(self):
        for changes, second, reason in (
            ({"state": None}, 2, "sin_dato"),
            ({"ok": False}, 2, "fuera_auto"),
            ({}, 9, "hueco"),
        ):
            tracker = RuleTracker("p", RULE)
            results = [feed(tracker, 0), feed(tracker, 1), feed(tracker, second, **changes)]
            wait = episodes(results, "espera")[0]
            self.assertEqual(
                (wait["duration_s"], wait["status"], wait["close_reason"], wait["start_known"]),
                (1.0, "interrumpido", reason, 0),
            )

    def test_transfer_survives_retry_and_needs_new_loaded(self):
        tracker = RuleTracker("p", RULE)
        steps = ((700, False), (800, False), (801, False), (800, False), (800, True), (800, True))
        results = [feed(tracker, i, seq=seq, loaded=loaded) for i, (seq, loaded) in enumerate(steps)]
        (transfer,) = episodes(results, "transferencia")
        self.assertEqual((transfer["duration_s"], transfer["status"]), (3.0, "completo"))
        self.assertEqual(results[-1][1]["last_transfer_s"], 3.0)

        tracker = RuleTracker("p", RULE)
        steps = ((700, True), (800, True), (800, True), (900, True))
        results = [feed(tracker, i, seq=seq, loaded=loaded) for i, (seq, loaded) in enumerate(steps)]
        (transfer,) = episodes(results, "transferencia")
        self.assertEqual((transfer["status"], transfer["close_reason"]),
                         ("incompleto", "sin_confirmacion"))

    def test_transfer_without_observed_start_or_with_lost_data_is_incomplete(self):
        tracker = RuleTracker("p", RULE)
        results = [feed(tracker, 0, seq=801), feed(tracker, 1, seq=800, loaded=True)]
        self.assertEqual(episodes(results, "transferencia")[0]["close_reason"], "inicio_no_observado")
        self.assertIsNone(results[-1][1]["last_transfer_s"])
        tracker = RuleTracker("p", RULE)
        results = [feed(tracker, 0), feed(tracker, 1, seq=800), feed(tracker, 2, seq=None)]
        (transfer,) = episodes(results, "transferencia")
        self.assertEqual((transfer["status"], transfer["duration_s"]), ("incompleto", 0.0))

    def test_transfer_completes_by_sequence_when_confirmation_pulse_is_missed(self):
        rule = replace(RULE, complete_on_exit=True)
        for final, expected in (
            ({"seq": 200, "next_state": 2}, ("completo", "por_secuencia")),
            ({"seq": 300}, ("completo", "por_secuencia_sin_apoyo")),
            ({"seq": 200, "loaded": True}, ("completo", None)),
            ({"seq": 0}, ("incompleto", "reinicio")),
            ({"seq": 200, "auto": False}, ("incompleto", "fuera_auto")),
            ({"seq": None}, ("incompleto", "sin_dato")),
        ):
            tracker = RuleTracker("p", rule)
            results = [feed(tracker, 0), feed(tracker, 1, seq=800), feed(tracker, 2, **final)]
            (transfer,) = episodes(results, "transferencia")
            self.assertEqual((transfer["status"], transfer["close_reason"]), expected, final)
            self.assertEqual(results[-1][1]["last_transfer_inferred"],
                             str(expected[1]).startswith("por_secuencia"), final)

        tracker = RuleTracker("p", rule)
        results = [feed(tracker, 0, seq=801), feed(tracker, 1, seq=200)]
        self.assertEqual(episodes(results, "transferencia")[0]["close_reason"],
                         "inicio_no_observado")

        history = [("transferencia", 3.0, "completo", "por_secuencia"),
                   ("transferencia", 5.0, "completo", None)]
        self.assertIn("2 transferencias (1 por secuencia), media 4.0s",
                      history_style(history, True, "transferencia", 5.0, 3.0)[1])

    def test_colors_go_from_base_time_to_triple_and_never_green_without_data(self):
        def color(**changes):
            snapshot = {
                "status": "espera", "wait_s": 3.0, "transfer_status": "sin_transferencia",
                "transfer_s": None, "last_transfer_s": None, "red_factor": 3.0, "state": 2,
                **changes,
            }
            return live_style(snapshot, "ocupacion", 3.0)[0].name()

        self.assertEqual(color(), "#2ecc71")
        self.assertEqual(color(wait_s=6.0), "#f1c40f")
        self.assertEqual(color(wait_s=9.0), "#e74c3c")
        self.assertEqual(color(status="sin_dato", wait_s=None), "#a0a0a0")
        incomplete = [("transferencia", 1.0, "incompleto")]
        self.assertEqual(
            history_style(incomplete, True, "transferencia", 3.0, 3.0)[0].name(), "#a0a0a0")
        self.assertEqual(history_style([], False, "ocupacion", 3.0, 3.0)[0].name(), "#a0a0a0")

    def test_dwell_counts_either_presence_signal_only_in_zone_mode(self):
        rule = DwellRule("perm_cur", station="cur", zone="zone",
                         presence_fields=("PalletPresent", "DataPresent"), zone_fields=("AutoRun",))
        tracker = rule.tracker("p")
        rows, live = {}, []
        for second, (pallet, data, run) in enumerate((
            (False, False, True), (True, False, True), (False, True, True),
            (False, False, True), (True, False, True), (True, False, False), (None, False, True),
        )):
            values = {"PalletPresent": pallet, "DataPresent": data, "AutoRun": run}
            found, snapshot = tracker.update(
                datetime(2026, 1, 1) + timedelta(seconds=second), lambda s, f: values[f], 2.0)
            rows.update({row["start_ts"]: row for row in found if row["kind"] == "permanencia"})
            live.append(snapshot["status"])
        self.assertEqual(
            [(row["duration_s"], row["status"], row["close_reason"]) for row in rows.values()],
            [(2.0, "completo", None), (0.0, "interrumpido", "fuera_auto")])
        self.assertEqual(live[-3:], ["ocupada", "fuera_auto", "sin_dato"])
        self.assertEqual(
            dwell_history_style([("permanencia", 9.0, "completo", None)], True, "conjunto", 3.0, 3.0)
            [0].name(), "#e74c3c")

    def test_state_tables_accept_data_present_as_pallet_data(self):
        program = Program.__new__(Program)
        program.calls, program.stop_aois = {}, set()
        program.instructions = [
            ("MOV", f"{value},CT.STATE", [f"{data}(CT.Data_Present)", f"{cell}(CT.PE01)"])
            for value, data, cell in (("0", "XIO", "XIO"), ("1", "XIO", "XIC"),
                                      ("2", "XIC", "XIC"), ("3", "XIC", "XIO"))
        ]
        self.assertTrue(program.computes_state("CT"))
        program.instructions.pop()
        self.assertFalse(program.computes_state("CT"))

        program.outputs = {"CT.Data_Present": [["XIC(CT.Data_Present)"]],
                           "LP.Data_Present": [["XIC(CT.Data_Present)"]]}
        self.assertIsNone(program.mirror_of("CT"))
        self.assertEqual(program.mirror_of("LP"), "CT")

    def test_block_marks_the_origin_of_a_jam_and_not_the_queue_behind(self):
        # Atranque del stop 6: la paleta deja la fotocélula y no llega a entrar en la noria
        origin = BlockRule("b6", station="st6", next=("noria",), zone="z", without_state=("noria",),
                           zone_fields=("AutoOn",))
        queue = BlockRule("b5", station="st5", next=("st6",), zone="z", zone_fields=("AutoOn",))
        samples = [(0, 0, True)] + [(2, 2, True)] + [(3, 2, False)] * 12 + [(3, 2, False, False)]
        trackers, found = [origin.tracker("p"), queue.tracker("p")], {}
        for second, (six, five, ready, *auto) in enumerate(samples):
            values = {("st6", "State"): six, ("st5", "State"): five,
                      ("noria", "RedyToLoad"): ready, ("st6", "RedyToLoad"): False,
                      ("z", "AutoOn"): auto[0] if auto else True}
            for tracker in trackers:
                rows, snapshot = tracker.update(
                    datetime(2026, 1, 1) + timedelta(seconds=second),
                    lambda s, f: values[(s, f)], 2.0)
                found.update({(row["station"], row["kind"], row["start_ts"]): row for row in rows})

        def durations(station, kind):
            return [r["duration_s"] for (s, k, _), r in found.items() if (s, k) == (station, kind)]

        self.assertEqual(durations("st6", "bloqueo"), [12.0])
        self.assertEqual(durations("st6", "atasco"), [11.0])
        self.assertEqual(durations("st5", "bloqueo"), [])

        # Sin READY2LOAD del destino no hay cobertura (gris), pero el atasco sí se ve
        unreadable = origin.tracker("p")
        seen = set()
        for second in range(13):
            values = {("st6", "State"): 3, ("noria", "RedyToLoad"): None, ("z", "AutoOn"): True}
            rows, _ = unreadable.update(datetime(2026, 1, 1) + timedelta(seconds=second),
                                        lambda s, f: values[(s, f)], 2.0)
            seen |= {row["kind"] for row in rows}
        self.assertEqual(seen, {"atasco"})

        # Sin tránsito (el dato llega antes que la paleta): STATE 3 cuenta como tiempo libre
        early_data = BlockRule("b3", station="cc3", next=("ct",), zone="z", zone_fields=("AutoOn",),
                               occupied_states=(1, 2), transit_states=(), version=2).tracker("p")
        seen = {}
        for second, state in enumerate([3] * 30 + [2, 2, 3]):
            values = {("cc3", "State"): state, ("ct", "State"): 0, ("ct", "RedyToLoad"): True,
                      ("z", "AutoOn"): True}
            rows, _ = early_data.update(datetime(2026, 1, 1) + timedelta(seconds=second),
                                        lambda s, f: values[(s, f)], 2.0)
            seen.update({(row["kind"], row["start_ts"]): row["duration_s"] for row in rows})
        self.assertEqual({kind: duration for (kind, _), duration in seen.items()},
                         {"cobertura_bloqueo": 32.0, "bloqueo": 2.0, "paso": 2.0,
                          "con_paleta": 2.0})

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            worker = DBWorker(path)
            worker.init_db()
            worker.insert_many([{"_episode": row, "_save_event": False} for row in found.values()])
            worker.close()
            totals = []
            # El periodo empieza a mitad del atranque: solo cuenta la parte de dentro
            reader = HeatmapReader(path, "2026-01-01 00:00:05.000", "2026-01-01 00:01:00.000",
                                   dwell_versions={"st6": 2})
            reader.finished.connect(totals.append)
            reader.run()
        data = block_history(totals[0]["st6"]["block"], 3.0)
        self.assertEqual((data["valid"], data["blocked_s"], round(data["pct"])), (8.0, 5.0, 62))
        self.assertEqual(
            block_history_style(totals[0]["st6"]["block"], 3.0, 15.0)[0].name(), "#e74c3c")
        self.assertEqual(
            block_history_style(totals[0]["st5"]["block"], 3.0, 15.0)[0].name(), "#2ecc71")
        self.assertEqual(block_history_style([], 3.0, 15.0)[0].name(), "#a0a0a0")

        # Las retenciones medidas con una versión anterior de la regla no se pintan
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            worker = DBWorker(path)
            worker.init_db()
            worker.insert_many([{"_episode": row, "_save_event": False} for row in found.values()])
            worker.close()
            totals = []
            reader = HeatmapReader(path, "2026-01-01 00:00:00.000", "2026-01-01 00:01:00.000",
                                   block_versions={"st6": 2})
            reader.finished.connect(totals.append)
            reader.run()
        self.assertNotIn("st6", totals[0])
        self.assertIn("block", totals[0]["st5"])


    def test_bank_counts_extractions_and_returns_across_gaps_and_shift_reset(self):
        plc = create_plcs_from_config(PLANT_CONFIG)[0]
        rule = plc.bank_rules[0]
        self.assertTrue({"L1_RL0_RB1.BITS.0", "L1_RL0_RB1_CLASS.palletcounters[0].ACC",
                         "L1_RL0_RB1_CLASS.plccountprevious"} <= set(PLCWorker(plc)._groups["fast"]))
        samples = [
            (0, False, 5, 40),
            (1, True, 5, 40), (2, True, 7, 40),    # dos devueltas mientras espera
            (3, False, 7, 40),                     # extracción tras 2 s de espera
            (4, True, 7, 40), (5, None, None, None),
            (60, False, 9, 40),                    # extracción y 2 devueltas tras un hueco
            (61, False, 1, 12),                    # cambio de turno: 12 - 9 más 1 nueva
        ]
        tracker, events, coverage = rule.tracker("p"), [], {}
        for second, *values in samples:
            read = dict(zip(("BankRequest", "BankReturned", "BankReturnedPrevious"), values))
            rows, snapshot = tracker.update(
                datetime(2026, 1, 1) + timedelta(seconds=second), lambda s, f: read[f], 2.0)
            events += [row for row in rows if "bank" in row]
            coverage.update({row["start_ts"]: row for row in rows if "bank" not in row})
        self.assertEqual([(e["kind"], e["quantity"], e["wait_s"]) for e in events], [
            ("devuelta", 2, None), ("extraida", 1, 2.0), ("extraida", 1, None),
            ("devuelta", 2, None), ("devuelta", 4, None)])
        self.assertEqual((snapshot["extracted"], snapshot["returned"]), (2, 8))

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            worker = DBWorker(path)
            worker.init_db()
            worker.insert_many(
                [{"_bank": event, "_save_event": False} for event in events]
                + [{"_episode": row, "_save_event": False} for row in coverage.values()])
            worker.close()
            totals = []
            reader = HeatmapReader(path, "2026-01-01 00:00:00.000", "2026-01-01 00:02:00.000")
            reader.finished.connect(totals.append)
            reader.run()
        data = bank_summary(totals[0][rule.station])
        self.assertEqual((data["extracted"], data["returned"], data["wait_mean"]), (2, 8, 2.0))
        self.assertEqual(data["extracted_h"], 2 * 3600 / 5)
        self.assertIsNone(bank_summary({}))

    def test_destacker_splits_each_gap_by_the_step_and_flags_a_stuck_delivery(self):
        rule = DestackerRule("d", station="ps", next="cc", zone="z", next_zone="zn",
                             zone_fields=("AutoRun",), next_zone_fields=("AutoOn",),
                             gap_s=3.0, jam_s=5.0)
        # (paso del desapilador, STATE de la siguiente)
        samples = ([(200, 0)] * 6 + [(600, 2), (630, 2)] + [(630, 0), (810, 0)]
                   + [(810, 0)] * 7 + [(600, 2)] + [(700, 2)] * 8)
        tracker, found = rule.tracker("p"), {}
        for second, (step, state) in enumerate(samples):
            values = {("ps", "Sequence1"): step, ("cc", "State"): state,
                      ("z", "AutoRun"): True, ("zn", "AutoOn"): True}
            rows, snapshot = tracker.update(
                datetime(2026, 1, 1) + timedelta(seconds=second), lambda s, f: values[(s, f)], 2.0)
            found.update({(row["kind"], row["start_ts"]): row for row in rows})
        jams = [r["duration_s"] for (kind, _), r in found.items() if kind == "atasco_desapilado"]
        # La cola con la siguiente ocupada (700) no es atasco
        self.assertEqual(jams, [8.0])

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            worker = DBWorker(path)
            worker.init_db()
            worker.insert_many([{"_episode": row, "_save_event": False} for row in found.values()])
            worker.close()
            totals = []
            reader = HeatmapReader(path, "2026-01-01 00:00:00.000", "2026-01-01 00:01:00.000")
            reader.finished.connect(totals.append)
            reader.run()
        data = destacker_summary(totals[0]["ps"], 3.0)
        self.assertEqual((data["gaps"], data["starved_s"]), (2, 15.0))
        self.assertEqual({name: round(share) for name, share in data["shares"].items()},
                         {"sin_pila": 40, "cargando": 0, "desapilando": 7, "entregando": 53})
        self.assertIsNone(destacker_summary({}, 3.0))

    def test_analyzer_detects_banks_and_never_overwrites_existing_rules(self):
        program = Program.__new__(Program)
        program.outputs = {"RB1.BITS.0": [["XIC(RB1.PB01)"],
                                          ["XIC(RB1.BITS.0)", "XIO(LP2.PE01)"]],
                           "OTHER.BITS.0": [["XIC(X.PE01)"]]}
        program.has = lambda tag, path: True
        program.instructions = [("ADD", "a,b,RB1_CLASS.plccountcurrent", [])]
        self.assertEqual(program.banks(), [("RB1", "LP2", "plccountcurrent")])
        program.instructions.append(("CTU", "RB1_CLASS.palletcounters[0],?,?", []))
        self.assertEqual(program.banks(), [("RB1", "LP2", "palletcounters[0].ACC")])

        with tempfile.TemporaryDirectory() as directory:
            path = crear("demo", "10.0.0.1", "192.168.0.1", root=Path(directory)) / "plc_config.json"
            apply(path, {"dwell_rules": [{"zone": "Z", "stations": ["A"]}]}, Path("plano.xlsx"))
            written = path.read_text(encoding="utf-8")
            self.assertEqual(json.loads(written)["general"]["pfd_xlsx"], "plano.xlsx")
            with self.assertRaises(SystemExit):
                apply(path, {"dwell_rules": []}, Path("otro.xlsx"))
            self.assertEqual(path.read_text(encoding="utf-8"), written)

    def test_analyzer_finds_successors_without_state(self):
        program = Program.__new__(Program)
        program.copies = {"ST6": {"NORIA", "AUX"}}
        program.outputs = {"NORIA.READY2LOAD": [["XIC(Z.AUTO_ON)"]]}
        program.computes_photo_state = lambda tag: tag == "ST6"
        program.has = lambda tag, path: tag != "AUX"
        program.stop_zone = lambda tag: None
        program.own_zone = lambda tag: "Z"
        program.zone_mode = lambda tag, zone: ["AutoOn"]
        self.assertEqual(program.block_rule("ST6"), {
            "station": "ST6", "next": ["NORIA"], "zone": "Z", "zone_fields": ["AutoOn"],
            "without_state": ["NORIA"]})

    def test_new_plant_folder_loads_proposed_rules_without_station_lists(self):
        with tempfile.TemporaryDirectory() as directory:
            plant = crear("demo", "10.0.0.1", "192.168.0.1", root=Path(directory))
            path = plant / "plc_config.json"
            config = json.loads(path.read_text(encoding="utf-8"))
            config["plcs"][0].update({
                "dwell_rules": [{"zone": "Z_ZONE", "stations": ["A_ST"]}],
                "block_rules": [{"zone": "Z_ZONE", "stations": {"A_ST": ["NR"]},
                                 "without_state": ["NR"]}],
                "field_templates": {
                    "State": {"tag": "{name}.STATE", "type": "DINT"},
                    "RedyToLoad": {"tag": "{name}.READY2LOAD", "type": "BOOL"},
                    "PalletPresent": {"tag": "{name}.PALLET_DATA.PalletPresent", "type": "BOOL"},
                    "AutoOn": {"tag": "{name}.AUTO_ON", "type": "BOOL"},
                    "ZoneOK": {"tag": "{name}.ZONE_OK", "type": "BOOL"},
                },
            })
            path.write_text(json.dumps(config), encoding="utf-8")
            plc = create_plcs_from_config(str(path))[0]
            self.assertEqual({tag.name for tag in plc.tags},
                             {"A_ST.PALLET_DATA.PalletPresent", "Z_ZONE.AUTO_ON", "Z_ZONE.ZONE_OK",
                              "A_ST.STATE", "NR.READY2LOAD"})
            with self.assertRaises(SystemExit):
                crear("demo", "10.0.0.1", "192.168.0.1", root=Path(directory))

    def test_generated_simulation_drives_the_rules_of_a_new_plant(self):
        rule = {"id": "b", "previous": "A_ST", "station": "B_ST", "next": "C_ST",
                "zone": "Z_ZONE", "complete_on_exit": True}
        templates = {field: {"tag": f"{{name}}.{member}", "type": kind} for field, member, kind in (
            ("Sequence1", "SEQ1", "DINT"), ("State", "STATE", "DINT"),
            ("RedyToLoad", "READY2LOAD", "BOOL"), ("Loaded", "LOADED", "BOOL"),
            ("EntryPresent", "PALLET_DATA[0].PalletPresent", "BOOL"),
            ("AutoOn", "AUTO_ON", "BOOL"), ("ZoneOK", "ZONE_OK", "BOOL"))}
        with tempfile.TemporaryDirectory() as directory:
            path = crear("demo", "10.0.0.1", "192.168.0.1", root=Path(directory)) / "plc_config.json"
            config = json.loads(path.read_text(encoding="utf-8"))
            config["plcs"][0].update({
                "transfer_rules": [rule], "rule_only_stations": ["A_ST", "B_ST", "C_ST", "Z_ZONE"],
                "dwell_rules": [{"zone": "Z_ZONE", "presence_fields": ["EntryPresent"],
                                 "stations": ["NR_ST"]},
                                # Vecina de la regla de transferencia: comparte STATE con ella
                                {"zone": "Z_ZONE", "presence_fields": ["State"],
                                 "presence_values": [1, 2], "stations": ["A_ST"]}],
                "field_templates": templates,
            })
            path.write_text(json.dumps(config), encoding="utf-8")
            plc = create_plcs_from_config(str(path))[0]
        summary = check(build(plc, "demo"), plc)
        self.assertIn("1 reglas de espera y descarga y 2 de permanencia", summary)

    def test_state_presence_separates_back_to_back_pallets_and_old_rules_are_not_mixed(self):
        rule = DwellRule("perm_ct", station="ct", zone="zone", presence_fields=("State",),
                         presence_values=(1, 2), zone_fields=("AutoOn",), version=2)
        tracker = rule.tracker("p")
        episodes = {}
        # STATE 3 es dato sin paleta encima: separa dos paletas aunque el dato no desaparezca
        for second, state in enumerate((3, 2, 2, 3, 1, 3, None)):
            values = {"State": state, "AutoOn": True}
            found, _ = tracker.update(
                datetime(2026, 1, 1) + timedelta(seconds=second), lambda s, f: values[f], 2.0)
            episodes.update({row["start_ts"]: row for row in found if row["kind"] == "permanencia"})
        self.assertEqual([(row["duration_s"], row["status"]) for row in episodes.values()],
                         [(2.0, "completo"), (1.0, "completo")])

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            worker = DBWorker(path)
            worker.init_db()
            old = dict(next(iter(episodes.values())), rule_version=1, start_ts="2026-01-01 00:00:00.500")
            worker.insert_many([{"_episode": row, "_save_event": False}
                                for row in (*episodes.values(), old)])
            worker.close()
            totals = []
            reader = HeatmapReader(path, "2026-01-01 00:00:00.000", "2026-01-01 00:01:00.000",
                                   dwell_versions={"ct": 2})
            reader.finished.connect(totals.append)
            reader.run()
        self.assertEqual(len(totals[0]["ct"]["episodes"]), 2)

    def test_unreadable_presence_signal_is_never_painted_green(self):
        rule = DwellRule("perm_nr", station="nr", zone="zone",
                         presence_fields=("EntryPresent",), zone_fields=("AutoOn",))
        for presence, expected in ((None, "#a0a0a0"), (False, "#2ecc71")):
            tracker = rule.tracker("p")
            episodes_seen = {}
            values = {"EntryPresent": presence, "AutoOn": True}
            for second in range(3):
                found, _ = tracker.update(
                    datetime(2026, 1, 1) + timedelta(seconds=second), lambda s, f: values[f], 2.0)
                episodes_seen.update({(row["kind"], row["start_ts"]): row for row in found})
            read_ok = any(kind == "cobertura" for kind, _ in episodes_seen)
            color, _ = dwell_history_style([], read_ok, "conjunto", 5.0, 3.0)
            self.assertEqual(color.name(), expected, presence)

    def test_invalid_rule_is_rejected(self):
        with open(PLANT_CONFIG, encoding="utf-8") as file:
            config = json.load(file)
        config["plcs"][0]["transfer_rules"][0]["next"] = "L1_NO_EXISTE"
        config["plcs"][0].pop("map_file")
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "plc_config.json")
            with open(path, "w", encoding="utf-8") as file:
                json.dump(config, file)
            with self.assertRaisesRegex(PLCConfigError, "L1_NO_EXISTE"):
                create_plcs_from_config(path)

    def test_rule_only_stations_read_just_what_the_rules_need(self):
        plc = create_plcs_from_config(PLANT_CONFIG)[0]
        stations = {station.name: station for station in plc.stations}
        self.assertEqual(list(stations["L1_AI2_CC2S1"].fields), ["State"])
        self.assertEqual(set(stations["L1_AI0_CC1S1"].fields),
                         {"Sequence1", "State", "RedyToLoad"})
        self.assertEqual(set(stations["L1_AI0_CC1S2"].fields),
                         {"Sequence1", "State", "RedyToLoad", "Loaded"})
        self.assertEqual(stations["L1_CD_ZONE"].fields["AutoOn"].tag, "L1_CD_ZONE.AUTO_ON")
        fast = set(PLCWorker(plc)._groups["fast"])
        for rule in (*plc.transfer_rules, *plc.block_rules):
            for station, field in rule.inputs():
                self.assertIn(stations[station].fields[field].tag, fast, rule.id)

    def test_plant_config_flows_from_read_to_live_and_history_map(self):
        plc = UI.load_test_plcs(PLANT_CONFIG, os.path.join("plantas", "fuenlabrada", "plc_test.json"))[0]
        self.assertTrue(os.path.isfile(plc.pfd_path))
        fast = PLCWorker(plc)._groups["fast"]
        self.assertEqual(len(fast), len(set(fast)))
        self.assertTrue({"L1_KL2_ZONE.AUTO_ON", "L1_KL2_ZONE.ZONE_OK"} <= set(fast))
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            window = UI.MainWindow([plc], db_path=path, test_mode=True)
            deadline = time.monotonic() + 5
            while not window.db_worker.ready and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            try:
                window.open_heatmap()
                heatmap = window.heatmap_window
                marker = heatmap.markers["L1_KL2_CC4S2"]
                self.assertTrue(heatmap.bank_table.isHidden())
                heatmap.bank_button.setChecked(True)
                self.assertFalse(heatmap.bank_table.isHidden())
                heatmap.bank_button.setChecked(False)
                self.assertTrue(heatmap.bank_table.isHidden())
                self.assertEqual(marker.brush().color().name(), "#a0a0a0")

                def read(millisecond, **overrides):
                    values = {tag: True for tag in fast}
                    values.update({tag: 700 for tag in fast if tag.endswith(".SEQ1")})
                    values.update({
                        "L1_KL2_CC4S1.STATE": 2, "L1_KL2_CC4S2.STATE": 3,
                        "L1_KL2_CC4S3.STATE": 0, "L1_KL2_CC4S3.LOADED": False,
                    })
                    values.update(overrides)
                    timestamp = datetime(2026, 1, 1, 10) + timedelta(milliseconds=millisecond)
                    window.on_data_read(plc.name, values, 10, timestamp.isoformat(" ", "milliseconds"))

                for step in range(32):
                    read(step * 500)
                self.assertEqual(marker.brush().color().name(), "#e74c3c")
                self.assertIn("ATASCO", marker.toolTip())
                heatmap.mode_combo.setCurrentIndex(heatmap.mode_combo.findData("conjunto"))
                self.assertIn("en espera 15.5s", marker.toolTip())
                self.assertIn("STATE=3", marker.toolTip())

                read(16000, **{"L1_KL2_CC4S2.STATE": None})
                self.assertEqual(marker.brush().color().name(), "#a0a0a0")
                row = window.db_worker.conn.execute(
                    "SELECT duration_s, status FROM heatmap_episodes WHERE kind = 'espera'"
                ).fetchall()
                self.assertEqual(row, [(15.5, "interrumpido")])

                heatmap.start.setDateTime(QDateTime.fromString("2026-01-01 09:59:00", "yyyy-MM-dd HH:mm:ss"))
                heatmap.end.setDateTime(QDateTime.fromString("2026-01-01 10:01:00", "yyyy-MM-dd HH:mm:ss"))
                heatmap.refresh()
                deadline = time.monotonic() + 5
                while heatmap.thread is not None and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertFalse(heatmap.live_check.isChecked())
                self.assertEqual(marker.brush().color().name(), "#e74c3c")
                self.assertIn("1 esperas, media 15.5s", marker.toolTip())
                heatmap.mode_combo.setCurrentIndex(heatmap.mode_combo.findData("bloqueo"))
                self.assertIn("ATASCO x1", marker.toolTip())
                self.assertIn("L1_KL2_CC4S2 16s", heatmap.status.text())
                heatmap.mode_combo.setCurrentIndex(heatmap.mode_combo.findData("conjunto"))
                repeated = heatmap.markers["L1_KL2_CC3"]
                self.assertGreater(len(repeated.items), 1)

                # Estaciones fusionadas: una sola celda con el peor color
                motor, transfer = heatmap.markers["L1_KL2_CC2"], heatmap.markers["L1_KL2_CT1"]
                (shared,) = set(motor.items) & set(transfer.items)
                motor.setBrush(QBrush(severity_color(0.0)))
                for color in (severity_color(1.0), NO_DATA_GREY):
                    transfer.setBrush(QBrush(color))
                    heatmap.paint_cells()
                    self.assertEqual(shared.brush().color().name(), color.name())
                self.assertIn("L1_KL2_CT1", shared.toolTip())
                self.assertIn("L1_KL2_CC2", shared.toolTip())
                unruled = heatmap.markers["L1_PL2_SC1"]
                self.assertEqual(unruled.brush().style(), Qt.NoBrush)
                self.assertIn("sin regla", unruled.toolTip())

                heatmap.live_check.setChecked(True)
                read(16500)
                snapshot, _ = window.live_snapshots["L1_KL2_CC4S2"]
                heatmap.update_live({"L1_KL2_CC4S2": (snapshot, time.monotonic() - 60)})
                self.assertIn("sin dato", marker.toolTip())
            finally:
                window.close()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
