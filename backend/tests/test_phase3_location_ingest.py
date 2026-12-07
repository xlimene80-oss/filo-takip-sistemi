import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

VALID_JWT_SECRET = "prod-jwt-secret-key-0123456789abcdef-strong"
VALID_DEVICE_KEY = "prod-device-api-key-0123456789abcdef-strong"


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _create_migrated_sqlite_session(tmpdir: str):
    db_path = Path(tmpdir) / "ingest_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = str(BACKEND_DIR)
    res = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise AssertionError(f"alembic upgrade failed:\n{res.stderr}")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys=ON")
        finally:
            cur.close()

    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, Session


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=2)
            raise AssertionError(f"Uvicorn exited early ({proc.returncode}).\nOUT:\n{out}\nERR:\n{err}")
        try:
            if requests.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    raise AssertionError("Server did not become healthy in time")


def _stop_server(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    finally:
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
    time.sleep(0.2)


class TestPhase3LocationIngest(unittest.TestCase):
    def setUp(self):
        from services.location_ingest import invalidate_geofence_cache

        invalidate_geofence_cache()
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.engine, self.Session = _create_migrated_sqlite_session(self._tmpdir.name)
        self.db = self.Session()

        from models import Vehicle

        self.vehicle = Vehicle(
            plate="27 ING 100",
            brand="Ford",
            model="Transit",
            year=2025,
            status="offline",
            speed_limit=100.0,
            total_odometer_km=1000.0,
        )
        self.db.add(self.vehicle)
        self.db.commit()
        self.db.refresh(self.vehicle)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self._tmpdir.cleanup()

    def test_stale_packet_writes_history_only_and_never_overwrites_live_or_odometer(self):
        from models import HistoryRoute, LiveLocation, Vehicle
        from services.location_ingest import process_location_batch

        now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        t_latest = now - timedelta(minutes=1)
        t_old = now - timedelta(minutes=10)

        # First ingest the newer packet
        res1, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.0700,
                    "longitude": 37.3800,
                    "speed": 60.0,
                    "heading": 90.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t_latest),
                }
            ],
            server_now=now,
        )
        self.assertEqual(res1["accepted"], 1)

        # Now send an older (stale) packet with different coords, speed=0, ignition=False
        later_server_now = now + timedelta(seconds=10)
        res2, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.0500,
                    "longitude": 37.3600,
                    "speed": 0.0,
                    "heading": 180.0,
                    "ignition": False,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t_old),
                }
            ],
            server_now=later_server_now,
        )
        self.assertEqual(res2["stale"], 1)
        self.assertEqual(res2["accepted"], 0)
        self.assertEqual(res2["results"][0]["status"], "stale")

        self.db.expire_all()
        loc = self.db.query(LiveLocation).filter_by(vehicle_id=self.vehicle.id).one()
        veh = self.db.query(Vehicle).filter_by(id=self.vehicle.id).one()
        hist_count = self.db.query(HistoryRoute).filter_by(vehicle_id=self.vehicle.id).count()

        # History contains both, but live location, status, and odometer remained untouched!
        self.assertEqual(hist_count, 2)
        self.assertAlmostEqual(loc.latitude, 37.0700, places=5)
        self.assertAlmostEqual(loc.longitude, 37.3800, places=5)
        self.assertEqual(loc.speed, 60.0)
        self.assertEqual(loc.device_time, t_latest)
        self.assertEqual(loc.last_seen_at, later_server_now)
        self.assertEqual(veh.status, "active")
        self.assertAlmostEqual(veh.total_odometer_km, 1000.0, places=3)

        # Sending a packet with an earlier server_now never moves last_seen_at backward
        res3, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.0510,
                    "longitude": 37.3610,
                    "speed": 10.0,
                    "heading": 10.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t_old + timedelta(seconds=30)),
                }
            ],
            server_now=now,  # earlier than later_server_now
        )
        self.assertEqual(res3["stale"], 1)
        self.db.expire_all()
        loc = self.db.query(LiveLocation).filter_by(vehicle_id=self.vehicle.id).one()
        self.assertEqual(loc.last_seen_at, later_server_now)

    def test_duplicate_batch_idempotency_and_out_of_order_sorting(self):
        from models import Alert, HistoryRoute, LiveLocation, Vehicle
        from services.location_ingest import process_location_batch

        now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        t1 = now - timedelta(seconds=60)
        t2 = now - timedelta(seconds=40)
        t3 = now - timedelta(seconds=20)

        # Send out of chronological order (t3, t1, t2)
        batch = [
            {
                "vehicle_id": self.vehicle.id,
                "latitude": 37.0720,
                "longitude": 37.3820,
                "speed": 50.0,
                "heading": 45.0,
                "ignition": True,
                "accuracy": 5.0,
                "is_mock": False,
                "timestamp": _iso(t3),
            },
            {
                "vehicle_id": self.vehicle.id,
                "latitude": 37.0700,
                "longitude": 37.3800,
                "speed": 40.0,
                "heading": 45.0,
                "ignition": True,
                "accuracy": 5.0,
                "is_mock": False,
                "timestamp": _iso(t1),
            },
            {
                "vehicle_id": self.vehicle.id,
                "latitude": 37.0710,
                "longitude": 37.3810,
                "speed": 120.0,  # exceeding 100 km/h limit -> 1 alert
                "heading": 45.0,
                "ignition": True,
                "accuracy": 5.0,
                "is_mock": False,
                "timestamp": _iso(t2),
            },
        ]

        res1, _ = process_location_batch(self.db, batch, server_now=now)
        self.assertEqual(res1["received"], 3)
        self.assertEqual(res1["accepted"], 3)
        self.assertEqual(res1["duplicate"], 0)
        self.assertEqual(res1["stale"], 0)
        self.assertEqual(res1["rejected"], 0)

        self.db.expire_all()
        loc = self.db.query(LiveLocation).filter_by(vehicle_id=self.vehicle.id).one()
        veh = self.db.query(Vehicle).filter_by(id=self.vehicle.id).one()
        odo_after_first = veh.total_odometer_km
        alerts_after_first = self.db.query(Alert).count()

        # Live location must end at t3 (latest after sorting), odometer increased
        self.assertEqual(loc.device_time, t3)
        self.assertAlmostEqual(loc.latitude, 37.0720, places=5)
        self.assertGreater(odo_after_first, 1000.0)
        self.assertEqual(alerts_after_first, 1)

        # Replay exact same batch -> all 3 duplicates, zero new rows/alerts, odometer unchanged
        res2, _ = process_location_batch(self.db, batch, server_now=now + timedelta(seconds=5))
        self.assertEqual(res2["received"], 3)
        self.assertEqual(res2["accepted"], 0)
        self.assertEqual(res2["duplicate"], 3)
        self.assertEqual(res2["alerts_created"], 0)

        self.db.expire_all()
        veh = self.db.query(Vehicle).filter_by(id=self.vehicle.id).one()
        self.assertEqual(self.db.query(HistoryRoute).count(), 3)
        self.assertEqual(self.db.query(Alert).count(), alerts_after_first)
        self.assertAlmostEqual(veh.total_odometer_km, odo_after_first, places=3)

    def test_malformed_packets_do_not_drop_valid_packets_in_batch(self):
        from models import LiveLocation
        from services.location_ingest import process_location_batch

        now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        t1 = now - timedelta(seconds=30)
        t2 = now - timedelta(seconds=10)
        future_ts = now + timedelta(minutes=5)

        mixed_batch = [
            # 0: corrupt timestamp
            {"vehicle_id": self.vehicle.id, "latitude": 37.07, "longitude": 37.38, "speed": 40, "heading": 10, "ignition": True, "accuracy": 5, "timestamp": "NOT-A-DATE"},
            # 1: valid packet 1
            {"vehicle_id": self.vehicle.id, "latitude": 37.070, "longitude": 37.380, "speed": 40, "heading": 10, "ignition": True, "accuracy": 5, "timestamp": _iso(t1)},
            # 2: future > 2 min
            {"vehicle_id": self.vehicle.id, "latitude": 37.071, "longitude": 37.381, "speed": 40, "heading": 10, "ignition": True, "accuracy": 5, "timestamp": _iso(future_ts)},
            # 3: Null Island (0, 0)
            {"vehicle_id": self.vehicle.id, "latitude": 0.0, "longitude": 0.0, "speed": 40, "heading": 10, "ignition": True, "accuracy": 5, "timestamp": _iso(t1 + timedelta(seconds=5))},
            # 4: NaN latitude
            {"vehicle_id": self.vehicle.id, "latitude": float("nan"), "longitude": 37.381, "speed": 40, "heading": 10, "ignition": True, "accuracy": 5, "timestamp": _iso(t1 + timedelta(seconds=6))},
            # 5: speed > 300
            {"vehicle_id": self.vehicle.id, "latitude": 37.071, "longitude": 37.381, "speed": 350.0, "heading": 10, "ignition": True, "accuracy": 5, "timestamp": _iso(t1 + timedelta(seconds=7))},
            # 6: heading > 360
            {"vehicle_id": self.vehicle.id, "latitude": 37.071, "longitude": 37.381, "speed": 40.0, "heading": 400.0, "ignition": True, "accuracy": 5, "timestamp": _iso(t1 + timedelta(seconds=8))},
            # 7: accuracy > 1000
            {"vehicle_id": self.vehicle.id, "latitude": 37.071, "longitude": 37.381, "speed": 40.0, "heading": 10.0, "ignition": True, "accuracy": 1500.0, "timestamp": _iso(t1 + timedelta(seconds=9))},
            # 8: low accuracy (45m > 30m) -> rejected but advances last_seen_at
            {"vehicle_id": self.vehicle.id, "latitude": 37.072, "longitude": 37.382, "speed": 40.0, "heading": 10.0, "ignition": True, "accuracy": 45.0, "timestamp": _iso(t2 - timedelta(seconds=5))},
            # 9: teleport (> 250 km/h implied speed: ~11 km in 20s = ~1980 km/h)
            {"vehicle_id": self.vehicle.id, "latitude": 37.170, "longitude": 37.380, "speed": 60.0, "heading": 0.0, "ignition": True, "accuracy": 5.0, "timestamp": _iso(t2)},
            # 10: valid packet 2 (normal movement ~140m in 20s = ~25 km/h)
            {"vehicle_id": self.vehicle.id, "latitude": 37.071, "longitude": 37.381, "speed": 45.0, "heading": 20.0, "ignition": True, "accuracy": 5.0, "timestamp": _iso(t2 + timedelta(seconds=2))},
        ]

        res, _ = process_location_batch(self.db, mixed_batch, server_now=now)
        self.assertEqual(res["received"], 11)
        self.assertEqual(res["accepted"], 2)
        self.assertEqual(res["rejected"], 9)

        reasons = {r["index"]: (r["status"], r["reason"]) for r in res["results"]}
        self.assertEqual(reasons[0], ("rejected", "invalid_timestamp"))
        self.assertEqual(reasons[1], ("accepted", None))
        self.assertEqual(reasons[2], ("rejected", "future_timestamp"))
        self.assertEqual(reasons[3], ("rejected", "null_island_coordinates"))
        self.assertEqual(reasons[4], ("rejected", "invalid_coordinates"))
        self.assertEqual(reasons[5], ("rejected", "invalid_speed"))
        self.assertEqual(reasons[6], ("rejected", "invalid_heading"))
        self.assertEqual(reasons[7], ("rejected", "invalid_accuracy"))
        self.assertEqual(reasons[8], ("rejected", "low_accuracy"))
        self.assertEqual(reasons[9], ("rejected", "teleport"))
        self.assertEqual(reasons[10], ("accepted", None))

        # Verify low_accuracy alone still updates last_seen_at without touching live coords
        later = now + timedelta(seconds=30)
        res_low, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.099,
                    "longitude": 37.399,
                    "speed": 30.0,
                    "heading": 10.0,
                    "ignition": True,
                    "accuracy": 80.0,
                    "timestamp": _iso(later),
                }
            ],
            server_now=later,
        )
        self.assertEqual(res_low["rejected"], 1)
        self.db.expire_all()
        loc = self.db.query(LiveLocation).filter_by(vehicle_id=self.vehicle.id).one()
        self.assertAlmostEqual(loc.latitude, 37.071, places=5)
        self.assertEqual(loc.last_seen_at, later)

    def test_mock_gps_cooldown_and_no_live_history_odometer_writes(self):
        from models import Alert, HistoryRoute, LiveLocation, Vehicle
        from services.location_ingest import (
            build_ingest_context,
            finalize_ingest,
            process_location_batch,
            process_location_update,
            validate_raw_packet,
        )

        now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        t0 = now - timedelta(minutes=10)

        # Baseline valid location
        process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.070,
                    "longitude": 37.380,
                    "speed": 40.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t0),
                }
            ],
            server_now=now,
        )

        # 3 mock packets in batch within 1 minute -> only 1 MOCK_GPS alert
        res_mock, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.090,
                    "longitude": 37.390,
                    "speed": 60.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": True,
                    "timestamp": _iso(t0 + timedelta(seconds=10)),
                },
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.091,
                    "longitude": 37.391,
                    "speed": 60.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": True,
                    "timestamp": _iso(t0 + timedelta(seconds=20)),
                },
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.092,
                    "longitude": 37.392,
                    "speed": 60.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": True,
                    "timestamp": _iso(t0 + timedelta(seconds=30)),
                },
            ],
            server_now=now,
        )
        self.assertEqual(res_mock["rejected"], 3)
        self.assertEqual(res_mock["alerts_created"], 1)

        # Another mock packet via ping path within 5 min -> STILL 1 alert total
        pkt, err = validate_raw_packet(
            {
                "vehicle_id": self.vehicle.id,
                "event_type": "PING",
                "latitude": 37.095,
                "longitude": 37.395,
                "speed": 50.0,
                "heading": 0.0,
                "ignition": True,
                "accuracy": 5.0,
                "is_mock": True,
                "timestamp": _iso(t0 + timedelta(minutes=2)),
            },
            index=0,
            server_now=now,
            is_ping=True,
        )
        self.assertIsNone(err)
        ctx = build_ingest_context(self.db, [pkt], server_now=now)
        ping_res = process_location_update(self.db, pkt, ctx, server_now=now)
        finalize_ingest(self.db, ctx)
        self.assertEqual(ping_res.status, "rejected")
        self.assertEqual(ping_res.reason, "mock_gps")

        self.db.expire_all()
        loc = self.db.query(LiveLocation).filter_by(vehicle_id=self.vehicle.id).one()
        veh = self.db.query(Vehicle).filter_by(id=self.vehicle.id).one()
        self.assertEqual(self.db.query(Alert).filter_by(alert_type="MOCK_GPS").count(), 1)
        self.assertEqual(self.db.query(HistoryRoute).count(), 1)  # mock never written to history
        self.assertAlmostEqual(loc.latitude, 37.070, places=5)    # mock never overwrote live
        self.assertAlmostEqual(veh.total_odometer_km, 1000.0, places=3)  # mock never moved odo
        self.assertEqual(veh.status, "alarm")

        # After 6 minutes (server cooldown expired) -> 2nd MOCK_GPS alert allowed
        later_server = now + timedelta(minutes=6)
        res_mock2, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.096,
                    "longitude": 37.396,
                    "speed": 50.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": True,
                    "timestamp": _iso(later_server - timedelta(seconds=5)),
                }
            ],
            server_now=later_server,
        )
        self.assertEqual(res_mock2["alerts_created"], 1)
        self.assertEqual(self.db.query(Alert).filter_by(alert_type="MOCK_GPS").count(), 2)

    def test_idle_long_emits_once_after_5_minutes_and_resets_on_state_change(self):
        from models import DrivingEvent
        from services.location_ingest import process_location_batch

        now = datetime(2026, 12, 6, 12, 30, 0, tzinfo=timezone.utc)
        t0 = now - timedelta(minutes=20)

        # Continuous idle pings every 60s for 7 minutes (even at identical GPS coords!)
        idle_batch = [
            {
                "vehicle_id": self.vehicle.id,
                "latitude": 37.0700,
                "longitude": 37.3800,
                "speed": 0.5,
                "heading": 0.0,
                "ignition": True,
                "accuracy": 5.0,
                "is_mock": False,
                "timestamp": _iso(t0 + timedelta(minutes=m)),
            }
            for m in range(0, 8)  # 0, 1, 2, 3, 4, 5, 6, 7 minutes
        ]
        res, _ = process_location_batch(self.db, idle_batch, server_now=now)
        self.assertEqual(res["accepted"], 8)

        idle_events = (
            self.db.query(DrivingEvent)
            .filter_by(vehicle_id=self.vehicle.id, event_type="IDLE_LONG")
            .all()
        )
        # Must emit EXACTLY ONE event at minute 5 (not duplicated at minutes 6 and 7)
        self.assertEqual(len(idle_events), 1)
        self.assertEqual(idle_events[0].created_at, t0 + timedelta(minutes=5))

        # Now vehicle drives (speed=25) -> resets idle tracking; then idles again for 5 minutes -> 2nd event
        res2, _ = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.0710,
                    "longitude": 37.3810,
                    "speed": 25.0,
                    "heading": 45.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t0 + timedelta(minutes=8)),
                },
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.0712,
                    "longitude": 37.3812,
                    "speed": 0.0,
                    "heading": 45.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t0 + timedelta(minutes=9)),
                },
                {
                    "vehicle_id": self.vehicle.id,
                    "latitude": 37.0712,
                    "longitude": 37.3812,
                    "speed": 0.0,
                    "heading": 45.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "is_mock": False,
                    "timestamp": _iso(t0 + timedelta(minutes=14)),
                },
            ],
            server_now=now,
        )
        self.assertEqual(res2["accepted"], 3)
        self.assertEqual(
            self.db.query(DrivingEvent).filter_by(vehicle_id=self.vehicle.id, event_type="IDLE_LONG").count(),
            2,
        )

    def test_speeding_5min_cooldown_and_device_time_harsh_events(self):
        from models import Alert, DrivingEvent
        from services.location_ingest import process_location_batch

        now = datetime(2026, 12, 6, 12, 30, 0, tzinfo=timezone.utc)
        t0 = now - timedelta(minutes=15)

        batch = [
            # Speeding #1 at t=0 -> creates 1 SPEEDING + 1 SPEED_VIOLATION
            {"vehicle_id": self.vehicle.id, "latitude": 37.0700, "longitude": 37.3800, "speed": 120.0, "heading": 0.0, "ignition": True, "accuracy": 5.0, "timestamp": _iso(t0)},
            # Speeding #2 at t=60s -> within 5-min cooldown -> NO second SPEEDING event/alert
            {"vehicle_id": self.vehicle.id, "latitude": 37.0720, "longitude": 37.3800, "speed": 125.0, "heading": 0.0, "ignition": True, "accuracy": 5.0, "timestamp": _iso(t0 + timedelta(seconds=60))},
            # Harsh brake: 125 -> 45 in 4 seconds = -20 km/h/s (<= -15)
            {"vehicle_id": self.vehicle.id, "latitude": 37.0725, "longitude": 37.3800, "speed": 45.0, "heading": 0.0, "ignition": True, "accuracy": 5.0, "timestamp": _iso(t0 + timedelta(seconds=64))},
            # Speeding #3 at t=6 min -> cooldown expired -> 2nd SPEEDING event/alert
            {"vehicle_id": self.vehicle.id, "latitude": 37.0750, "longitude": 37.3800, "speed": 130.0, "heading": 0.0, "ignition": True, "accuracy": 5.0, "timestamp": _iso(t0 + timedelta(minutes=6))},
        ]
        res, _ = process_location_batch(self.db, batch, server_now=now)
        self.assertEqual(res["accepted"], 4)

        self.assertEqual(
            self.db.query(DrivingEvent).filter_by(vehicle_id=self.vehicle.id, event_type="SPEEDING").count(),
            2,
        )
        self.assertEqual(
            self.db.query(Alert).filter_by(vehicle_id=self.vehicle.id, alert_type="SPEED_VIOLATION").count(),
            2,
        )
        self.assertEqual(
            self.db.query(DrivingEvent).filter_by(vehicle_id=self.vehicle.id, event_type="HARSH_BRAKE").count(),
            1,
        )

    def test_geofence_boundary_jitter_hysteresis_produces_single_enter_and_exit(self):
        from models import Alert, Geofence, VehicleGeofenceState
        from services.location_ingest import invalidate_geofence_cache, process_location_batch

        gf = Geofence(
            name="Depo Histerezis",
            coordinates=json.dumps([[37.070, 37.380], [37.080, 37.380], [37.080, 37.390], [37.070, 37.390]]),
            is_active=True,
        )
        self.db.add(gf)
        self.db.commit()
        invalidate_geofence_cache()

        OUT = (37.0695, 37.3850)
        IN = (37.0705, 37.3850)
        # Jitter sequence: OUT, IN(flicker), OUT, IN, IN(ENTER!), OUT(flicker), IN, OUT, OUT(EXIT!)
        coords_seq = [OUT, IN, OUT, IN, IN, OUT, IN, OUT, OUT]

        now = datetime(2026, 12, 6, 12, 30, 0, tzinfo=timezone.utc)
        t0 = now - timedelta(minutes=5)
        batch = [
            {
                "vehicle_id": self.vehicle.id,
                "latitude": lat,
                "longitude": lng,
                "speed": 30.0,
                "heading": 0.0,
                "ignition": True,
                "accuracy": 5.0,
                "is_mock": False,
                "timestamp": _iso(t0 + timedelta(seconds=idx * 20)),
            }
            for idx, (lat, lng) in enumerate(coords_seq)
        ]

        res, _ = process_location_batch(self.db, batch, server_now=now)
        self.assertEqual(res["accepted"], len(coords_seq))

        enters = self.db.query(Alert).filter_by(vehicle_id=self.vehicle.id, alert_type="GEOFENCE_ENTER").all()
        exits = self.db.query(Alert).filter_by(vehicle_id=self.vehicle.id, alert_type="GEOFENCE_EXIT").all()
        self.assertEqual(len(enters), 1)
        self.assertEqual(len(exits), 1)
        self.assertEqual(enters[0].geofence_id, gf.id)
        self.assertEqual(exits[0].geofence_id, gf.id)

        state = self.db.query(VehicleGeofenceState).filter_by(vehicle_id=self.vehicle.id, geofence_id=gf.id).one()
        self.assertFalse(state.is_inside)
        self.assertEqual(state.pending_count, 0)

    def test_email_concurrency_limit(self):
        import notifications

        active = 0
        max_seen = 0

        def fake_send(subject, body, recipient_override=None):
            nonlocal active, max_seen
            active += 1
            max_seen = max(max_seen, active)
            time.sleep(0.05)
            active -= 1
            return True

        orig_send = notifications.send_alert_email_sync
        orig_cfg = notifications.is_smtp_configured
        orig_limit = notifications.MAX_CONCURRENT_EMAIL_TASKS
        orig_pending = notifications.MAX_PENDING_EMAIL_TASKS
        try:
            notifications.send_alert_email_sync = fake_send
            notifications.is_smtp_configured = lambda: True
            notifications.MAX_CONCURRENT_EMAIL_TASKS = 2
            notifications.MAX_PENDING_EMAIL_TASKS = 6

            async def run_burst():
                notifications._loop_semaphores.clear()
                notifications._active_email_tasks.clear()
                scheduled = [notifications.schedule_alert_email(f"s{i}", "b") for i in range(10)]
                await asyncio.gather(*list(notifications._active_email_tasks))
                return scheduled

            scheduled = asyncio.run(run_burst())
            self.assertEqual(sum(1 for s in scheduled if s), 6)
            self.assertLessEqual(max_seen, 2)
        finally:
            notifications.send_alert_email_sync = orig_send
            notifications.is_smtp_configured = orig_cfg
            notifications.MAX_CONCURRENT_EMAIL_TASKS = orig_limit
            notifications.MAX_PENDING_EMAIL_TASKS = orig_pending

    def test_http_ping_and_batch_unified_idle_status_and_batch_limit(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            db_path = Path(tmpdir) / "http_phase3.db"
            env = os.environ.copy()
            env.update(
                {
                    "APP_ENV": "production",
                    "JWT_SECRET_KEY": VALID_JWT_SECRET,
                    "DEVICE_API_KEY": VALID_DEVICE_KEY,
                    "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
                    "PYTHONPATH": str(BACKEND_DIR),
                    "PYTHONIOENCODING": "utf-8",
                }
            )
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=tmpdir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                _wait_for_health(base_url, proc)

                subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={**env, "ADMIN_EMAIL": "p3@filotakip.com", "ADMIN_PASSWORD": "Phase3StrongPassword!"},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                login = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "p3@filotakip.com", "password": "Phase3StrongPassword!"},
                    timeout=5,
                )
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

                v1 = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=headers,
                    json={"plate": "27 P3 001", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                ).json()["id"]
                v2 = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=headers,
                    json={"plate": "27 P3 002", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                ).json()["id"]

                k1 = requests.post(f"{base_url}/api/vehicles/{v1}/device-key", headers=headers, timeout=5).json()["api_key"]
                k2 = requests.post(f"{base_url}/api/vehicles/{v2}/device-key", headers=headers, timeout=5).json()["api_key"]
                dev_headers_v1 = {"X-API-Key": k1}
                dev_headers_v2 = {"X-API-Key": k2}

                # Both ping and batch with ignition=True & speed=0 must produce identical 'idle' status
                ping_res = requests.post(
                    f"{base_url}/api/tracking/ping",
                    headers=dev_headers_v1,
                    json={
                        "vehicle_id": v1,
                        "event_type": "PING",
                        "latitude": 37.070,
                        "longitude": 37.380,
                        "speed": 0.0,
                        "heading": 0.0,
                        "ignition": True,
                        "accuracy": 5.0,
                    },
                    timeout=5,
                )
                self.assertEqual(ping_res.status_code, 200, ping_res.text)
                self.assertEqual(ping_res.json()["vehicle_status"], "idle")

                batch_res = requests.post(
                    f"{base_url}/api/locations/batch",
                    headers=dev_headers_v2,
                    json=[
                        {
                            "vehicle_id": v2,
                            "latitude": 37.070,
                            "longitude": 37.380,
                            "speed": 0.0,
                            "heading": 0.0,
                            "ignition": True,
                            "accuracy": 5.0,
                        }
                    ],
                    timeout=5,
                )
                self.assertEqual(batch_res.status_code, 200, batch_res.text)
                self.assertEqual(batch_res.json()["accepted"], 1)
                v2_state = requests.get(f"{base_url}/api/vehicles/{v2}", headers=headers, timeout=5).json()
                self.assertEqual(v2_state["status"], "idle")

                # Batch > 500 packets must be rejected with 422
                too_big = [
                    {
                        "vehicle_id": v1,
                        "latitude": 37.07,
                        "longitude": 37.38,
                        "speed": 10.0,
                        "ignition": True,
                        "accuracy": 5.0,
                    }
                    for _ in range(501)
                ]
                big_res = requests.post(f"{base_url}/api/locations/batch", headers=dev_headers_v1, json=too_big, timeout=10)
                self.assertEqual(big_res.status_code, 422)
            finally:
                _stop_server(proc)


if __name__ == "__main__":
    unittest.main()
