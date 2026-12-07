import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import requests
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

VALID_JWT_SECRET = "prod-jwt-secret-key-0123456789abcdef-strong"
VALID_DEVICE_KEY = "prod-device-api-key-0123456789abcdef-strong"


def _alembic_env(db_url: str) -> dict:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = str(BACKEND_DIR)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_alembic(args: list[str], db_url: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=_alembic_env(db_url),
        capture_output=True,
        text=True,
    )


def _sqlite_engine(db_path: Path):
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys=ON")
        finally:
            cur.close()

    return eng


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


class TestPhase2SchemaAndMigrations(unittest.TestCase):
    def test_empty_db_upgrade_downgrade_and_reupgrade(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "empty.db"
            db_url = f"sqlite:///{db_path.as_posix()}"

            res_up = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_up.returncode, 0, res_up.stderr)

            eng = _sqlite_engine(db_path)
            try:
                insp = inspect(eng)
                tables = set(insp.get_table_names())
                self.assertIn("vehicle_geofence_state", tables)
                self.assertIn("alembic_version", tables)

                # Vehicles: deleted_at + index
                v_cols = {c["name"] for c in insp.get_columns("vehicles")}
                self.assertIn("deleted_at", v_cols)
                v_idx = {i["name"] for i in insp.get_indexes("vehicles")}
                self.assertIn("ix_vehicles_deleted_at", v_idx)

                # LiveLocation: new columns + vehicle_id NOT NULL
                ll_cols = {c["name"]: c for c in insp.get_columns("live_locations")}
                for col in ("device_time", "last_seen_at", "ignition_changed_at"):
                    self.assertIn(col, ll_cols)
                self.assertFalse(ll_cols["vehicle_id"]["nullable"])

                # HistoryRoute: new columns + unique (vehicle_id, recorded_at), no vehicle_id single index
                hr_cols = {c["name"]: c for c in insp.get_columns("history_routes")}
                for col in ("received_at", "heading", "accuracy", "ignition", "is_mock"):
                    self.assertIn(col, hr_cols)
                self.assertFalse(hr_cols["vehicle_id"]["nullable"])
                self.assertFalse(hr_cols["recorded_at"]["nullable"])

                hr_idx = {i["name"] for i in insp.get_indexes("history_routes")}
                self.assertNotIn("ix_history_routes_vehicle_id", hr_idx)
                self.assertIn("ix_history_routes_recorded_at", hr_idx)

                hr_uqs = insp.get_unique_constraints("history_routes")
                self.assertTrue(
                    any(set(uq["column_names"]) == {"vehicle_id", "recorded_at"} for uq in hr_uqs),
                    f"Missing unique (vehicle_id, recorded_at) constraint: {hr_uqs}",
                )

                # Alerts: geofence_id + composite index
                a_cols = {c["name"] for c in insp.get_columns("alerts")}
                self.assertIn("geofence_id", a_cols)
                a_idx = {i["name"] for i in insp.get_indexes("alerts")}
                self.assertIn("ix_alerts_vehicle_type_created_at", a_idx)

                # vehicle_geofence_state composite PK
                vgs_pk = insp.get_pk_constraint("vehicle_geofence_state")
                self.assertEqual(set(vgs_pk["constrained_columns"]), {"vehicle_id", "geofence_id"})
            finally:
                eng.dispose()

            # Downgrade Phase 2 -> baseline
            res_down = _run_alembic(["downgrade", "0001_baseline_schema"], db_url)
            self.assertEqual(res_down.returncode, 0, res_down.stderr)

            eng = _sqlite_engine(db_path)
            try:
                insp = inspect(eng)
                self.assertNotIn("vehicle_geofence_state", set(insp.get_table_names()))
                self.assertNotIn("deleted_at", {c["name"] for c in insp.get_columns("vehicles")})
                self.assertNotIn("geofence_id", {c["name"] for c in insp.get_columns("alerts")})
                self.assertNotIn("device_time", {c["name"] for c in insp.get_columns("live_locations")})
                self.assertNotIn("received_at", {c["name"] for c in insp.get_columns("history_routes")})
            finally:
                eng.dispose()

            # Downgrade baseline -> base and re-upgrade to head
            res_base = _run_alembic(["downgrade", "base"], db_url)
            self.assertEqual(res_base.returncode, 0, res_base.stderr)
            res_reup = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_reup.returncode, 0, res_reup.stderr)

    def test_existing_fleet_db_copy_stamp_upgrade_and_downgrade_preserves_all_data(self):
        source_db = BACKEND_DIR / "fleet.db"
        if not source_db.exists():
            self.skipTest("backend/fleet.db not found for copy migration test")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            copy_db = Path(tmpdir) / "fleet_copy.db"
            shutil.copy2(source_db, copy_db)
            db_url = f"sqlite:///{copy_db.as_posix()}"

            def _counts(path: Path) -> dict[str, int]:
                conn = sqlite3.connect(path)
                try:
                    return {
                        tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                        for tbl in ("users", "vehicles", "drivers", "live_locations", "history_routes", "alerts", "geofences")
                    }
                finally:
                    conn.close()

            before_counts = _counts(copy_db)
            self.assertGreater(before_counts["history_routes"], 0)

            # If local fleet.db is already Alembic-managed, simulate pre-Alembic legacy DB on the temp copy
            conn = sqlite3.connect(copy_db)
            try:
                has_alembic = bool(
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
                    ).fetchone()
                )
            finally:
                conn.close()

            if has_alembic:
                res_prep = _run_alembic(["downgrade", "0001_baseline_schema"], db_url)
                self.assertEqual(res_prep.returncode, 0, res_prep.stderr)
                conn = sqlite3.connect(copy_db)
                try:
                    conn.execute("DROP TABLE alembic_version")
                    conn.commit()
                finally:
                    conn.close()

            # Unstamped existing DB must refuse auto-migration with actionable error
            unstamped_check = subprocess.run(
                [sys.executable, "-c", "from db import run_migrations; run_migrations()"],
                cwd=str(BACKEND_DIR),
                env=_alembic_env(db_url),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(unstamped_check.returncode, 0)
            self.assertIn("alembic stamp 0001_baseline_schema", unstamped_check.stderr)

            # Stamp baseline without recreating tables
            res_stamp = _run_alembic(["stamp", "0001_baseline_schema"], db_url)
            self.assertEqual(res_stamp.returncode, 0, res_stamp.stderr)
            self.assertEqual(_counts(copy_db), before_counts)

            # Upgrade to head on real existing copy (255k+ history_routes)
            res_up = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_up.returncode, 0, res_up.stderr)
            self.assertEqual(_counts(copy_db), before_counts)

            # Verify migrated schema & no broken FKs
            conn = sqlite3.connect(copy_db)
            try:
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            finally:
                conn.close()

            # Downgrade back to baseline must preserve 100% of original rows
            res_down = _run_alembic(["downgrade", "0001_baseline_schema"], db_url)
            self.assertEqual(res_down.returncode, 0, res_down.stderr)
            self.assertEqual(_counts(copy_db), before_counts)

            # Re-upgrade back to head
            res_reup = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_reup.returncode, 0, res_reup.stderr)
            self.assertEqual(_counts(copy_db), before_counts)

    def test_duplicate_history_guard_halts_without_deleting_rows(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "dup.db"
            db_url = f"sqlite:///{db_path.as_posix()}"

            res_base = _run_alembic(["upgrade", "0001_baseline_schema"], db_url)
            self.assertEqual(res_base.returncode, 0, res_base.stderr)

            conn = sqlite3.connect(db_path)
            try:
                conn.execute("INSERT INTO vehicles (id, plate, brand, model, year, status) VALUES (1, '27 DUP 001', 'Ford', 'Transit', 2024, 'active')")
                ts = "2026-12-06 10:00:00"
                conn.execute("INSERT INTO history_routes (vehicle_id, latitude, longitude, speed, recorded_at) VALUES (1, 37.06, 37.38, 50.0, ?)", (ts,))
                conn.execute("INSERT INTO history_routes (vehicle_id, latitude, longitude, speed, recorded_at) VALUES (1, 37.06, 37.38, 50.0, ?)", (ts,))
                conn.commit()
            finally:
                conn.close()

            res_up = _run_alembic(["upgrade", "head"], db_url)
            self.assertNotEqual(res_up.returncode, 0)
            self.assertIn("mükerrer", res_up.stderr.lower())

            # Rows must NOT be silently deleted
            conn = sqlite3.connect(db_path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM history_routes").fetchone()[0], 2)
            finally:
                conn.close()

    def test_constraints_and_cascade_behavior(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "constraints.db"
            db_url = f"sqlite:///{db_path.as_posix()}"
            res_up = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_up.returncode, 0, res_up.stderr)

            from models import Geofence, HistoryRoute, LiveLocation, Vehicle, VehicleGeofenceState

            eng = _sqlite_engine(db_path)
            Session = sessionmaker(bind=eng)
            db = Session()
            try:
                v = Vehicle(plate="27 CHK 100", brand="Ford", model="Transit", year=2024, status="active")
                gf = Geofence(name="Test Zone", coordinates="[[37.0,37.3],[37.1,37.3],[37.1,37.4]]", is_active=True)
                db.add_all([v, gf])
                db.commit()

                # 1. LiveLocation vehicle_id NOT NULL
                db.add(LiveLocation(vehicle_id=None, latitude=37.06, longitude=37.38, speed=10.0))
                with self.assertRaises(IntegrityError):
                    db.commit()
                db.rollback()

                # 2. Invalid latitude (> 90)
                db.add(LiveLocation(vehicle_id=v.id, latitude=95.0, longitude=37.38, speed=10.0))
                with self.assertRaises(IntegrityError):
                    db.commit()
                db.rollback()

                # 3. Invalid longitude (< -180)
                db.add(LiveLocation(vehicle_id=v.id, latitude=37.06, longitude=-185.0, speed=10.0))
                with self.assertRaises(IntegrityError):
                    db.commit()
                db.rollback()

                # 4. Negative speed
                db.add(LiveLocation(vehicle_id=v.id, latitude=37.06, longitude=37.38, speed=-5.0))
                with self.assertRaises(IntegrityError):
                    db.commit()
                db.rollback()

                # 5. HistoryRoute duplicate (vehicle_id, recorded_at) rejected
                t0 = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
                db.add(HistoryRoute(vehicle_id=v.id, latitude=37.06, longitude=37.38, speed=40.0, recorded_at=t0))
                db.commit()

                db.add(HistoryRoute(vehicle_id=v.id, latitude=37.07, longitude=37.39, speed=45.0, recorded_at=t0))
                with self.assertRaises(IntegrityError):
                    db.commit()
                db.rollback()

                # 6. VehicleGeofenceState composite PK + ON DELETE CASCADE
                state = VehicleGeofenceState(vehicle_id=v.id, geofence_id=gf.id, is_inside=True, updated_at=t0)
                db.add(state)
                db.commit()

                # Read back UTC-aware datetime from SQLite
                fetched_hr = db.query(HistoryRoute).filter(HistoryRoute.vehicle_id == v.id).first()
                self.assertIsNotNone(fetched_hr.recorded_at.tzinfo)
                self.assertEqual(fetched_hr.recorded_at.tzinfo, timezone.utc)

                # Deleting vehicle cascades history_routes (passive_deletes=True) and vehicle_geofence_state
                db.delete(v)
                db.commit()
                self.assertEqual(db.query(HistoryRoute).count(), 0)
                self.assertEqual(db.query(VehicleGeofenceState).count(), 0)
            finally:
                db.close()
                eng.dispose()

    def test_postgresql_offline_sql_generation(self):
        import importlib.util
        import io
        from alembic.operations import Operations
        from alembic.runtime.migration import MigrationContext

        # Compile 0001 baseline DDL using SQLAlchemy's real PostgreSQL dialect (no psycopg driver needed)
        buf = io.StringIO()
        ctx = MigrationContext.configure(
            dialect_name="postgresql",
            opts={"as_sql": True, "output_buffer": buf},
        )
        spec = importlib.util.spec_from_file_location(
            "m0001",
            BACKEND_DIR / "alembic" / "versions" / "0001_baseline_schema.py",
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with Operations.context(ctx):
            mod.upgrade()
            mod.downgrade()

        pg_sql = buf.getvalue()
        self.assertIn("CREATE TABLE history_routes", pg_sql)
        self.assertIn("DROP TABLE history_routes", pg_sql)

        # Confirm 0002 migration contains all required PostgreSQL DDL statements
        mig_src = (BACKEND_DIR / "alembic" / "versions" / "0002_phase2_schema_hardening.py").read_text(encoding="utf-8")
        for expected in (
            "ALTER SEQUENCE IF EXISTS history_routes_id_seq AS BIGINT",
            "TYPE TIMESTAMPTZ",
            "AT TIME ZONE 'UTC'",
            "UNIQUE USING INDEX uq_history_routes_vehicle_recorded_at",
            "vehicle_geofence_state",
            "ix_alerts_vehicle_type_created_at",
            "ck_history_routes_latitude_range",
            "deleted_at",
        ):
            self.assertIn(expected, mig_src)

    def test_api_returns_utc_z_timestamps_and_populates_new_fields(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            db_path = Path(tmpdir) / "api_utc.db"
            db_url = f"sqlite:///{db_path.as_posix()}"

            env = os.environ.copy()
            env.update(
                {
                    "APP_ENV": "production",
                    "JWT_SECRET_KEY": VALID_JWT_SECRET,
                    "DEVICE_API_KEY": VALID_DEVICE_KEY,
                    "DATABASE_URL": db_url,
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

                # Create admin
                admin_res = subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={**env, "ADMIN_EMAIL": "utc@filotakip.com", "ADMIN_PASSWORD": "UtcStrongPassword2026!"},
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(admin_res.returncode, 0, admin_res.stderr)

                login = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "utc@filotakip.com", "password": "UtcStrongPassword2026!"},
                    timeout=5,
                )
                self.assertEqual(login.status_code, 200, login.text)
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

                # Create vehicle + per-vehicle device key + geofence
                veh = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=headers,
                    json={"plate": "27 UTC 101", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                )
                self.assertEqual(veh.status_code, 201, veh.text)
                vid = veh.json()["id"]

                key_res = requests.post(
                    f"{base_url}/api/vehicles/{vid}/device-key",
                    headers=headers,
                    timeout=5,
                )
                self.assertEqual(key_res.status_code, 201, key_res.text)
                dev_headers = {"X-API-Key": key_res.json()["api_key"]}

                gf = requests.post(
                    f"{base_url}/api/geofences",
                    headers=headers,
                    json={
                        "name": "UTC Depo",
                        "coordinates": [[37.05, 37.35], [37.10, 37.35], [37.10, 37.42], [37.05, 37.42]],
                        "is_active": True,
                    },
                    timeout=5,
                )
                self.assertEqual(gf.status_code, 201, gf.text)
                self.assertTrue(gf.json()["created_at"].endswith("Z"))

                # Send 2 consecutive device telemetry pings entering geofence (Phase 3 hysteresis requires >=2)
                ping_ts_1 = "2026-12-06T18:30:00Z"
                ping_ts_2 = "2026-12-06T18:30:10Z"
                batch = requests.post(
                    f"{base_url}/api/locations/batch",
                    headers=dev_headers,
                    json=[
                        {
                            "vehicle_id": vid,
                            "latitude": 37.07,
                            "longitude": 37.38,
                            "speed": 55.0,
                            "heading": 120.0,
                            "ignition": True,
                            "accuracy": 4.5,
                            "is_mock": False,
                            "timestamp": ping_ts_1,
                        },
                        {
                            "vehicle_id": vid,
                            "latitude": 37.071,
                            "longitude": 37.381,
                            "speed": 55.0,
                            "heading": 120.0,
                            "ignition": True,
                            "accuracy": 4.5,
                            "is_mock": False,
                            "timestamp": ping_ts_2,
                        },
                    ],
                    timeout=5,
                )
                self.assertEqual(batch.status_code, 200, batch.text)

                # Verify API timestamps end with Z and preserve existing field names
                v_get = requests.get(f"{base_url}/api/vehicles/{vid}", headers=headers, timeout=5)
                self.assertEqual(v_get.status_code, 200)
                self.assertTrue(v_get.json()["last_updated"].endswith("Z"))

                hist = requests.get(
                    f"{base_url}/api/vehicles/{vid}/history",
                    headers=headers,
                    params={"start_date": "2026-12-06T18:00:00Z", "end_date": "2026-12-06T19:00:00Z"},
                    timeout=5,
                )
                self.assertEqual(hist.status_code, 200)
                self.assertEqual(len(hist.json()), 2)
                self.assertTrue(hist.json()[0]["recorded_at"].endswith("Z"))

                alerts = requests.get(f"{base_url}/api/alerts", headers=headers, timeout=5)
                self.assertEqual(alerts.status_code, 200)
                self.assertGreaterEqual(len(alerts.json()["alerts"]), 1)
                self.assertTrue(alerts.json()["alerts"][0]["created_at"].endswith("Z"))

                # Verify new DB columns were populated cleanly
                conn = sqlite3.connect(db_path)
                try:
                    ll_row = conn.execute(
                        "SELECT device_time, last_seen_at, ignition_changed_at FROM live_locations WHERE vehicle_id = ?",
                        (vid,),
                    ).fetchone()
                    self.assertIsNotNone(ll_row[0])
                    self.assertIsNotNone(ll_row[1])
                    self.assertIsNotNone(ll_row[2])

                    hr_row = conn.execute(
                        "SELECT received_at, heading, accuracy, ignition, is_mock FROM history_routes WHERE vehicle_id = ?",
                        (vid,),
                    ).fetchone()
                    self.assertIsNotNone(hr_row[0])
                    self.assertEqual(hr_row[1], 120.0)
                    self.assertEqual(hr_row[2], 4.5)
                    self.assertEqual(hr_row[3], 1)
                    self.assertEqual(hr_row[4], 0)

                    alert_gf_id = conn.execute(
                        "SELECT geofence_id FROM alerts WHERE vehicle_id = ? AND alert_type = 'GEOFENCE_ENTER'",
                        (vid,),
                    ).fetchone()[0]
                    self.assertEqual(alert_gf_id, gf.json()["id"])
                finally:
                    conn.close()
            finally:
                _stop_server(proc)


if __name__ == "__main__":
    unittest.main()
