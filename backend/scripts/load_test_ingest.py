"""
100 araç x saniyede 1 paket yük testi (Faz 4 öncesi / sonrası ortalama ve p95 gecikme karşılaştırması).

İzole geçici SQLite veritabanı üzerinde uvicorn başlatır, 100 araç oluşturur ve
belirlenen süre boyunca saniyede 100 paket (araç başına 1 paket/sn) + eşzamanlı
dashboard /health ve /api/vehicles istekleri göndererek gecikme istatistiklerini raporlar.

Kullanım:
    python backend/scripts/load_test_ingest.py --seconds 5 --vehicles 100
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import socket
import statistics
import subprocess
import sys
import tempfile
import time

import requests

BACKEND_DIR = Path(__file__).resolve().parents[1]
JWT_SECRET = "load-test-jwt-secret-key-0123456789abcdef-strong"
DEVICE_KEY = "load-test-device-api-key-0123456789abcdef-strong"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _wait_health(base_url: str, proc: subprocess.Popen, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=2)
            raise RuntimeError(f"uvicorn exited ({proc.returncode})\n{out}\n{err}")
        try:
            if requests.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    raise RuntimeError("Server did not become healthy")


def run_load_test(num_vehicles: int = 100, duration_seconds: int = 5, workers: int = 20) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        db_path = Path(tmpdir) / "load_test.db"
        env = os.environ.copy()
        env.update(
            {
                "APP_ENV": "production",
                "JWT_SECRET_KEY": JWT_SECRET,
                "DEVICE_API_KEY": DEVICE_KEY,
                "ALLOW_LEGACY_SHARED_DEVICE_KEY": "1",
                "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
                "PYTHONPATH": str(BACKEND_DIR),
                "PYTHONIOENCODING": "utf-8",
            }
        )

        # Prepare DB + 100 vehicles directly before starting server for fast setup
        setup_code = f"""
import sys
sys.path.insert(0, r"{BACKEND_DIR}")
from db import SessionLocal, run_migrations
from models import User, Vehicle
from security import hash_password
run_migrations()
db = SessionLocal()
try:
    db.add(User(username="load@test.com", email="load@test.com", full_name="Load", hashed_password=hash_password("LoadTestPassword2026!"), role="admin", is_active=True))
    for i in range(1, {num_vehicles} + 1):
        db.add(Vehicle(plate=f"27 LT {{i:03d}}", brand="Ford", model="Transit", year=2025, status="active", speed_limit=110.0))
    db.commit()
finally:
    db.close()
"""
        subprocess.run([sys.executable, "-c", setup_code], cwd=tmpdir, env=env, check=True)

        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=tmpdir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_health(base_url, proc)

            login_res = requests.post(
                f"{base_url}/api/auth/login",
                json={"email": "load@test.com", "password": "LoadTestPassword2026!"},
                timeout=5,
            )
            login_res.raise_for_status()
            token = login_res.json()["access_token"]
            auth_headers = {"Authorization": f"Bearer {token}"}
            dev_headers = {"X-API-Key": DEVICE_KEY}

            vehicle_ids = [v["id"] for v in requests.get(f"{base_url}/api/vehicles", headers=auth_headers, timeout=5).json()]
            assert len(vehicle_ids) == num_vehicles

            ingest_latencies_ms: list[float] = []
            read_latencies_ms: list[float] = []
            errors = 0

            # Shared session pool per worker
            def send_ping(vid: int, tick: int, ts_iso: str) -> tuple[str, float, bool]:
                lat = 37.060 + (vid % 20) * 0.002 + tick * 0.0001
                lng = 37.370 + (vid // 20) * 0.002 + tick * 0.0001
                payload = [
                    {
                        "vehicle_id": vid,
                        "latitude": lat,
                        "longitude": lng,
                        "speed": 48.0,
                        "heading": 90.0,
                        "ignition": True,
                        "accuracy": 5.0,
                        "is_mock": False,
                        "timestamp": ts_iso,
                    }
                ]
                t0 = time.perf_counter()
                try:
                    r = requests.post(f"{base_url}/api/locations/batch", headers=dev_headers, json=payload, timeout=10)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    return ("ingest", dt_ms, r.status_code == 200)
                except requests.RequestException:
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    return ("ingest", dt_ms, False)

            def poll_dashboard() -> tuple[str, float, bool]:
                t0 = time.perf_counter()
                try:
                    r = requests.get(f"{base_url}/api/vehicles", headers=auth_headers, timeout=10)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    return ("read", dt_ms, r.status_code == 200)
                except requests.RequestException:
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    return ("read", dt_ms, False)

            base_ts = datetime.now(timezone.utc) - timedelta(seconds=duration_seconds + 5)
            wall_start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for tick in range(duration_seconds):
                    tick_start = time.perf_counter()
                    ts_iso = (base_ts + timedelta(seconds=tick)).isoformat().replace("+00:00", "Z")
                    futures = [pool.submit(send_ping, vid, tick, ts_iso) for vid in vehicle_ids]
                    # Also fire 5 concurrent dashboard polls per second to measure event-loop responsiveness
                    for _ in range(5):
                        futures.append(pool.submit(poll_dashboard))

                    for fut in as_completed(futures):
                        kind, dt_ms, ok = fut.result()
                        if not ok:
                            errors += 1
                        elif kind == "ingest":
                            ingest_latencies_ms.append(dt_ms)
                        else:
                            read_latencies_ms.append(dt_ms)

                    elapsed = time.perf_counter() - tick_start
                    if elapsed < 1.0:
                        time.sleep(1.0 - elapsed)

            total_wall = time.perf_counter() - wall_start
            ingest_sorted = sorted(ingest_latencies_ms)
            read_sorted = sorted(read_latencies_ms)
            summary = {
                "vehicles": num_vehicles,
                "seconds": duration_seconds,
                "total_wall_s": round(total_wall, 2),
                "ingest_count": len(ingest_sorted),
                "errors": errors,
                "ingest_avg_ms": round(statistics.mean(ingest_sorted), 2) if ingest_sorted else 0.0,
                "ingest_p50_ms": round(_percentile(ingest_sorted, 50), 2),
                "ingest_p95_ms": round(_percentile(ingest_sorted, 95), 2),
                "ingest_p99_ms": round(_percentile(ingest_sorted, 99), 2),
                "read_count": len(read_sorted),
                "read_avg_ms": round(statistics.mean(read_sorted), 2) if read_sorted else 0.0,
                "read_p95_ms": round(_percentile(read_sorted, 95), 2),
            }
            return summary
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            time.sleep(0.2)


def main() -> None:
    parser = argparse.ArgumentParser(description="100 vehicles x 1 pkt/s telematics load test")
    parser.add_argument("--vehicles", type=int, default=100)
    parser.add_argument("--seconds", type=int, default=5)
    parser.add_argument("--workers", type=int, default=20)
    args = parser.parse_args()

    res = run_load_test(num_vehicles=args.vehicles, duration_seconds=args.seconds, workers=args.workers)
    print("=== LOAD TEST RESULT ===")
    for k, v in res.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
