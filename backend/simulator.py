import time
import random
import math
import sys
from db import SessionLocal, utcnow
from models import Vehicle, LiveLocation, HistoryRoute
from security import is_production

GAZIANTEP_CENTER_LAT = 37.0662
GAZIANTEP_CENTER_LNG = 37.3833

# Main roads/areas in Gaziantep for more realistic simulation
ROADS = [
    {"name": "Şehitkamil Ana Cadde", "lat": 37.0750, "lng": 37.3850, "heading": 90},
    {"name": "Şahinbey Bulvarı", "lat": 37.0500, "lng": 37.3700, "heading": 45},
    {"name": "Gaziantep OSB Ana Yolu", "lat": 37.1300, "lng": 37.5000, "heading": 0},
    {"name": "İnönü Caddesi", "lat": 37.0600, "lng": 37.3800, "heading": 135},
    {"name": "Silifke Yolu", "lat": 37.0800, "lng": 37.4200, "heading": 180},
]

def calculate_new_position(lat, lng, speed_kmh, heading_deg, dt_seconds):
    R = 6371000  # Earth radius in meters
    distance_m = speed_kmh * 1000 / 3600 * dt_seconds
    heading_rad = math.radians(heading_deg)

    new_lat = lat + (distance_m / R) * math.cos(heading_rad) * (180 / math.pi)
    new_lng = lng + (distance_m / R) * math.sin(heading_rad) * (180 / math.pi) / math.cos(math.radians(lat))

    return new_lat, new_lng

def simulate_vehicle_state(vehicle, loc, dt_seconds, mode="normal"):
    if not vehicle or not loc:
        return

    # 1. SAHTE GPS (Mock Location Violation) Test Modu
    if mode == "fake_gps" and vehicle.id == 1:
        loc.is_mock = True
        vehicle.status = "alarm"
        return

    # 2. GPS DRIFT / GÜRÜLTÜ Test Modu (Araç dururken hayalet koordinatlar)
    if mode == "drift" and vehicle.id == 2:
        loc.speed = random.uniform(0.1, 1.5)
        # Çok küçük rastgele sapma (drift)
        loc.latitude += random.uniform(-0.00005, 0.00005)
        loc.longitude += random.uniform(-0.00005, 0.00005)
        loc.accuracy = random.uniform(5.0, 45.0) # Zaman zaman 30m üzeri yüksek gürültü
        return

    # 3. TÜNEL / OFFLINE (Kör Nokta) Test Modu (Sinyal kesintisi)
    if mode == "tunnel" and vehicle.id == 3:
        # Son güncellemesini yapma, durdur. 2 dk sonra backend heartbeat bunu alarm yapacak
        return

    # Normal Simülasyon
    loc.is_mock = False
    loc.accuracy = random.uniform(3.0, 12.0)
    status = vehicle.status

    if status == "stopped":
        loc.ignition = False
        loc.speed = 0
        return

    if status == "alarm":
        loc.ignition = True
        loc.speed = random.uniform(0, 5)
        loc.heading = (loc.heading + random.uniform(-10, 10)) % 360
        return

    if status == "idle":
        loc.ignition = True
        if random.random() < 0.1:
            loc.speed = random.uniform(0, 8)
        else:
            loc.speed = 0
        return

    # status == "active"
    loc.ignition = True

    if random.random() < 0.05:
        road = random.choice(ROADS)
        target_lat, target_lng = road["lat"], road["lng"]
        dlat = target_lat - loc.latitude
        dlng = target_lng - loc.longitude
        loc.heading = (math.degrees(math.atan2(dlng, dlat)) + 360) % 360

    speed_change = random.uniform(-2, 2)
    loc.speed = max(20, min(80, loc.speed + speed_change))

    new_lat, new_lng = calculate_new_position(loc.latitude, loc.longitude, loc.speed, loc.heading, dt_seconds)

    new_lat = max(36.95, min(37.25, new_lat))
    new_lng = max(37.20, min(37.65, new_lng))

    loc.latitude = new_lat
    loc.longitude = new_lng

    history = HistoryRoute(
        vehicle_id=vehicle.id,
        latitude=loc.latitude,
        longitude=loc.longitude,
        speed=loc.speed
    )
    return history

def run_simulator():
    if is_production():
        raise RuntimeError(
            "GPS simülatörü production ortamında devre dışıdır (yalnızca APP_ENV=development)."
        )
    print("Starting Advanced GPS Simulator (with Fake GPS, Drift & Tunnel test modes)...")
    db = SessionLocal()
    try:
        vehicles = db.query(Vehicle).all()
        print(f"Simulating {len(vehicles)} vehicles...")

        step = 0
        while True:
            start_time = time.time()
            history_entries = []
            step += 1

            # Dönüşümlü test modları
            mode = "normal"
            if step % 20 < 5:
                mode = "fake_gps"
            elif step % 20 < 10:
                mode = "drift"

            for vehicle in vehicles:
                loc = db.query(LiveLocation).filter(LiveLocation.vehicle_id == vehicle.id).first()
                if not loc:
                    continue

                history = simulate_vehicle_state(vehicle, loc, 2.0, mode=mode)
                if history:
                    history_entries.append(history)

                now = utcnow()
                loc.device_time = now
                loc.last_seen_at = now
                loc.last_updated = now

            if history_entries:
                db.add_all(history_entries)

            db.commit()

            elapsed = time.time() - start_time
            sleep_time = max(0, 2.0 - elapsed)
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        print("\nSimulator stopped.")
    except Exception as e:
        print(f"Simulator error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        db.close()

if __name__ == "__main__":
    try:
        run_simulator()
    except RuntimeError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        sys.exit(1)
