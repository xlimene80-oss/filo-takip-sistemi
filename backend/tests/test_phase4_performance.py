import asyncio
import gzip
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import websockets
from sqlalchemy import event

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

VALID_JWT_SECRET = "prod-jwt-secret-key-0123456789abcdef-strong"
VALID_DEVICE_KEY = "prod-device-api-key-0123456789abcdef-strong"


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


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class TestPhase4Performance(unittest.TestCase):
    def test_db_pool_and_timeout_env_configuration(self):
        code = (
            "import db; "
            "cfg = db.get_db_pool_config(); "
            "assert cfg['pool_size'] == 12; "
            "assert cfg['max_overflow'] == 24; "
            "assert cfg['pool_timeout'] == 45; "
            "assert cfg['pool_recycle'] == 900; "
            "assert cfg['statement_timeout_ms'] == 8000; "
            "print('OK')"
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            env = os.environ.copy()
            env.update(
                {
                    "PYTHONPATH": str(BACKEND_DIR),
                    "DATABASE_URL": f"sqlite:///{(Path(tmpdir) / 'pool.db').as_posix()}",
                    "DB_POOL_SIZE": "12",
                    "DB_MAX_OVERFLOW": "24",
                    "DB_POOL_TIMEOUT": "45",
                    "DB_POOL_RECYCLE": "900",
                    "DB_STATEMENT_TIMEOUT_MS": "8000",
                }
            )
            res = subprocess.run([sys.executable, "-c", code], cwd=tmpdir, env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("OK", res.stdout)

    def test_websocket_20_clients_constant_db_queries_and_token_revalidation(self):
        """
        Verifies:
        1) With 20 concurrent WebSocket clients, snapshot DB query count does NOT scale with client count.
        2) Deactivating a user causes their open WebSocket to be closed (4401) on periodic token revalidation.
        """
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            ws_url = f"ws://127.0.0.1:{port}/ws/tracking"
            db_path = Path(tmpdir) / "ws20.db"
            counter_file = Path(tmpdir) / "query_count.txt"

            env = os.environ.copy()
            env.update(
                {
                    "APP_ENV": "production",
                    "JWT_SECRET_KEY": VALID_JWT_SECRET,
                    "DEVICE_API_KEY": VALID_DEVICE_KEY,
                    "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
                    "WS_SNAPSHOT_INTERVAL_SECONDS": "0.5",
                    "WS_TOKEN_REVALIDATE_SECONDS": "1.0",
                    "WS_SEND_TIMEOUT_SECONDS": "1.5",
                    "PYTHONPATH": str(BACKEND_DIR),
                    "PYTHONIOENCODING": "utf-8",
                }
            )

            # Launch uvicorn with SQLAlchemy query instrumentation on vehicles table
            runner_code = f"""
import sys, uvicorn
from pathlib import Path
from sqlalchemy import event
import db, main

counter_path = Path(r"{counter_file}")
vehicle_queries = 0

@event.listens_for(db.engine, "before_cursor_execute")
def _count_queries(conn, cursor, statement, parameters, context, executemany):
    global vehicle_queries
    if "FROM vehicles" in statement:
        vehicle_queries += 1
        counter_path.write_text(str(vehicle_queries), encoding="utf-8")

uvicorn.run(main.app, host="127.0.0.1", port={port}, log_level="warning")
"""
            proc = subprocess.Popen(
                [sys.executable, "-c", runner_code],
                cwd=tmpdir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                _wait_for_health(base_url, proc)

                # Create admin + 1 vehicle
                subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={**env, "ADMIN_EMAIL": "ws@filotakip.com", "ADMIN_PASSWORD": "WsStrongPassword2026!"},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                login = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "ws@filotakip.com", "password": "WsStrongPassword2026!"},
                    timeout=5,
                )
                self.assertEqual(login.status_code, 200, login.text)
                token = login.json()["access_token"]
                headers = {"Authorization": f"Bearer {token}"}

                requests.post(
                    f"{base_url}/api/vehicles",
                    headers=headers,
                    json={"plate": "27 WS 001", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                ).raise_for_status()

                async def run_20_clients():
                    sockets = []
                    try:
                        # Connect 20 clients concurrently
                        sockets = await asyncio.gather(
                            *(websockets.connect(f"{ws_url}?token={token}") for _ in range(20))
                        )
                        # Each receives initial snapshot
                        initial_msgs = await asyncio.gather(
                            *(asyncio.wait_for(ws.recv(), timeout=5.0) for ws in sockets)
                        )
                        for m in initial_msgs:
                            data = json.loads(m)
                            self.assertEqual(data["type"], "fleet_update")
                            self.assertEqual(len(data["vehicles"]), 1)

                        # Record query count right after connect, then wait for 2 broadcaster ticks (~1.2s)
                        q_before = int(counter_file.read_text(encoding="utf-8")) if counter_file.exists() else 0
                        next_msgs = await asyncio.gather(
                            *(asyncio.wait_for(ws.recv(), timeout=3.0) for ws in sockets)
                        )
                        self.assertEqual(len(next_msgs), 20)
                        next_msgs_2 = await asyncio.gather(
                            *(asyncio.wait_for(ws.recv(), timeout=3.0) for ws in sockets)
                        )
                        self.assertEqual(len(next_msgs_2), 20)
                        q_after = int(counter_file.read_text(encoding="utf-8"))
                        delta_queries = q_after - q_before

                        # For 20 clients over 2 ticks, old code ran 40+ queries; new broadcaster runs ~2 (O(1))!
                        self.assertLessEqual(
                            delta_queries,
                            4,
                            f"Expected O(1) snapshot queries for 20 WS clients over 2 ticks, got {delta_queries}",
                        )

                        # Now deactivate user in DB -> periodic token revalidation must close open sockets with 4401!
                        conn = sqlite3.connect(db_path)
                        try:
                            conn.execute("UPDATE users SET is_active = 0 WHERE email = 'ws@filotakip.com'")
                            conn.commit()
                        finally:
                            conn.close()

                        closed_4401 = False
                        deadline = time.time() + 4.0
                        ws0 = sockets[0]
                        while time.time() < deadline:
                            try:
                                await asyncio.wait_for(ws0.recv(), timeout=1.0)
                            except websockets.exceptions.ConnectionClosed as exc:
                                if exc.code == 4401:
                                    closed_4401 = True
                                    break
                                break
                            except asyncio.TimeoutError:
                                continue
                        self.assertTrue(closed_4401, "Expected WS client to be closed with 4401 after user deactivation")
                    finally:
                        for ws in sockets:
                            try:
                                await ws.close()
                            except Exception:
                                pass

                asyncio.run(run_20_clients())
            finally:
                _stop_server(proc)

    def test_slow_websocket_client_disconnected_without_blocking_fast_client(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            code = """
import asyncio, os, sys
sys.path.insert(0, r"{backend}")
os.environ["APP_ENV"] = "development"
os.environ["WS_SEND_TIMEOUT_SECONDS"] = "0.2"
import main

class FastWS:
    def __init__(self):
        self.received = []
        self.closed = False
    async def accept(self): pass
    async def send_json(self, msg):
        self.received.append(msg)
    async def close(self, code=1000, reason=""):
        self.closed = True

class SlowWS:
    def __init__(self):
        self.closed = False
    async def accept(self): pass
    async def send_json(self, msg):
        await asyncio.sleep(5.0)
    async def close(self, code=1000, reason=""):
        self.closed = True

async def run():
    mgr = main.ConnectionManager()
    fast = FastWS()
    slow = SlowWS()
    await mgr.connect(fast, token="t", user_id=1)
    await mgr.connect(slow, token="t", user_id=2)
    t0 = asyncio.get_running_loop().time()
    await mgr.broadcast({{"type": "fleet_update"}})
    elapsed = asyncio.get_running_loop().time() - t0
    assert len(fast.received) == 1
    assert not fast.closed
    assert slow.closed
    assert slow not in mgr.active_connections
    assert fast in mgr.active_connections
    assert elapsed < 1.0, f"Broadcast took too long: {{elapsed}}s"
    print("OK")

asyncio.run(run())
""".format(backend=BACKEND_DIR)
            res = subprocess.run(
                [sys.executable, "-c", code],
                cwd=tmpdir,
                env={**os.environ, "DATABASE_URL": f"sqlite:///{(Path(tmpdir)/'slow.db').as_posix()}"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("OK", res.stdout)

    def test_reports_downsampling_full_distance_stops_sql_fleet_summary_and_soft_delete(self):
        """
        Verifies:
        - >7 day range rejected with 400
        - 6200 points downsampled evenly to 5000 with sampled=True, truncated=True
        - Distance & stops computed on ALL 6200 raw points BEFORE downsampling (stop at index 5500 still detected!)
        - /api/vehicles/{id}/history stays JSON list + sampling headers
        - /api/reports/fleet-summary uses SQL aggregate accurately
        - DELETE /api/vehicles/{id} soft-deletes (keeps history!), hides from listings, /archived lists it, /purge?confirm=true permanently removes it
        - AlertSettings cache invalidates on PUT
        """
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            db_path = Path(tmpdir) / "reports.db"
            env = os.environ.copy()
            env.update(
                {
                    "APP_ENV": "production",
                    "JWT_SECRET_KEY": VALID_JWT_SECRET,
                    "DEVICE_API_KEY": VALID_DEVICE_KEY,
                    "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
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

                subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={**env, "ADMIN_EMAIL": "rep@filotakip.com", "ADMIN_PASSWORD": "RepStrongPassword2026!"},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                login = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "rep@filotakip.com", "password": "RepStrongPassword2026!"},
                    timeout=5,
                )
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

                v_res = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=headers,
                    json={"plate": "27 REP 6200", "brand": "Ford", "model": "Transit", "year": 2025, "speed_limit": 100.0},
                    timeout=5,
                )
                self.assertEqual(v_res.status_code, 201, v_res.text)
                vid = v_res.json()["id"]

                # Bulk-insert 6200 raw history points directly into SQLite:
                # 0..5499: moving north every 2 seconds (lat += 0.0001 -> ~11.1m/step -> ~61 km)
                # 5500..5859 (360 pts x 2s = 12 min): stopped (speed=0.0 at fixed coord -> MUST produce 1 stop!)
                # 5860..6199: moving north again
                base_time = datetime(2026, 12, 6, 8, 0, 0)
                rows_to_insert = []
                lat = 37.0000
                lng = 37.3800
                for i in range(6200):
                    ts = (base_time + timedelta(seconds=i * 2)).strftime("%Y-%m-%d %H:%M:%S")
                    if 5500 <= i < 5860:
                        spd = 0.0
                    else:
                        lat += 0.0001
                        spd = 50.0 if i != 6100 else 125.0  # 1 speed violation past index 5000!
                    rows_to_insert.append((vid, lat, lng, spd, 0.0, 5.0, 1, 0, ts, ts))

                conn = sqlite3.connect(db_path)
                try:
                    conn.executemany(
                        "INSERT INTO history_routes (vehicle_id, latitude, longitude, speed, heading, accuracy, ignition, is_mock, recorded_at, received_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        rows_to_insert,
                    )
                    conn.commit()
                finally:
                    conn.close()

                start_iso = "2026-12-06T07:55:00Z"
                end_iso = "2026-12-06T12:00:00Z"

                # 1. Range > 7 days rejected with 400
                too_wide = requests.get(
                    f"{base_url}/api/reports/route-history",
                    headers=headers,
                    params={"vehicle_id": vid, "start": "2026-11-20T00:00:00Z", "end": "2026-12-06T00:00:00Z"},
                    timeout=5,
                )
                self.assertEqual(too_wide.status_code, 400)

                # 2. /api/reports/route-history: sampled to 5000, full distance + late stop detected!
                rh = requests.get(
                    f"{base_url}/api/reports/route-history",
                    headers=headers,
                    params={"vehicle_id": vid, "start": start_iso, "end": end_iso},
                    timeout=10,
                )
                self.assertEqual(rh.status_code, 200, rh.text)
                rh_data = rh.json()
                self.assertTrue(rh_data["sampled"])
                self.assertTrue(rh_data["truncated"])
                self.assertEqual(rh_data["summary"]["total_points"], 6200)
                self.assertEqual(rh_data["summary"]["returned_points"], 5000)
                self.assertEqual(len(rh_data["points"]), 5000)
                # First and last points match true route endpoints (not silently cut at index 4999!)
                self.assertEqual(rh_data["points"][0]["recorded_at"], "2026-12-06T08:00:00Z")
                expected_last = (base_time + timedelta(seconds=6199 * 2)).strftime("%Y-%m-%dT%H:%M:%SZ")
                self.assertEqual(rh_data["points"][-1]["recorded_at"], expected_last)
                # Stop at index 5500..5859 (12 min) MUST be detected!
                self.assertEqual(rh_data["summary"]["stop_count"], 1)
                self.assertGreaterEqual(rh_data["stops"][0]["duration_minutes"], 11.5)
                # Full distance (~5840 * 11.12m = ~64.9 km)
                self.assertGreater(rh_data["summary"]["total_distance_km"], 60.0)

                # 3. /api/reports/route: sampled to 5000, violation at index 6100 counted!
                rr = requests.get(
                    f"{base_url}/api/reports/route",
                    headers=headers,
                    params={"vehicle_id": vid, "start_date": start_iso, "end_date": end_iso},
                    timeout=10,
                )
                self.assertEqual(rr.status_code, 200, rr.text)
                rr_data = rr.json()
                self.assertTrue(rr_data["sampled"])
                self.assertEqual(rr_data["summary"]["total_points"], 6200)
                self.assertEqual(rr_data["summary"]["returned_points"], 5000)
                self.assertEqual(len(rr_data["rows"]), 5000)
                self.assertEqual(rr_data["summary"]["speed_violation_count"], 1)

                # 4. /api/vehicles/{id}/history: still JSON array (frontend compatible) + headers!
                vh = requests.get(
                    f"{base_url}/api/vehicles/{vid}/history",
                    headers=headers,
                    params={"start_date": start_iso, "end_date": end_iso},
                    timeout=10,
                )
                self.assertEqual(vh.status_code, 200, vh.text)
                self.assertIsInstance(vh.json(), list)
                self.assertEqual(len(vh.json()), 5000)
                self.assertEqual(vh.headers.get("X-History-Sampled"), "true")
                self.assertEqual(vh.headers.get("X-History-Total-Count"), "6200")
                self.assertEqual(vh.headers.get("X-History-Returned-Count"), "5000")

                # 5. /api/reports/fleet-summary: SQL aggregate matches full distance & max speed!
                fs = requests.get(
                    f"{base_url}/api/reports/fleet-summary",
                    headers=headers,
                    params={"start": start_iso, "end": end_iso},
                    timeout=10,
                )
                self.assertEqual(fs.status_code, 200, fs.text)
                fs_data = fs.json()
                self.assertEqual(len(fs_data["vehicles"]), 1)
                v_row = fs_data["vehicles"][0]
                self.assertAlmostEqual(v_row["period_distance_km"], rh_data["summary"]["total_distance_km"], delta=0.2)
                self.assertEqual(v_row["max_speed"], 125.0)
                self.assertGreater(v_row["driving_minutes"], 180.0)

                # 6. Soft delete preserves history, revokes device key, and hides vehicle from active listings
                v_dev_key = requests.post(
                    f"{base_url}/api/vehicles/{vid}/device-key", headers=headers, timeout=5
                ).json()["api_key"]
                del_res = requests.delete(f"{base_url}/api/vehicles/{vid}", headers=headers, timeout=5)
                self.assertEqual(del_res.status_code, 200)
                self.assertTrue(del_res.json()["soft_deleted"])

                self.assertEqual(requests.get(f"{base_url}/api/vehicles", headers=headers, timeout=5).json(), [])
                self.assertEqual(requests.get(f"{base_url}/api/vehicles/{vid}", headers=headers, timeout=5).status_code, 404)
                self.assertEqual(
                    requests.get(f"{base_url}/api/device/vehicles", headers={"X-API-Key": v_dev_key}, timeout=5).status_code,
                    401,
                )

                # History MUST still exist in DB after soft delete!
                conn = sqlite3.connect(db_path)
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM history_routes WHERE vehicle_id = ?", (vid,)).fetchone()[0], 6200)
                finally:
                    conn.close()

                # Archived endpoint lists soft-deleted vehicle
                archived = requests.get(f"{base_url}/api/vehicles/archived", headers=headers, timeout=5).json()
                self.assertEqual(len(archived), 1)
                self.assertIsNotNone(archived[0]["deleted_at"])

                # Purge requires confirm=true
                purge_no = requests.delete(f"{base_url}/api/vehicles/{vid}/purge", headers=headers, timeout=5)
                self.assertEqual(purge_no.status_code, 400)

                purge_yes = requests.delete(
                    f"{base_url}/api/vehicles/{vid}/purge",
                    headers=headers,
                    params={"confirm": "true"},
                    timeout=5,
                )
                self.assertEqual(purge_yes.status_code, 200)
                self.assertEqual(purge_yes.json()["purged_id"], vid)

                conn = sqlite3.connect(db_path)
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM vehicles WHERE id = ?", (vid,)).fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM history_routes WHERE vehicle_id = ?", (vid,)).fetchone()[0], 0)
                finally:
                    conn.close()

                # 7. AlertSettings cache updates immediately after PUT
                put_s = requests.put(
                    f"{base_url}/api/settings/alerts",
                    headers=headers,
                    json={"default_speed_limit": 95.0, "alert_email_to": "ops@filotakip.com"},
                    timeout=5,
                )
                self.assertEqual(put_s.status_code, 200)
                get_s = requests.get(f"{base_url}/api/settings/alerts", headers=headers, timeout=5)
                self.assertEqual(get_s.json()["default_speed_limit"], 95.0)
                self.assertEqual(get_s.json()["alert_email_to"], "ops@filotakip.com")
            finally:
                _stop_server(proc)

    def test_heartbeat_idempotent_single_alarm_and_retention_disabled_by_default(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "hb_ret.db"
            archive_dir = Path(tmpdir) / "archives"
            db_url = f"sqlite:///{db_path.as_posix()}"
            env = os.environ.copy()
            env.update(
                {
                    "APP_ENV": "development",
                    "DATABASE_URL": db_url,
                    "PYTHONPATH": str(BACKEND_DIR),
                }
            )
            env.pop("HISTORY_RETENTION_ENABLED", None)

            # Migrate + seed stale vehicle + old/new history rows
            setup = """
from datetime import timedelta
from db import SessionLocal, run_migrations, utcnow
from models import Alert, HistoryRoute, LiveLocation, Vehicle
import main

run_migrations()
db = SessionLocal()
try:
    v = Vehicle(plate="27 HB 001", brand="Ford", model="Transit", year=2025, status="active")
    db.add(v)
    db.commit()
    db.refresh(v)

    old_ts = utcnow() - timedelta(minutes=5)
    db.add(LiveLocation(vehicle_id=v.id, latitude=37.07, longitude=37.38, speed=30.0, heading=0.0, ignition=True, accuracy=5.0, device_time=old_ts, last_seen_at=old_ts, last_updated=old_ts))
    # 3 old history rows (> 90 days) + 2 recent rows
    for i in range(3):
        ts = utcnow() - timedelta(days=100, seconds=i * 10)
        db.add(HistoryRoute(vehicle_id=v.id, latitude=37.07, longitude=37.38, speed=20.0, recorded_at=ts, received_at=ts))
    for i in range(2):
        ts = utcnow() - timedelta(days=2, seconds=i * 10)
        db.add(HistoryRoute(vehicle_id=v.id, latitude=37.07, longitude=37.38, speed=20.0, recorded_at=ts, received_at=ts))
    db.commit()

    b1 = main.check_stale_heartbeats_sync(db)
    b2 = main.check_stale_heartbeats_sync(db)
    assert len(b1) == 1, f"Expected 1 heartbeat alarm, got {len(b1)}"
    assert len(b2) == 0, f"Expected 0 duplicate heartbeat alarms, got {len(b2)}"
    assert db.query(Alert).filter_by(alert_type="SIGNAL_LOST").count() == 1
    print("HB_OK")
finally:
    db.close()
"""
            res_hb = subprocess.run([sys.executable, "-c", setup], cwd=tmpdir, env=env, capture_output=True, text=True)
            self.assertEqual(res_hb.returncode, 0, res_hb.stderr)
            self.assertIn("HB_OK", res_hb.stdout)

            # 1. Retention default dry-run counts 3 eligible rows and deletes 0
            res_dry = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "retention.py"), "--days", "90"],
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_dry.returncode, 0, res_dry.stderr)
            dry_json = json.loads(res_dry.stdout)
            self.assertEqual(dry_json["mode"], "dry_run")
            self.assertEqual(dry_json["eligible_rows"], 3)
            self.assertEqual(dry_json["deleted_rows"], 0)

            # 2. --execute WITHOUT HISTORY_RETENTION_ENABLED=1 MUST fail and delete 0 rows
            res_blocked = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "retention.py"), "--days", "90", "--execute"],
                cwd=tmpdir,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res_blocked.returncode, 0)

            # 3. --execute WITH HISTORY_RETENTION_ENABLED=1 + --archive-dir archives & deletes only 3 old rows
            res_exec = subprocess.run(
                [
                    sys.executable,
                    str(BACKEND_DIR / "retention.py"),
                    "--days",
                    "90",
                    "--archive-dir",
                    str(archive_dir),
                    "--execute",
                ],
                cwd=tmpdir,
                env={**env, "HISTORY_RETENTION_ENABLED": "1"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_exec.returncode, 0, res_exec.stderr)
            exec_json = json.loads(res_exec.stdout)
            self.assertEqual(exec_json["archived_rows"], 3)
            self.assertEqual(exec_json["deleted_rows"], 3)
            with gzip.open(exec_json["archive_file"], "rt", encoding="utf-8") as f:
                archived_lines = [json.loads(line) for line in f]
            self.assertEqual(len(archived_lines), 3)

            conn = sqlite3.connect(db_path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM history_routes").fetchone()[0], 2)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
