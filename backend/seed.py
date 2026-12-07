from datetime import date, timedelta
import os
import sys

from db import SessionLocal, run_migrations, utcnow
from models import Organization, Vehicle, Driver, LiveLocation


def is_demo_seed_allowed() -> bool:
    """Demo seed is strictly allowed only when APP_ENV=development and SEED_DEMO=1."""
    app_env = (os.getenv("APP_ENV") or "production").strip().lower()
    seed_demo = (os.getenv("SEED_DEMO") or "").strip()
    return app_env == "development" and seed_demo == "1"


def _default_vehicle_maintenance_profile(idx: int, v_model: str, today: date):
    if idx == 0:
        insp_dt = today + timedelta(days=5)  # < 7 days (Red critical)
        ins_dt = today + timedelta(days=22)  # < 30 days (Yellow warning)
        odo = 84580.0
        next_maint = 85000.0  # 420 km left (Red)
    elif idx == 1:
        insp_dt = today + timedelta(days=140)
        ins_dt = today - timedelta(days=3)  # Expired (Red)
        odo = 98400.0
        next_maint = 100000.0  # 1600 km left (Yellow)
    elif idx == 2:
        insp_dt = today + timedelta(days=19)  # < 30 days (Yellow)
        ins_dt = today + timedelta(days=6)  # < 7 days (Red)
        odo = 115250.0
        next_maint = 115000.0  # Overdue (Red)
    else:
        insp_dt = today + timedelta(days=65 + idx * 20)
        ins_dt = today + timedelta(days=80 + idx * 18)
        odo = float(42000 + idx * 11500)
        next_maint = float(odo + 6500 + (idx % 3) * 2000)

    fuel_rate = 14.5 if v_model == "Kamyon" else (9.2 if v_model in ("Panelvan", "Minibüs") else 8.2)
    return odo, next_maint, fuel_rate, insp_dt, ins_dt


def backfill_vehicle_maintenance_defaults(db):
    """Populates odometer, fuel rate, maintenance KM, and expiry dates for legacy seeded rows."""
    today = date.today()
    vehicles = db.query(Vehicle).order_by(Vehicle.id.asc()).all()
    changed = False
    for idx, v in enumerate(vehicles):
        odo, next_maint, fuel_rate, insp_dt, ins_dt = _default_vehicle_maintenance_profile(
            idx, v.model or "", today
        )
        if v.speed_limit is None:
            v.speed_limit = 90.0 if v.model == "Kamyon" else 110.0
            changed = True
        if v.total_odometer_km is None or v.total_odometer_km == 0.0:
            v.total_odometer_km = odo
            changed = True
        if v.next_maintenance_km is None:
            v.next_maintenance_km = next_maint
            changed = True
        if v.fuel_consumption_per_100km is None:
            v.fuel_consumption_per_100km = fuel_rate
            changed = True
        if v.inspection_expiry_date is None:
            v.inspection_expiry_date = v.inspection_date or insp_dt
            v.inspection_date = v.inspection_expiry_date
            changed = True
        if v.insurance_expiry_date is None:
            v.insurance_expiry_date = v.insurance_date or ins_dt
            v.insurance_date = v.insurance_expiry_date
            changed = True
    if changed:
        db.commit()


def seed_data():
    if not is_demo_seed_allowed():
        raise RuntimeError(
            "Demo seed devre dışı. Yalnızca APP_ENV=development ve SEED_DEMO=1 iken çalıştırılabilir."
        )

    run_migrations()
    db = SessionLocal()
    try:
        if db.query(Vehicle).first():
            backfill_vehicle_maintenance_defaults(db)
            print("Database already seeded.")
            return

        org = db.query(Organization).filter(Organization.slug == "default").first()
        if not org:
            org = Organization(name="Varsayılan Organizasyon", slug="default", is_active=True)
            db.add(org)
            db.commit()
            db.refresh(org)

        print("Seeding database...")

        vehicle_types = [
            ("Ford Transit", "Minibüs", 2023),
            ("Mercedes Sprinter", "Panelvan", 2022),
            ("Renault Master", "Kurye", 2024),
            ("Fiat Ducato", "Panelvan", 2021),
            ("Ford Cargo", "Kamyon", 2020),
            ("Isuzu NPR", "Kamyon", 2022),
            ("Volkswagen Crafter", "Minibüs", 2023),
            ("Peugeot Boxer", "Panelvan", 2021),
            ("Citroen Jumper", "Panelvan", 2022),
            ("Ford Transit Custom", "Van", 2024)
        ]

        driver_names = [
            "Ahmet Yılmaz", "Mehmet Demir", "Ali Kaya", "Mustafa Çelik", "Can Şahin",
            "Murat Arslan", "Hasan Koç", "Hüseyin Kurt", "Emre Aydın", "Burak Özkan"
        ]

        statuses = ["active", "active", "idle", "active", "alarm", "offline", "active", "idle", "active", "alarm"]
        today = date.today()

        for i in range(10):
            plate_num = 27 + (i // 5)
            plate_letters = ["ABC", "XYZ", "KLT", "MNG", "PRT"][i % 5]
            plate = f"{plate_num} {plate_letters} {100 + i}"

            v_brand, v_model, v_year = vehicle_types[i]
            status = statuses[i]
            odo, next_maint, fuel_rate, insp_dt, ins_dt = _default_vehicle_maintenance_profile(
                i, v_model, today
            )

            vehicle = Vehicle(
                organization_id=org.id,
                plate=plate,
                brand=v_brand,
                model=v_model,
                year=v_year,
                status=status,
                speed_limit=90.0 if v_model == "Kamyon" else 110.0,
                total_odometer_km=odo,
                next_maintenance_km=next_maint,
                fuel_consumption_per_100km=fuel_rate,
                inspection_date=insp_dt,
                insurance_date=ins_dt,
                inspection_expiry_date=insp_dt,
                insurance_expiry_date=ins_dt,
            )
            db.add(vehicle)
            db.commit()
            db.refresh(vehicle)

            driver = Driver(
                organization_id=org.id,
                full_name=driver_names[i],
                phone=f"0532 555 {10 + i:02d} {20 + i:02d}",
                license_no=f"TR-{27000 + i}",
                vehicle_id=vehicle.id
            )
            db.add(driver)

            lat_offset = (i - 5) * 0.008
            lng_offset = (i % 3 - 1) * 0.01

            speed = 45.0 if status == "active" else (0.0 if status in ["offline", "alarm"] else 5.2)
            ignition = False if status == "offline" else True

            now = utcnow()
            loc = LiveLocation(
                vehicle_id=vehicle.id,
                latitude=37.0662 + lat_offset,
                longitude=37.3833 + lng_offset,
                speed=speed,
                heading=float(i * 36),
                ignition=ignition,
                accuracy=5.0,
                is_mock=False,
                device_time=now,
                last_seen_at=now,
                ignition_changed_at=now,
                last_updated=now,
            )
            db.add(loc)

        db.commit()
        print("Database seeding completed successfully.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    try:
        seed_data()
    except RuntimeError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        sys.exit(1)
