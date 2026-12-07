import asyncio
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
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

VALID_JWT_SECRET = "prod-jwt-secret-key-0123456789abcdef-strong"
VALID_DEVICE_KEY = "prod-device-api-key-0123456789abcdef-strong"


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _run_alembic(args: list[str], db_url: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = str(BACKEND_DIR)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
    )


def _create_migrated_session(tmpdir: str):
    db_path = Path(tmpdir) / "phase5.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    res = _run_alembic(["upgrade", "head"], db_url)
    if res.returncode != 0:
        raise AssertionError(f"alembic upgrade failed:\n{res.stderr}")

    eng = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys=ON")
        finally:
            cur.close()

    return eng, sessionmaker(autocommit=False, autoflush=False, bind=eng), db_url


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = 20.0) -> None:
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
    raise AssertionError("Server did not become healthy")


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


class TestPhase5AlertLogic(unittest.TestCase):
    def setUp(self):
        os.environ["APP_ENV"] = "development"
        from services.location_ingest import invalidate_alert_settings_cache, invalidate_geofence_cache

        invalidate_alert_settings_cache()
        invalidate_geofence_cache()
        self._tmpdir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.engine, self.Session, self.db_url = _create_migrated_session(self._tmpdir.name)
        self.db = self.Session()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self._tmpdir.cleanup()

    def test_heartbeat_stopped_ignition_on_vs_parked_and_thresholds(self):
        import main
        from models import Alert, LiveLocation, Vehicle

        now = datetime(2026, 12, 6, 15, 0, 0, tzinfo=timezone.utc)

        # 1. Stopped with ignition=True, silent 6 min (> 5 min default) -> MUST trigger SIGNAL_LOST
        v_stopped_ign_on = Vehicle(plate="27 STP 001", brand="Ford", model="Transit", year=2025, status="stopped")
        # 2. Parked (stopped + ignition=False), silent 120 min -> EXCLUDED, NO alarm
        v_parked = Vehicle(plate="27 PRK 002", brand="Ford", model="Transit", year=2025, status="stopped")
        # 3. Active, silent 3 min (< 5 min default) -> NO alarm
        v_recent = Vehicle(plate="27 RCT 003", brand="Ford", model="Transit", year=2025, status="active")
        # 4. Active with per-vehicle 15 min threshold, silent 10 min -> NO alarm yet
        v_custom = Vehicle(
            plate="27 CST 004",
            brand="Ford",
            model="Transit",
            year=2025,
            status="active",
            signal_lost_threshold_minutes=15,
        )
        # 5. Idle with ignition=False (not parked), silent 20 min (< 60 min ign-off threshold) -> NO alarm
        v_ign_off_20 = Vehicle(plate="27 IOF 005", brand="Ford", model="Transit", year=2025, status="idle")
        # 6. Idle with ignition=False (not parked), silent 65 min (> 60 min ign-off threshold) -> MUST trigger
        v_ign_off_65 = Vehicle(plate="27 IOF 006", brand="Ford", model="Transit", year=2025, status="idle")

        self.db.add_all([v_stopped_ign_on, v_parked, v_recent, v_custom, v_ign_off_20, v_ign_off_65])
        self.db.commit()

        locs = [
            LiveLocation(vehicle_id=v_stopped_ign_on.id, latitude=37.07, longitude=37.38, speed=0.0, heading=0.0, ignition=True, accuracy=5.0, device_time=now - timedelta(minutes=6), last_seen_at=now - timedelta(minutes=6), last_updated=now),
            LiveLocation(vehicle_id=v_parked.id, latitude=37.07, longitude=37.38, speed=0.0, heading=0.0, ignition=False, accuracy=5.0, device_time=now - timedelta(minutes=120), last_seen_at=now - timedelta(minutes=120), last_updated=now - timedelta(minutes=120)),
            LiveLocation(vehicle_id=v_recent.id, latitude=37.07, longitude=37.38, speed=40.0, heading=0.0, ignition=True, accuracy=5.0, device_time=now - timedelta(minutes=3), last_seen_at=now - timedelta(minutes=3), last_updated=now - timedelta(minutes=3)),
            LiveLocation(vehicle_id=v_custom.id, latitude=37.07, longitude=37.38, speed=40.0, heading=0.0, ignition=True, accuracy=5.0, device_time=now - timedelta(minutes=10), last_seen_at=now - timedelta(minutes=10), last_updated=now - timedelta(minutes=10)),
            LiveLocation(vehicle_id=v_ign_off_20.id, latitude=37.07, longitude=37.38, speed=0.0, heading=0.0, ignition=False, accuracy=5.0, device_time=now - timedelta(minutes=20), last_seen_at=now - timedelta(minutes=20), last_updated=now - timedelta(minutes=20)),
            LiveLocation(vehicle_id=v_ign_off_65.id, latitude=37.07, longitude=37.38, speed=0.0, heading=0.0, ignition=False, accuracy=5.0, device_time=now - timedelta(minutes=65), last_seen_at=now - timedelta(minutes=65), last_updated=now - timedelta(minutes=65)),
        ]
        self.db.add_all(locs)
        self.db.commit()

        broadcasts = main.check_stale_heartbeats_sync(self.db, now_override=now)
        alerted_ids = {b["vehicle_id"] for b in broadcasts}
        self.assertEqual(alerted_ids, {v_stopped_ign_on.id, v_ign_off_65.id})

        # Running heartbeat again 1 min later must produce 0 duplicates (v_recent is 4 min < 5 min)
        broadcasts_repeat = main.check_stale_heartbeats_sync(self.db, now_override=now + timedelta(seconds=60))
        self.assertEqual(broadcasts_repeat, [])
        self.assertEqual(self.db.query(Alert).filter_by(alert_type="SIGNAL_LOST").count(), 2)

        # Advance 10 more minutes -> v_recent (13 min > 5 min) & v_custom (20 min > 15 min) trigger!
        broadcasts_later = main.check_stale_heartbeats_sync(self.db, now_override=now + timedelta(minutes=10))
        self.assertEqual({b["vehicle_id"] for b in broadcasts_later}, {v_recent.id, v_custom.id})

    def test_signal_restored_alert_and_status_recovery_on_valid_packet(self):
        import main
        from models import Alert, LiveLocation, Vehicle
        from services.location_ingest import process_location_batch

        t0 = datetime(2026, 12, 6, 15, 0, 0, tzinfo=timezone.utc)
        v = Vehicle(plate="27 RST 001", brand="Ford", model="Transit", year=2025, status="active")
        self.db.add(v)
        self.db.commit()

        self.db.add(
            LiveLocation(
                vehicle_id=v.id,
                latitude=37.070,
                longitude=37.380,
                speed=40.0,
                heading=0.0,
                ignition=True,
                accuracy=5.0,
                device_time=t0,
                last_seen_at=t0,
                last_updated=t0,
            )
        )
        self.db.commit()

        # Trigger SIGNAL_LOST after 6 minutes
        t_lost = t0 + timedelta(minutes=6)
        b_lost = main.check_stale_heartbeats_sync(self.db, now_override=t_lost)
        self.assertEqual(len(b_lost), 1)
        self.assertEqual(b_lost[0]["alert_type"], "SIGNAL_LOST")

        self.db.expire_all()
        self.assertEqual(self.db.query(Vehicle).filter_by(id=v.id).one().status, "alarm")
        self.assertIsNotNone(self.db.query(LiveLocation).filter_by(vehicle_id=v.id).one().signal_lost_at)

        # Stale older packet must NOT falsely trigger SIGNAL_RESTORED
        res_stale, b_stale = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": v.id,
                    "latitude": 37.069,
                    "longitude": 37.379,
                    "speed": 35.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "timestamp": _iso(t0 - timedelta(seconds=30)),
                }
            ],
            server_now=t_lost + timedelta(seconds=10),
        )
        self.assertEqual(res_stale["stale"], 1)
        self.assertEqual(b_stale, [])
        self.assertEqual(self.db.query(Alert).filter_by(alert_type="SIGNAL_RESTORED").count(), 0)

        # Valid live packet arrives -> emits SIGNAL_RESTORED (INFO) and restores status to 'idle' (ign=True, speed=0)
        t_back = t_lost + timedelta(seconds=30)
        res_back, b_back = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": v.id,
                    "latitude": 37.071,
                    "longitude": 37.381,
                    "speed": 0.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "timestamp": _iso(t_back),
                }
            ],
            server_now=t_back,
        )
        self.assertEqual(res_back["accepted"], 1)
        self.assertEqual(len(b_back), 1)
        self.assertEqual(b_back[0]["alert_type"], "SIGNAL_RESTORED")
        self.assertEqual(b_back[0]["level"], "INFO")

        self.db.expire_all()
        self.assertEqual(self.db.query(Vehicle).filter_by(id=v.id).one().status, "idle")
        self.assertIsNone(self.db.query(LiveLocation).filter_by(vehicle_id=v.id).one().signal_lost_at)

        # Next packet does NOT produce another SIGNAL_RESTORED
        t_next = t_back + timedelta(seconds=15)
        _, b_next = process_location_batch(
            self.db,
            [
                {
                    "vehicle_id": v.id,
                    "latitude": 37.072,
                    "longitude": 37.382,
                    "speed": 45.0,
                    "heading": 0.0,
                    "ignition": True,
                    "accuracy": 5.0,
                    "timestamp": _iso(t_next),
                }
            ],
            server_now=t_next,
        )
        self.assertEqual(b_next, [])
        self.assertEqual(self.db.query(Alert).filter_by(alert_type="SIGNAL_RESTORED").count(), 1)
        self.db.expire_all()
        self.assertEqual(self.db.query(Vehicle).filter_by(id=v.id).one().status, "active")

    def test_generic_alert_dedupe_within_cooldown_window(self):
        from models import Alert, Vehicle
        from services.alerts import create_alert_record

        v = Vehicle(plate="27 DDP 001", brand="Ford", model="Transit", year=2025, status="active")
        self.db.add(v)
        self.db.commit()

        t0 = datetime(2026, 12, 6, 16, 0, 0, tzinfo=timezone.utc)
        a1 = create_alert_record(
            self.db,
            vehicle_id=v.id,
            plate=v.plate,
            alert_type="MOCK_GPS",
            severity="CRITICAL",
            message="Mock 1",
            created_at=t0,
            dedupe_window_seconds=300.0,
        )
        self.assertIsNotNone(a1)

        # Duplicate inside 300s window -> suppressed (returns None)
        a2 = create_alert_record(
            self.db,
            vehicle_id=v.id,
            plate=v.plate,
            alert_type="MOCK_GPS",
            severity="CRITICAL",
            message="Mock 2",
            created_at=t0 + timedelta(seconds=120),
            dedupe_window_seconds=300.0,
        )
        self.assertIsNone(a2)

        # Different alert_type for same vehicle -> allowed
        a3 = create_alert_record(
            self.db,
            vehicle_id=v.id,
            plate=v.plate,
            alert_type="SPEED_VIOLATION",
            severity="CRITICAL",
            message="Speed 1",
            created_at=t0 + timedelta(seconds=120),
            dedupe_window_seconds=300.0,
        )
        self.assertIsNotNone(a3)

        # After 300s window expires -> allowed again
        a4 = create_alert_record(
            self.db,
            vehicle_id=v.id,
            plate=v.plate,
            alert_type="MOCK_GPS",
            severity="CRITICAL",
            message="Mock 3",
            created_at=t0 + timedelta(seconds=301),
            dedupe_window_seconds=300.0,
        )
        self.assertIsNotNone(a4)
        self.db.commit()
        self.assertEqual(self.db.query(Alert).filter_by(alert_type="MOCK_GPS").count(), 2)

    def test_per_user_alert_read_status_and_migration_downgrade(self):
        # Verify 0004 -> 0003 -> 0004 downgrade/re-upgrade works cleanly
        res_down = _run_alembic(["downgrade", "0003_phase3_ingestion_state"], self.db_url)
        self.assertEqual(res_down.returncode, 0, res_down.stderr)
        res_up = _run_alembic(["upgrade", "head"], self.db_url)
        self.assertEqual(res_up.returncode, 0, res_up.stderr)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            db_path = Path(tmpdir) / "user_reads.db"
            db_url = f"sqlite:///{db_path.as_posix()}"
            env = os.environ.copy()
            env.update(
                {
                    "APP_ENV": "production",
                    "JWT_SECRET_KEY": VALID_JWT_SECRET,
                    "DEVICE_API_KEY": VALID_DEVICE_KEY,
                    "DATABASE_URL": db_url,
                    "RUN_BACKGROUND_TASKS": "0",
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

                # Seed 2 users (admin + viewer) + 1 vehicle + 2 alerts
                seed_code = f"""
import sys
sys.path.insert(0, r"{BACKEND_DIR}")
from db import SessionLocal, utcnow
from models import Alert, User, Vehicle
from security import hash_password
db = SessionLocal()
try:
    u1 = User(username="u1@test.com", email="u1@test.com", full_name="Admin One", hashed_password=hash_password("UserOnePassword2026!"), role="admin", is_active=True)
    u2 = User(username="u2@test.com", email="u2@test.com", full_name="Viewer Two", hashed_password=hash_password("UserTwoPassword2026!"), role="viewer", is_active=True)
    v = Vehicle(plate="27 ALRT 01", brand="Ford", model="Transit", year=2025, status="active")
    db.add_all([u1, u2, v])
    db.commit()
    db.add(Alert(vehicle_id=v.id, plate=v.plate, alert_type="SPEED_VIOLATION", severity="CRITICAL", message="Hız 1", is_read=False, created_at=utcnow()))
    db.add(Alert(vehicle_id=v.id, plate=v.plate, alert_type="SIGNAL_LOST", severity="CRITICAL", message="Sinyal 1", is_read=False, created_at=utcnow()))
    db.commit()
finally:
    db.close()
"""
                subprocess.run([sys.executable, "-c", seed_code], cwd=tmpdir, env=env, check=True)

                tok1 = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "u1@test.com", "password": "UserOnePassword2026!"},
                    timeout=5,
                ).json()["access_token"]
                tok2 = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "u2@test.com", "password": "UserTwoPassword2026!"},
                    timeout=5,
                ).json()["access_token"]
                h1 = {"Authorization": f"Bearer {tok1}"}
                h2 = {"Authorization": f"Bearer {tok2}"}

                # Both users initially see 2 unread alerts
                a_u1 = requests.get(f"{base_url}/api/alerts", headers=h1, timeout=5).json()
                a_u2 = requests.get(f"{base_url}/api/alerts", headers=h2, timeout=5).json()
                self.assertEqual(a_u1["unread_count"], 2)
                self.assertEqual(a_u2["unread_count"], 2)
                first_alert_id = a_u1["alerts"][0]["id"]

                # User 1 marks 1 alert read -> User 1 has 1 unread, User 2 STILL has 2 unread
                r1 = requests.patch(f"{base_url}/api/alerts/{first_alert_id}/read", headers=h1, timeout=5).json()
                self.assertEqual(r1["unread_count"], 1)
                self.assertTrue(r1["alert"]["is_read"])

                a_u2_after_single = requests.get(f"{base_url}/api/alerts", headers=h2, timeout=5).json()
                self.assertEqual(a_u2_after_single["unread_count"], 2)
                self.assertTrue(all(not x["is_read"] for x in a_u2_after_single["alerts"]))

                # User 1 marks all read -> affects ONLY User 1
                r_all = requests.patch(f"{base_url}/api/alerts/read-all", headers=h1, timeout=5).json()
                self.assertEqual(r_all["unread_count"], 0)
                self.assertEqual(r_all["updated"], 1)

                u1_unread = requests.get(f"{base_url}/api/alerts", headers=h1, params={"unread_only": "true"}, timeout=5).json()
                self.assertEqual(u1_unread["unread_count"], 0)
                self.assertEqual(u1_unread["alerts"], [])

                u2_unread = requests.get(f"{base_url}/api/alerts", headers=h2, params={"unread_only": "true"}, timeout=5).json()
                self.assertEqual(u2_unread["unread_count"], 2)
                self.assertEqual(len(u2_unread["alerts"]), 2)

                # Reports endpoint also respects per-user is_read
                rep_u1 = requests.get(f"{base_url}/api/reports/alerts", headers=h1, timeout=5).json()
                rep_u2 = requests.get(f"{base_url}/api/reports/alerts", headers=h2, timeout=5).json()
                self.assertTrue(all(row["is_read"] for row in rep_u1["rows"]))
                self.assertTrue(all(not row["is_read"] for row in rep_u2["rows"]))

                # Verify AlertSettings exposes signal_lost thresholds and updates them cleanly
                s_get = requests.get(f"{base_url}/api/settings/alerts", headers=h1, timeout=5).json()
                self.assertEqual(s_get["signal_lost_threshold_minutes"], 5)
                self.assertEqual(s_get["signal_lost_ignition_off_minutes"], 60)

                s_put = requests.put(
                    f"{base_url}/api/settings/alerts",
                    headers=h1,
                    json={"signal_lost_threshold_minutes": 8, "signal_lost_ignition_off_minutes": 90},
                    timeout=5,
                ).json()
                self.assertEqual(s_put["signal_lost_threshold_minutes"], 8)
                self.assertEqual(s_put["signal_lost_ignition_off_minutes"], 90)
            finally:
                _stop_server(proc)

    def test_email_rate_limit_per_vehicle_and_type(self):
        import notifications

        sent_calls = []

        def fake_send(subject, body, recipient_override=None):
            sent_calls.append(subject)
            return True

        orig_send = notifications.send_alert_email_sync
        orig_cfg = notifications.is_smtp_configured
        try:
            notifications.send_alert_email_sync = fake_send
            notifications.is_smtp_configured = lambda: True
            notifications.reset_email_rate_limits()

            # 3 rapid emails for same (vehicle=1, type=SPEEDING) -> only 1 allowed per 60s
            ok1 = notifications.schedule_alert_email("v1-sp-1", "b", vehicle_id=1, alert_type="SPEEDING")
            ok2 = notifications.schedule_alert_email("v1-sp-2", "b", vehicle_id=1, alert_type="SPEEDING")
            ok3 = notifications.schedule_alert_email("v1-sp-3", "b", vehicle_id=1, alert_type="SPEEDING")
            self.assertTrue(ok1)
            self.assertFalse(ok2)
            self.assertFalse(ok3)

            # Different vehicle OR different alert type -> allowed immediately
            ok_diff_v = notifications.schedule_alert_email("v2-sp-1", "b", vehicle_id=2, alert_type="SPEEDING")
            ok_diff_t = notifications.schedule_alert_email("v1-mk-1", "b", vehicle_id=1, alert_type="MOCK_GPS")
            self.assertTrue(ok_diff_v)
            self.assertTrue(ok_diff_t)
            self.assertEqual(len(sent_calls), 3)
        finally:
            notifications.send_alert_email_sync = orig_send
            notifications.is_smtp_configured = orig_cfg
            notifications.reset_email_rate_limits()


if __name__ == "__main__":
    unittest.main()
