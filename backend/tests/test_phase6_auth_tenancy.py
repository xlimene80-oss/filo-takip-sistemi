import asyncio
import hashlib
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


def _start_server(tmpdir: str, db_path: Path, extra_env: dict | None = None):
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}/ws/tracking"
    env = os.environ.copy()
    env.update(
        {
            "APP_ENV": "production",
            "JWT_SECRET_KEY": VALID_JWT_SECRET,
            "DEVICE_API_KEY": VALID_DEVICE_KEY,
            "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
            "PYTHONPATH": str(BACKEND_DIR),
            "PYTHONIOENCODING": "utf-8",
            "WS_SNAPSHOT_INTERVAL_SECONDS": "0.5",
            "WS_TOKEN_REVALIDATE_SECONDS": "1.0",
        }
    )
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=tmpdir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    _wait_for_health(base_url, proc)
    return proc, base_url, ws_url, env


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class TestPhase6AuthAndTenancy(unittest.TestCase):
    def test_migration_0005_0006_preserves_existing_data_and_downgrades(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "mig6.db"
            db_url = f"sqlite:///{db_path.as_posix()}"

            # Start at Phase 5 schema (0004) and populate existing records
            res_0004 = _run_alembic(["upgrade", "0004_phase5_alert_logic"], db_url)
            self.assertEqual(res_0004.returncode, 0, res_0004.stderr)

            conn = sqlite3.connect(db_path)
            try:
                now_str = "2026-12-06 12:00:00"
                conn.execute(
                    "INSERT INTO users (id, username, email, hashed_password, full_name, role, is_active, created_at) "
                    "VALUES (1, 'old@org.com', 'old@org.com', 'pbkdf2_sha256$120000$aa$bb', 'Old Admin', 'admin', 1, ?)",
                    (now_str,),
                )
                conn.execute(
                    "INSERT INTO vehicles (id, plate, brand, model, year, status, speed_limit, created_at) "
                    "VALUES (1, '27 OLD 01', 'Ford', 'Transit', 2024, 'active', 110.0, ?)",
                    (now_str,),
                )
                conn.execute(
                    "INSERT INTO drivers (id, full_name, phone, license_no, vehicle_id) "
                    "VALUES (1, 'Ali Kaya', '+905551112233', 'B-123', 1)"
                )
                conn.execute(
                    "INSERT INTO geofences (id, name, coordinates, is_active, created_at) "
                    "VALUES (1, 'Depo', '[[37.0,37.3],[37.1,37.3],[37.1,37.4]]', 1, ?)",
                    (now_str,),
                )
                conn.execute(
                    "INSERT INTO alerts (id, vehicle_id, geofence_id, plate, alert_type, severity, message, is_read, created_at) "
                    "VALUES (1, 1, 1, '27 OLD 01', 'GEOFENCE_ENTER', 'INFO', 'Girdi', 0, ?)",
                    (now_str,),
                )
                conn.execute(
                    "INSERT INTO driving_events (id, vehicle_id, driver_name, event_type, speed_kmh, lat, lng, created_at) "
                    "VALUES (1, 1, 'Ali Kaya', 'SPEEDING', 130.0, 37.05, 37.35, ?)",
                    (now_str,),
                )
                conn.execute(
                    "INSERT INTO alert_settings (id, default_speed_limit, signal_lost_threshold_minutes, signal_lost_ignition_off_minutes) "
                    "VALUES (1, 105.0, 6, 45)"
                )
                conn.commit()
            finally:
                conn.close()

            # Upgrade to 0006 (head)
            res_head = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_head.returncode, 0, res_head.stderr)

            conn = sqlite3.connect(db_path)
            try:
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                orgs = conn.execute("SELECT id, slug, is_active FROM organizations").fetchall()
                self.assertEqual(orgs, [(1, "default", 1)])
                for tbl in ("users", "vehicles", "drivers", "geofences", "alerts", "driving_events", "alert_settings"):
                    rows = conn.execute(f"SELECT id, organization_id FROM {tbl}").fetchall()
                    self.assertEqual(rows, [(1, 1)], f"{tbl} did not backfill organization_id=1")
                tv = conn.execute("SELECT token_version FROM users WHERE id = 1").fetchone()[0]
                self.assertEqual(tv, 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM device_api_keys").fetchone()[0], 0)
            finally:
                conn.close()

            # Downgrade back to 0004 and re-upgrade to head with zero data loss
            res_down = _run_alembic(["downgrade", "0004_phase5_alert_logic"], db_url)
            self.assertEqual(res_down.returncode, 0, res_down.stderr)
            conn = sqlite3.connect(db_path)
            try:
                for tbl in ("users", "vehicles", "drivers", "geofences", "alerts", "driving_events", "alert_settings"):
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0], 1)
            finally:
                conn.close()

            res_reup = _run_alembic(["upgrade", "head"], db_url)
            self.assertEqual(res_reup.returncode, 0, res_reup.stderr)

    def test_multi_tenant_organization_isolation_rest_and_websocket(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "tenancy.db"
            proc, base_url, ws_url, env = _start_server(tmpdir, db_path)
            try:
                # Seed 2 organizations with 1 admin each
                seed = f"""
import sys
sys.path.insert(0, r"{BACKEND_DIR}")
from db import SessionLocal
from models import Organization, User
from security import hash_password
db = SessionLocal()
try:
    org_a = db.query(Organization).filter_by(slug="default").first()
    org_b = Organization(name="Beta Lojistik", slug="beta", is_active=True)
    db.add(org_b)
    db.commit()
    db.refresh(org_b)
    db.add(User(organization_id=org_a.id, username="a@org.com", email="a@org.com", full_name="Admin A", hashed_password=hash_password("OrgAPassword2026!"), role="admin", is_active=True))
    db.add(User(organization_id=org_b.id, username="b@org.com", email="b@org.com", full_name="Admin B", hashed_password=hash_password("OrgBPassword2026!"), role="admin", is_active=True))
    db.commit()
finally:
    db.close()
"""
                subprocess.run([sys.executable, "-c", seed], cwd=tmpdir, env=env, check=True)

                tok_a = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "a@org.com", "password": "OrgAPassword2026!"},
                    timeout=5,
                ).json()["access_token"]
                tok_b = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "b@org.com", "password": "OrgBPassword2026!"},
                    timeout=5,
                ).json()["access_token"]
                ha = {"Authorization": f"Bearer {tok_a}"}
                hb = {"Authorization": f"Bearer {tok_b}"}

                # Same plate allowed in different organizations!
                va = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=ha,
                    json={"plate": "27 SAME 01", "brand": "Ford", "model": "Transit", "year": 2025, "speed_limit": 90.0},
                    timeout=5,
                )
                vb = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=hb,
                    json={"plate": "27 SAME 01", "brand": "Fiat", "model": "Doblo", "year": 2024, "speed_limit": 90.0},
                    timeout=5,
                )
                self.assertEqual(va.status_code, 201, va.text)
                self.assertEqual(vb.status_code, 201, vb.text)
                vid_a, vid_b = va.json()["id"], vb.json()["id"]

                # Drivers & geofences per org
                da = requests.post(
                    f"{base_url}/api/drivers",
                    headers=ha,
                    json={"full_name": "OrgA Driver", "phone": "+905550001111", "license_no": "A-1", "vehicle_id": vid_a},
                    timeout=5,
                ).json()
                db_drv = requests.post(
                    f"{base_url}/api/drivers",
                    headers=hb,
                    json={"full_name": "OrgB Driver", "phone": "+905550002222", "license_no": "B-2", "vehicle_id": vid_b},
                    timeout=5,
                ).json()
                gfa = requests.post(
                    f"{base_url}/api/geofences",
                    headers=ha,
                    json={"name": "OrgA Depo", "coordinates": [[37.05, 37.35], [37.10, 37.35], [37.10, 37.42], [37.05, 37.42]]},
                    timeout=5,
                ).json()
                gfb = requests.post(
                    f"{base_url}/api/geofences",
                    headers=hb,
                    json={"name": "OrgB Depo", "coordinates": [[38.05, 38.35], [38.10, 38.35], [38.10, 38.42], [38.05, 38.42]]},
                    timeout=5,
                ).json()

                # Cross-org vehicle assignment must fail with 404
                cross_assign = requests.post(
                    f"{base_url}/api/drivers",
                    headers=ha,
                    json={"full_name": "Intruder", "phone": "+905550009999", "license_no": "X-9", "vehicle_id": vid_b},
                    timeout=5,
                )
                self.assertEqual(cross_assign.status_code, 404)

                # Strict REST isolation on listings & direct ID lookups
                self.assertEqual([v["id"] for v in requests.get(f"{base_url}/api/vehicles", headers=ha, timeout=5).json()], [vid_a])
                self.assertEqual([v["id"] for v in requests.get(f"{base_url}/api/vehicles", headers=hb, timeout=5).json()], [vid_b])
                self.assertEqual(requests.get(f"{base_url}/api/vehicles/{vid_b}", headers=ha, timeout=5).status_code, 404)
                self.assertEqual(requests.get(f"{base_url}/api/vehicles/{vid_b}/history", headers=ha, timeout=5).status_code, 404)
                self.assertEqual(requests.get(f"{base_url}/api/reports/route-history", headers=ha, params={"vehicle_id": vid_b}, timeout=5).status_code, 404)
                self.assertEqual(requests.get(f"{base_url}/api/reports/route", headers=ha, params={"vehicle_id": vid_b}, timeout=5).status_code, 404)
                self.assertEqual(requests.delete(f"{base_url}/api/drivers/{db_drv['id']}", headers=ha, timeout=5).status_code, 404)
                self.assertEqual(requests.delete(f"{base_url}/api/geofences/{gfb['id']}", headers=ha, timeout=5).status_code, 404)
                self.assertEqual([d["id"] for d in requests.get(f"{base_url}/api/drivers", headers=ha, timeout=5).json()], [da["id"]])
                self.assertEqual([g["id"] for g in requests.get(f"{base_url}/api/geofences", headers=ha, timeout=5).json()], [gfa["id"]])

                # Issue device key for Org A's vehicle
                key_a = requests.post(f"{base_url}/api/vehicles/{vid_a}/device-key", headers=ha, timeout=5).json()["api_key"]
                self.assertEqual(requests.post(f"{base_url}/api/vehicles/{vid_b}/device-key", headers=ha, timeout=5).status_code, 404)

                # WebSocket isolation: Org A and Org B connect simultaneously; Org A speeding alarm MUST NOT leak to Org B!
                async def check_ws_isolation():
                    async with websockets.connect(f"{ws_url}?token={tok_a}") as ws_a, websockets.connect(
                        f"{ws_url}?token={tok_b}"
                    ) as ws_b:
                        init_a = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=5.0))
                        init_b = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=5.0))
                        self.assertEqual([v["id"] for v in init_a["vehicles"]], [vid_a])
                        self.assertEqual([v["id"] for v in init_b["vehicles"]], [vid_b])
                        self.assertEqual([g["id"] for g in init_a["geofences"]], [gfa["id"]])
                        self.assertEqual([g["id"] for g in init_b["geofences"]], [gfb["id"]])

                        # Trigger SPEED_VIOLATION alarm on Org A vehicle
                        ping_res = await asyncio.to_thread(
                            requests.post,
                            f"{base_url}/api/tracking/ping",
                            headers={"X-API-Key": key_a},
                            json={
                                "vehicle_id": vid_a,
                                "event_type": "PING",
                                "latitude": 37.07,
                                "longitude": 37.38,
                                "speed": 135.0,
                                "ignition": True,
                                "accuracy": 5.0,
                            },
                            timeout=5,
                        )
                        self.assertEqual(ping_res.status_code, 200, ping_res.text)

                        # Org A MUST receive the ALARM; Org B MUST NOT receive any ALARM or Org A vehicle!
                        got_alarm_a = False
                        deadline = time.time() + 3.0
                        while time.time() < deadline and not got_alarm_a:
                            msg = json.loads(await asyncio.wait_for(ws_a.recv(), timeout=2.0))
                            if msg.get("type") == "ALARM":
                                self.assertEqual(msg["vehicle_id"], vid_a)
                                self.assertNotIn("_organization_id", msg)
                                got_alarm_a = True
                        self.assertTrue(got_alarm_a, "Org A did not receive its own ALARM over WebSocket")

                        # Read 2 messages on Org B and assert zero ALARMs and zero Org A vehicles
                        for _ in range(2):
                            msg_b = json.loads(await asyncio.wait_for(ws_b.recv(), timeout=2.0))
                            self.assertNotEqual(msg_b.get("type"), "ALARM", f"Org A alarm leaked to Org B: {msg_b}")
                            self.assertEqual([v["id"] for v in msg_b.get("vehicles", [])], [vid_b])

                asyncio.run(check_ws_isolation())

                # Alerts & driver-scores isolation
                alerts_a = requests.get(f"{base_url}/api/alerts", headers=ha, timeout=5).json()
                alerts_b = requests.get(f"{base_url}/api/alerts", headers=hb, timeout=5).json()
                self.assertGreaterEqual(len(alerts_a["alerts"]), 1)
                self.assertEqual(len(alerts_b["alerts"]), 0)
                aid_a = alerts_a["alerts"][0]["id"]
                self.assertEqual(requests.patch(f"{base_url}/api/alerts/{aid_a}/read", headers=hb, timeout=5).status_code, 404)

                ds_a = requests.get(f"{base_url}/api/reports/driver-scores", headers=ha, timeout=5).json()
                ds_b = requests.get(f"{base_url}/api/reports/driver-scores", headers=hb, timeout=5).json()
                self.assertEqual(ds_a["summary"]["total_events"], 1)
                self.assertEqual(ds_b["summary"]["total_events"], 0)
            finally:
                _stop_server(proc)

    def test_role_matrix_rbac_and_pii_masking(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "rbac.db"
            proc, base_url, ws_url, env = _start_server(tmpdir, db_path)
            try:
                seed = f"""
import sys
sys.path.insert(0, r"{BACKEND_DIR}")
from db import SessionLocal
from models import User
from security import hash_password
db = SessionLocal()
try:
    db.add(User(organization_id=1, username="adm@t.com", email="adm@t.com", full_name="Admin", hashed_password=hash_password("AdminPassword2026!"), role="admin", is_active=True))
    db.add(User(organization_id=1, username="mgr@t.com", email="mgr@t.com", full_name="Manager", hashed_password=hash_password("ManagerPassword2026!"), role="fleet_manager", is_active=True))
    db.add(User(organization_id=1, username="vwr@t.com", email="vwr@t.com", full_name="Viewer", hashed_password=hash_password("ViewerPassword2026!"), role="viewer", is_active=True))
    db.commit()
finally:
    db.close()
"""
                subprocess.run([sys.executable, "-c", seed], cwd=tmpdir, env=env, check=True)

                def _login(email, pwd):
                    r = requests.post(f"{base_url}/api/auth/login", json={"email": email, "password": pwd}, timeout=5)
                    self.assertEqual(r.status_code, 200, r.text)
                    return r.json()["access_token"], r.json()["user"]["id"]

                tok_adm, _ = _login("adm@t.com", "AdminPassword2026!")
                tok_mgr, _ = _login("mgr@t.com", "ManagerPassword2026!")
                tok_vwr, vwr_id = _login("vwr@t.com", "ViewerPassword2026!")
                h_adm = {"Authorization": f"Bearer {tok_adm}"}
                h_mgr = {"Authorization": f"Bearer {tok_mgr}"}
                h_vwr = {"Authorization": f"Bearer {tok_vwr}"}

                # fleet_manager can create vehicle, driver, geofence, device key, and READ alert settings
                v = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=h_mgr,
                    json={"plate": "27 MGR 01", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                )
                self.assertEqual(v.status_code, 201, v.text)
                vid = v.json()["id"]

                d = requests.post(
                    f"{base_url}/api/drivers",
                    headers=h_mgr,
                    json={"full_name": "Mehmet Sürücü", "phone": "+905321234567", "license_no": "E-777888", "vehicle_id": vid},
                    timeout=5,
                )
                self.assertEqual(d.status_code, 201, d.text)
                self.assertEqual(d.json()["phone"], "+905321234567")

                gf = requests.post(
                    f"{base_url}/api/geofences",
                    headers=h_mgr,
                    json={"name": "Mgr Depo", "coordinates": [[37.0, 37.3], [37.1, 37.3], [37.1, 37.4]]},
                    timeout=5,
                )
                self.assertEqual(gf.status_code, 201, gf.text)
                self.assertEqual(requests.get(f"{base_url}/api/settings/alerts", headers=h_mgr, timeout=5).status_code, 200)
                self.assertEqual(requests.post(f"{base_url}/api/vehicles/{vid}/device-key", headers=h_mgr, timeout=5).status_code, 201)

                # fleet_manager is FORBIDDEN from admin-only endpoints
                self.assertEqual(requests.put(f"{base_url}/api/settings/alerts", headers=h_mgr, json={"default_speed_limit": 95.0}, timeout=5).status_code, 403)
                self.assertEqual(requests.get(f"{base_url}/api/vehicles/archived", headers=h_mgr, timeout=5).status_code, 403)
                self.assertEqual(requests.delete(f"{base_url}/api/vehicles/{vid}/purge", headers=h_mgr, params={"confirm": "true"}, timeout=5).status_code, 403)
                self.assertEqual(requests.post(f"{base_url}/api/users/{vwr_id}/revoke-tokens", headers=h_mgr, timeout=5).status_code, 403)

                # viewer gets masked PII on vehicles, drivers, reports, and WebSocket
                v_vwr = requests.get(f"{base_url}/api/vehicles", headers=h_vwr, timeout=5).json()
                self.assertEqual(len(v_vwr), 1)
                self.assertEqual(v_vwr[0]["driver"], "Mehmet Sürücü")
                self.assertIsNone(v_vwr[0]["driver_phone"])

                v_mgr = requests.get(f"{base_url}/api/vehicles", headers=h_mgr, timeout=5).json()
                self.assertEqual(v_mgr[0]["driver_phone"], "+905321234567")

                drv_vwr = requests.get(f"{base_url}/api/drivers", headers=h_vwr, timeout=5).json()
                self.assertEqual(len(drv_vwr), 1)
                self.assertIsNone(drv_vwr[0]["phone"])
                self.assertIsNone(drv_vwr[0]["license_no"])

                rh_vwr = requests.get(f"{base_url}/api/reports/route-history", headers=h_vwr, params={"vehicle_id": vid}, timeout=5).json()
                self.assertIsNone(rh_vwr["vehicle"]["driver_phone"])

                ds_vwr = requests.get(f"{base_url}/api/reports/driver-scores", headers=h_vwr, timeout=5).json()
                self.assertIsNone(ds_vwr["scores"][0]["driver_phone"])

                async def check_viewer_ws_pii():
                    async with websockets.connect(f"{ws_url}?token={tok_vwr}") as ws_v:
                        msg = json.loads(await asyncio.wait_for(ws_v.recv(), timeout=5.0))
                        self.assertIsNone(msg["vehicles"][0]["driver_phone"])

                asyncio.run(check_viewer_ws_pii())

                # viewer is FORBIDDEN from settings & mutations
                self.assertEqual(requests.get(f"{base_url}/api/settings/alerts", headers=h_vwr, timeout=5).status_code, 403)
                self.assertEqual(requests.post(f"{base_url}/api/vehicles", headers=h_vwr, json={"plate": "27 VWR 01", "brand": "X", "model": "Y", "year": 2025}, timeout=5).status_code, 403)
                self.assertEqual(requests.post(f"{base_url}/api/vehicles/{vid}/device-key", headers=h_vwr, timeout=5).status_code, 403)
                self.assertEqual(requests.delete(f"{base_url}/api/vehicles/{vid}", headers=h_vwr, timeout=5).status_code, 403)

                # admin succeeds on admin-only endpoints
                self.assertEqual(requests.put(f"{base_url}/api/settings/alerts", headers=h_adm, json={"default_speed_limit": 95.0}, timeout=5).status_code, 200)
                self.assertEqual(requests.delete(f"{base_url}/api/vehicles/{vid}", headers=h_mgr, timeout=5).status_code, 200)
                self.assertEqual(len(requests.get(f"{base_url}/api/vehicles/archived", headers=h_adm, timeout=5).json()), 1)
                self.assertEqual(requests.delete(f"{base_url}/api/vehicles/{vid}/purge", headers=h_adm, params={"confirm": "true"}, timeout=5).status_code, 200)
            finally:
                _stop_server(proc)

    def test_per_vehicle_device_api_keys_isolation_rotation_revocation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "devkeys.db"
            proc, base_url, _, env = _start_server(tmpdir, db_path, extra_env={"RUN_BACKGROUND_TASKS": "0"})
            try:
                subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={**env, "ADMIN_EMAIL": "dk@t.com", "ADMIN_PASSWORD": "DeviceKeyAdminPass2026!"},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                tok = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "dk@t.com", "password": "DeviceKeyAdminPass2026!"},
                    timeout=5,
                ).json()["access_token"]
                h = {"Authorization": f"Bearer {tok}"}

                v1 = requests.post(f"{base_url}/api/vehicles", headers=h, json={"plate": "27 DK 001", "brand": "Ford", "model": "Transit", "year": 2025}, timeout=5).json()["id"]
                v2 = requests.post(f"{base_url}/api/vehicles", headers=h, json={"plate": "27 DK 002", "brand": "Fiat", "model": "Doblo", "year": 2025}, timeout=5).json()["id"]

                # Global shared key disabled by default
                self.assertEqual(requests.get(f"{base_url}/api/device/vehicles", headers={"X-API-Key": VALID_DEVICE_KEY}, timeout=5).status_code, 401)

                # Metadata before issuing key
                meta0 = requests.get(f"{base_url}/api/vehicles/{v1}/device-key", headers=h, timeout=5).json()
                self.assertFalse(meta0["has_active_key"])

                # Issue key for v1
                k1_res = requests.post(f"{base_url}/api/vehicles/{v1}/device-key", headers=h, timeout=5)
                self.assertEqual(k1_res.status_code, 201, k1_res.text)
                raw_k1 = k1_res.json()["api_key"]
                self.assertTrue(raw_k1.startswith("flk_"))

                # DB stores ONLY sha-256 hash, never plaintext
                conn = sqlite3.connect(db_path)
                try:
                    stored_hash = conn.execute("SELECT key_hash FROM device_api_keys WHERE vehicle_id = ?", (v1,)).fetchone()[0]
                finally:
                    conn.close()
                self.assertNotEqual(stored_hash, raw_k1)
                self.assertEqual(stored_hash, hashlib.sha256(raw_k1.encode("utf-8")).hexdigest())

                # Metadata exposes prefix only (never hash or secret)
                meta1 = requests.get(f"{base_url}/api/vehicles/{v1}/device-key", headers=h, timeout=5).json()
                self.assertTrue(meta1["has_active_key"])
                self.assertEqual(meta1["key_prefix"], raw_k1[:12])
                self.assertNotIn("api_key", meta1)
                self.assertNotIn("key_hash", meta1)

                # /api/device/vehicles returns ONLY v1 (never v2!)
                dv = requests.get(f"{base_url}/api/device/vehicles", headers={"X-API-Key": raw_k1}, timeout=5)
                self.assertEqual(dv.status_code, 200)
                self.assertEqual([x["id"] for x in dv.json()], [v1])

                # Sending ping for v2 with v1's key -> 403 Forbidden
                spoof_ping = requests.post(
                    f"{base_url}/api/tracking/ping",
                    headers={"X-API-Key": raw_k1},
                    json={"vehicle_id": v2, "latitude": 37.07, "longitude": 37.38, "speed": 30.0, "ignition": True, "accuracy": 5.0},
                    timeout=5,
                )
                self.assertEqual(spoof_ping.status_code, 403)

                # Batch with [v1, v2] using v1's key -> accepts v1, rejects v2 as unauthorized_vehicle
                now_iso = _iso(datetime.now(timezone.utc) - timedelta(seconds=5))
                batch_res = requests.post(
                    f"{base_url}/api/locations/batch",
                    headers={"X-API-Key": raw_k1},
                    json=[
                        {"vehicle_id": v1, "latitude": 37.07, "longitude": 37.38, "speed": 40.0, "ignition": True, "accuracy": 5.0, "timestamp": now_iso},
                        {"vehicle_id": v2, "latitude": 37.08, "longitude": 37.39, "speed": 40.0, "ignition": True, "accuracy": 5.0, "timestamp": now_iso},
                    ],
                    timeout=5,
                )
                self.assertEqual(batch_res.status_code, 200, batch_res.text)
                b_json = batch_res.json()
                self.assertEqual(b_json["accepted"], 1)
                self.assertEqual(b_json["rejected"], 1)
                self.assertEqual(b_json["results"][1]["reason"], "unauthorized_vehicle")

                # Rotate v1 key -> old key immediately returns 401, new key works
                raw_k1_new = requests.post(f"{base_url}/api/vehicles/{v1}/device-key", headers=h, timeout=5).json()["api_key"]
                self.assertNotEqual(raw_k1, raw_k1_new)
                self.assertEqual(requests.get(f"{base_url}/api/device/vehicles", headers={"X-API-Key": raw_k1}, timeout=5).status_code, 401)
                self.assertEqual(requests.get(f"{base_url}/api/device/vehicles", headers={"X-API-Key": raw_k1_new}, timeout=5).status_code, 200)

                # Revoke v1 key -> returns 401
                rev = requests.delete(f"{base_url}/api/vehicles/{v1}/device-key", headers=h, timeout=5)
                self.assertEqual(rev.status_code, 200)
                self.assertEqual(rev.json()["revoked"], 1)
                self.assertEqual(requests.get(f"{base_url}/api/device/vehicles", headers={"X-API-Key": raw_k1_new}, timeout=5).status_code, 401)
            finally:
                _stop_server(proc)

    def test_auth_hardening_lockout_pbkdf2_rehash_refresh_and_revocation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "auth_hard.db"
            proc, base_url, ws_url, env = _start_server(tmpdir, db_path)
            try:
                # Seed legacy 120k PBKDF2 admin + second user
                seed = f"""
import hashlib, secrets, sys
sys.path.insert(0, r"{BACKEND_DIR}")
from db import SessionLocal
from models import User
from security import hash_password

salt = secrets.token_hex(16)
dk = hashlib.pbkdf2_hmac("sha256", b"LegacyAdminPass2026!", salt.encode("utf-8"), 120000)
legacy_hash = f"pbkdf2_sha256$120000${{salt}}${{dk.hex()}}"

db = SessionLocal()
try:
    db.add(User(organization_id=1, username="leg@t.com", email="leg@t.com", full_name="Legacy Admin", hashed_password=legacy_hash, role="admin", is_active=True))
    db.add(User(organization_id=1, username="usr@t.com", email="usr@t.com", full_name="Normal User", hashed_password=hash_password("NormalUserPass2026!"), role="viewer", is_active=True))
    db.commit()
finally:
    db.close()
"""
                subprocess.run([sys.executable, "-c", seed], cwd=tmpdir, env=env, check=True)

                # 1. 5 failed login attempts from IP 10.0.0.1 -> 5th returns 429 + Retry-After, 6th even with RIGHT password stays locked (429)
                for attempt in range(4):
                    r_bad = requests.post(
                        f"{base_url}/api/auth/login",
                        headers={"X-Forwarded-For": "10.0.0.1"},
                        json={"email": "leg@t.com", "password": f"WrongPass-{attempt}"},
                        timeout=5,
                    )
                    self.assertEqual(r_bad.status_code, 401)

                r_lock = requests.post(
                    f"{base_url}/api/auth/login",
                    headers={"X-Forwarded-For": "10.0.0.1"},
                    json={"email": "leg@t.com", "password": "WrongPass-final"},
                    timeout=5,
                )
                self.assertEqual(r_lock.status_code, 429)
                self.assertIn("Retry-After", r_lock.headers)

                r_still_locked = requests.post(
                    f"{base_url}/api/auth/login",
                    headers={"X-Forwarded-For": "10.0.0.1"},
                    json={"email": "leg@t.com", "password": "LegacyAdminPass2026!"},
                    timeout=5,
                )
                self.assertEqual(r_still_locked.status_code, 429)

                # 2. Successful login from clean IP upgrades PBKDF2 120k -> 600k transparently
                r_ok = requests.post(
                    f"{base_url}/api/auth/login",
                    headers={"X-Forwarded-For": "10.0.0.2"},
                    json={"email": "leg@t.com", "password": "LegacyAdminPass2026!"},
                    timeout=5,
                )
                self.assertEqual(r_ok.status_code, 200, r_ok.text)
                login_body = r_ok.json()
                access_tok = login_body["access_token"]
                refresh_tok = login_body["refresh_token"]
                self.assertEqual(login_body["expires_in"], 3600)

                conn = sqlite3.connect(db_path)
                try:
                    new_hash = conn.execute("SELECT hashed_password FROM users WHERE email = 'leg@t.com'").fetchone()[0]
                finally:
                    conn.close()
                self.assertTrue(new_hash.startswith("pbkdf2_sha256$600000$"), f"Expected 600k rehash, got: {new_hash[:30]}")

                # 3. Refresh token cannot be used as Bearer access token, but works on /api/auth/refresh
                self.assertEqual(
                    requests.get(f"{base_url}/api/auth/me", headers={"Authorization": f"Bearer {refresh_tok}"}, timeout=5).status_code,
                    401,
                )
                ref_res = requests.post(f"{base_url}/api/auth/refresh", json={"refresh_token": refresh_tok}, timeout=5)
                self.assertEqual(ref_res.status_code, 200, ref_res.text)
                fresh_access = ref_res.json()["access_token"]
                self.assertEqual(
                    requests.get(f"{base_url}/api/auth/me", headers={"Authorization": f"Bearer {fresh_access}"}, timeout=5).status_code,
                    200,
                )

                # 4. Logout revokes ALL tokens immediately (REST 401, refresh 401, AND open WebSocket closes 4401)
                async def check_logout_revokes_ws():
                    async with websockets.connect(f"{ws_url}?token={fresh_access}") as ws:
                        _ = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        out_res = await asyncio.to_thread(
                            requests.post,
                            f"{base_url}/api/auth/logout",
                            headers={"Authorization": f"Bearer {fresh_access}"},
                            timeout=5,
                        )
                        self.assertEqual(out_res.status_code, 200)

                        # Immediate REST & refresh rejection
                        me_after = await asyncio.to_thread(
                            requests.get,
                            f"{base_url}/api/auth/me",
                            headers={"Authorization": f"Bearer {access_tok}"},
                            timeout=5,
                        )
                        self.assertEqual(me_after.status_code, 401)

                        ref_after = await asyncio.to_thread(
                            requests.post,
                            f"{base_url}/api/auth/refresh",
                            json={"refresh_token": refresh_tok},
                            timeout=5,
                        )
                        self.assertEqual(ref_after.status_code, 401)

                        # WebSocket drops with 4401 on periodic token_version revalidation
                        closed_4401 = False
                        deadline = time.time() + 4.0
                        while time.time() < deadline:
                            try:
                                await asyncio.wait_for(ws.recv(), timeout=1.0)
                            except websockets.exceptions.ConnectionClosed as exc:
                                if exc.code == 4401:
                                    closed_4401 = True
                                break
                            except asyncio.TimeoutError:
                                continue
                        self.assertTrue(closed_4401, "Expected WebSocket 4401 close after logout")

                asyncio.run(check_logout_revokes_ws())

                # 5. Admin revoke-tokens invalidates another user's active token immediately
                adm_new = requests.post(
                    f"{base_url}/api/auth/login",
                    headers={"X-Forwarded-For": "10.0.0.2"},
                    json={"email": "leg@t.com", "password": "LegacyAdminPass2026!"},
                    timeout=5,
                ).json()["access_token"]
                usr_login = requests.post(
                    f"{base_url}/api/auth/login",
                    headers={"X-Forwarded-For": "10.0.0.3"},
                    json={"email": "usr@t.com", "password": "NormalUserPass2026!"},
                    timeout=5,
                ).json()
                usr_tok = usr_login["access_token"]
                usr_id = usr_login["user"]["id"]

                self.assertEqual(requests.get(f"{base_url}/api/auth/me", headers={"Authorization": f"Bearer {usr_tok}"}, timeout=5).status_code, 200)
                rev_res = requests.post(
                    f"{base_url}/api/users/{usr_id}/revoke-tokens",
                    headers={"Authorization": f"Bearer {adm_new}"},
                    timeout=5,
                )
                self.assertEqual(rev_res.status_code, 200, rev_res.text)
                self.assertEqual(requests.get(f"{base_url}/api/auth/me", headers={"Authorization": f"Bearer {usr_tok}"}, timeout=5).status_code, 401)
            finally:
                _stop_server(proc)

    def test_cors_strict_origins_and_public_summary(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            db_path = Path(tmpdir) / "cors.db"
            proc, base_url, _, env = _start_server(
                tmpdir,
                db_path,
                extra_env={
                    "FRONTEND_URL": "https://app.filotakip.com,https://panel.filotakip.com/",
                    "RUN_BACKGROUND_TASKS": "0",
                },
            )
            try:
                # 1. Explicit FRONTEND_URL allowed
                ok_cors = requests.options(
                    f"{base_url}/api/public/summary",
                    headers={
                        "Origin": "https://app.filotakip.com",
                        "Access-Control-Request-Method": "GET",
                    },
                    timeout=5,
                )
                self.assertEqual(ok_cors.headers.get("access-control-allow-origin"), "https://app.filotakip.com")

                # 2. Wildcard Vercel spoofing origin MUST be rejected (no ACAO header)
                evil_cors = requests.options(
                    f"{base_url}/api/public/summary",
                    headers={
                        "Origin": "https://filo-takip-evil-attacker.vercel.app",
                        "Access-Control-Request-Method": "GET",
                    },
                    timeout=5,
                )
                self.assertIsNone(evil_cors.headers.get("access-control-allow-origin"))

                # 3. localhost MUST NOT be allowed automatically in production
                local_cors = requests.options(
                    f"{base_url}/api/public/summary",
                    headers={
                        "Origin": "http://localhost:5173",
                        "Access-Control-Request-Method": "GET",
                    },
                    timeout=5,
                )
                self.assertIsNone(local_cors.headers.get("access-control-allow-origin"))

                # 4. /api/public/summary leaks zero fleet counts even when vehicles exist
                subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={**env, "ADMIN_EMAIL": "c@t.com", "ADMIN_PASSWORD": "CorsStrongPassword2026!"},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                tok = requests.post(
                    f"{base_url}/api/auth/login",
                    json={"email": "c@t.com", "password": "CorsStrongPassword2026!"},
                    timeout=5,
                ).json()["access_token"]
                requests.post(
                    f"{base_url}/api/vehicles",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"plate": "27 PUB 01", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                ).raise_for_status()

                pub = requests.get(f"{base_url}/api/public/summary", timeout=5)
                self.assertEqual(pub.status_code, 200)
                self.assertEqual(pub.json(), {"status": "ok", "uptime_pct": 99.9})
            finally:
                _stop_server(proc)


if __name__ == "__main__":
    unittest.main()
