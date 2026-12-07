import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import requests

BACKEND_DIR = Path(__file__).resolve().parents[1]
VALID_JWT_SECRET = "prod-jwt-secret-key-0123456789abcdef-strong"
VALID_DEVICE_KEY = "prod-device-api-key-0123456789abcdef-strong"


def _clean_env(extra: dict) -> dict:
    """Builds a clean subprocess environment with PYTHONPATH pointing to backend/."""
    env = os.environ.copy()
    for key in (
        "APP_ENV",
        "JWT_SECRET_KEY",
        "DEVICE_API_KEY",
        "DATABASE_URL",
        "SEED_DEMO",
        "ADMIN_EMAIL",
        "ADMIN_PASSWORD",
        "ADMIN_FULL_NAME",
    ):
        env.pop(key, None)
    env["PYTHONPATH"] = str(BACKEND_DIR)
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            stdout, stderr = proc.communicate(timeout=2)
            raise AssertionError(
                f"Uvicorn exited prematurely (code={proc.returncode}).\n"
                f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}"
            )
        try:
            r = requests.get(f"{base_url}/health", timeout=1.0)
            if r.status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    raise AssertionError(f"Server at {base_url} did not become healthy within {timeout}s")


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


class TestPhase1Security(unittest.TestCase):
    def test_production_fails_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = subprocess.run(
                [sys.executable, "-c", "import main"],
                cwd=tmpdir,
                env=_clean_env({"APP_ENV": "production"}),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("JWT_SECRET_KEY", res.stderr)
            self.assertIn("DEVICE_API_KEY", res.stderr)

    def test_default_env_is_production_and_fails_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = subprocess.run(
                [sys.executable, "-c", "import main"],
                cwd=tmpdir,
                env=_clean_env({}),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("JWT_SECRET_KEY", res.stderr)
            self.assertIn("DEVICE_API_KEY", res.stderr)

    def test_production_fails_with_short_secrets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = subprocess.run(
                [sys.executable, "-c", "import main"],
                cwd=tmpdir,
                env=_clean_env(
                    {
                        "APP_ENV": "production",
                        "JWT_SECRET_KEY": "a" * 31,
                        "DEVICE_API_KEY": "b" * 31,
                    }
                ),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("32", res.stderr)
            self.assertIn("JWT_SECRET_KEY", res.stderr)
            self.assertIn("DEVICE_API_KEY", res.stderr)

    def test_development_warns_and_generates_ephemeral_secrets(self):
        code = (
            "import security; "
            "assert len(security.JWT_SECRET_KEY) >= 32; "
            "assert len(security.DEVICE_API_KEY) >= 32; "
            "tok = security.create_access_token({'sub': '1', 'role': 'admin'}); "
            "assert security.decode_access_token(tok)['sub'] == '1'; "
            "assert security.verify_device_api_key(security.DEVICE_API_KEY); "
            "print(security.JWT_SECRET_KEY)"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            res1 = subprocess.run(
                [sys.executable, "-c", code],
                cwd=tmpdir,
                env=_clean_env({"APP_ENV": "development"}),
                capture_output=True,
                text=True,
            )
            res2 = subprocess.run(
                [sys.executable, "-c", code],
                cwd=tmpdir,
                env=_clean_env({"APP_ENV": "development"}),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res1.returncode, 0, res1.stderr)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertIn("UYARI", res1.stderr)
            self.assertNotEqual(res1.stdout.strip(), res2.stdout.strip())

    def test_seed_blocked_unless_dev_and_seed_demo_1(self):
        cases = [
            {"APP_ENV": "production", "JWT_SECRET_KEY": VALID_JWT_SECRET, "DEVICE_API_KEY": VALID_DEVICE_KEY},
            {"APP_ENV": "production", "SEED_DEMO": "1", "JWT_SECRET_KEY": VALID_JWT_SECRET, "DEVICE_API_KEY": VALID_DEVICE_KEY},
            {"APP_ENV": "development"},
            {"APP_ENV": "development", "SEED_DEMO": "0"},
        ]
        for extra in cases:
            with self.subTest(env=extra), tempfile.TemporaryDirectory() as tmpdir:
                res = subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "seed.py")],
                    cwd=tmpdir,
                    env=_clean_env(extra),
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(res.returncode, 0)
                self.assertFalse((Path(tmpdir) / "fleet.db").exists())

    def test_seed_runs_in_dev_with_seed_demo_1_and_creates_no_users(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "seed.py")],
                cwd=tmpdir,
                env=_clean_env({"APP_ENV": "development", "SEED_DEMO": "1"}),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            conn = sqlite3.connect(Path(tmpdir) / "fleet.db")
            try:
                user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                vehicle_count = conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(user_count, 0)
            self.assertEqual(vehicle_count, 10)

    def test_create_admin_validation_and_idempotency(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_env = {
                "APP_ENV": "production",
                "JWT_SECRET_KEY": VALID_JWT_SECRET,
                "DEVICE_API_KEY": VALID_DEVICE_KEY,
            }

            # Missing email/password
            res_missing = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                cwd=tmpdir,
                env=_clean_env(base_env),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res_missing.returncode, 0)

            # Password shorter than 12 chars
            res_short = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                cwd=tmpdir,
                env=_clean_env(
                    {
                        **base_env,
                        "ADMIN_EMAIL": "boss@filotakip.com",
                        "ADMIN_PASSWORD": "Short12345!",  # 11 chars
                    }
                ),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res_short.returncode, 0)
            self.assertIn("12", res_short.stderr)

            # Valid admin creation
            res_ok = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                cwd=tmpdir,
                env=_clean_env(
                    {
                        **base_env,
                        "ADMIN_EMAIL": "Boss@FiloTakip.com",
                        "ADMIN_PASSWORD": "VeryStrongPassword123!",
                        "ADMIN_FULL_NAME": "İlk Yönetici",
                    }
                ),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
            self.assertNotIn("VeryStrongPassword123!", res_ok.stdout)
            self.assertNotIn("VeryStrongPassword123!", res_ok.stderr)

            conn = sqlite3.connect(Path(tmpdir) / "fleet.db")
            try:
                row_before = conn.execute(
                    "SELECT email, full_name, hashed_password, role, is_active FROM users"
                ).fetchall()
            finally:
                conn.close()
            self.assertEqual(len(row_before), 1)
            self.assertEqual(row_before[0][0], "boss@filotakip.com")
            self.assertEqual(row_before[0][1], "İlk Yönetici")
            self.assertEqual(row_before[0][3], "admin")
            self.assertEqual(row_before[0][4], 1)

            # Second run with same email must NOT modify the existing user
            res_repeat = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                cwd=tmpdir,
                env=_clean_env(
                    {
                        **base_env,
                        "ADMIN_EMAIL": "boss@filotakip.com",
                        "ADMIN_PASSWORD": "AnotherVeryStrongPassword999!",
                        "ADMIN_FULL_NAME": "Değişmemeli",
                    }
                ),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_repeat.returncode, 0, res_repeat.stderr)

            conn = sqlite3.connect(Path(tmpdir) / "fleet.db")
            try:
                row_after = conn.execute(
                    "SELECT email, full_name, hashed_password, role, is_active FROM users"
                ).fetchall()
            finally:
                conn.close()
            self.assertEqual(row_before, row_after)

    def test_production_server_e2e(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            prod_env = _clean_env(
                {
                    "APP_ENV": "production",
                    "JWT_SECRET_KEY": VALID_JWT_SECRET,
                    "DEVICE_API_KEY": VALID_DEVICE_KEY,
                }
            )
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=tmpdir,
                env=prod_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                _wait_for_health(base_url, proc)

                # 1. No auto-created users or vehicles on startup; /api/public/summary leaks no fleet counts
                summary = requests.get(f"{base_url}/api/public/summary", timeout=5)
                self.assertEqual(summary.status_code, 200)
                self.assertEqual(summary.json(), {"status": "ok", "uptime_pct": 99.9})

                conn = sqlite3.connect(Path(tmpdir) / "fleet.db")
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0], 0)
                finally:
                    conn.close()

                # 2. Docs & OpenAPI disabled in production
                for doc_path in ("/docs", "/redoc", "/openapi.json"):
                    r = requests.get(f"{base_url}{doc_path}", timeout=5)
                    self.assertEqual(r.status_code, 404, f"{doc_path} must be disabled in production")

                # 3. Create initial admin and login
                create_res = subprocess.run(
                    [sys.executable, str(BACKEND_DIR / "create_admin.py")],
                    cwd=tmpdir,
                    env={
                        **prod_env,
                        "ADMIN_EMAIL": "ops@filotakip.com",
                        "ADMIN_PASSWORD": "SuperSecureAdminPassword2026!",
                    },
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(create_res.returncode, 0, create_res.stderr)

                login_res = requests.post(
                    f"{base_url}/api/auth/login",
                    json={
                        "email": "ops@filotakip.com",
                        "password": "SuperSecureAdminPassword2026!",
                    },
                    timeout=5,
                )
                self.assertEqual(login_res.status_code, 200, login_res.text)
                body = login_res.json()
                self.assertIn("access_token", body)
                self.assertEqual(body["user"]["role"], "admin")
                headers = {"Authorization": f"Bearer {body['access_token']}"}

                # 4. Existing API endpoints still work
                me_res = requests.get(f"{base_url}/api/auth/me", headers=headers, timeout=5)
                self.assertEqual(me_res.status_code, 200)
                self.assertEqual(me_res.json()["email"], "ops@filotakip.com")

                veh_res = requests.get(f"{base_url}/api/vehicles", headers=headers, timeout=5)
                self.assertEqual(veh_res.status_code, 200)
                self.assertEqual(veh_res.json(), [])

                # 5. Simulation endpoints disabled in production (403)
                sim_status = requests.get(f"{base_url}/api/simulation/status", headers=headers, timeout=5)
                self.assertEqual(sim_status.status_code, 403)

                sim_toggle = requests.post(
                    f"{base_url}/api/simulation/toggle",
                    headers=headers,
                    json={"enabled": True},
                    timeout=5,
                )
                self.assertEqual(sim_toggle.status_code, 403)

                # 6. Device API key rejects hardcoded default and legacy shared key by default,
                #    and accepts per-vehicle issued device keys
                bad_dev = requests.get(
                    f"{base_url}/api/device/vehicles",
                    headers={"X-API-Key": "filo-device-key-2026"},
                    timeout=5,
                )
                self.assertEqual(bad_dev.status_code, 401)

                legacy_dev = requests.get(
                    f"{base_url}/api/device/vehicles",
                    headers={"X-API-Key": VALID_DEVICE_KEY},
                    timeout=5,
                )
                self.assertEqual(legacy_dev.status_code, 401)

                v_create = requests.post(
                    f"{base_url}/api/vehicles",
                    headers=headers,
                    json={"plate": "27 SEC 001", "brand": "Ford", "model": "Transit", "year": 2025},
                    timeout=5,
                )
                self.assertEqual(v_create.status_code, 201, v_create.text)
                vid = v_create.json()["id"]
                key_res = requests.post(
                    f"{base_url}/api/vehicles/{vid}/device-key",
                    headers=headers,
                    timeout=5,
                )
                self.assertEqual(key_res.status_code, 201, key_res.text)
                dev_key = key_res.json()["api_key"]

                good_dev = requests.get(
                    f"{base_url}/api/device/vehicles",
                    headers={"X-API-Key": dev_key},
                    timeout=5,
                )
                self.assertEqual(good_dev.status_code, 200)
                self.assertEqual(len(good_dev.json()), 1)
                self.assertEqual(good_dev.json()[0]["id"], vid)
            finally:
                _stop_server(proc)

    def test_development_server_docs_enabled_and_no_auto_seed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
            port = _free_port()
            base_url = f"http://127.0.0.1:{port}"
            dev_env = _clean_env({"APP_ENV": "development"})
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=tmpdir,
                env=dev_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                _wait_for_health(base_url, proc)

                for doc_path in ("/docs", "/redoc", "/openapi.json"):
                    r = requests.get(f"{base_url}{doc_path}", timeout=5)
                    self.assertEqual(r.status_code, 200, f"{doc_path} must be enabled in development")

                conn = sqlite3.connect(Path(tmpdir) / "fleet.db")
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0], 0)
                finally:
                    conn.close()
            finally:
                _stop_server(proc)

    def test_simulator_blocked_in_production(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = subprocess.run(
                [sys.executable, str(BACKEND_DIR / "simulator.py")],
                cwd=tmpdir,
                env=_clean_env(
                    {
                        "APP_ENV": "production",
                        "JWT_SECRET_KEY": VALID_JWT_SECRET,
                        "DEVICE_API_KEY": VALID_DEVICE_KEY,
                    }
                ),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("production", res.stderr.lower())

    def test_database_py_removed_and_no_hardcoded_secrets_in_backend(self):
        self.assertFalse((BACKEND_DIR / "database.py").exists())
        forbidden = (
            "Admin123!",
            "Viewer123!",
            "filo-takip-saas-jwt-secret",
            "filo-device-key-2026",
        )
        for py_file in BACKEND_DIR.glob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            for secret in forbidden:
                self.assertNotIn(secret, content, f"Found hardcoded secret {secret!r} in {py_file.name}")


if __name__ == "__main__":
    unittest.main()
