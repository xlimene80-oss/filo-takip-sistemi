from datetime import date, timedelta
from db import SessionLocal, init_db
from models import User, Vehicle, Driver, LiveLocation, Geofence
from security import hash_password

DEFAULT_LEGACY_GEOFENCE_NAMES = (
    "Şehitkamil Depo Bölgesi",
    "Organize Sanayi Bölgesi (OSB)",
)


def remove_default_seed_geofences(db):
    """Removes legacy default depot geofences so vehicles roam freely on the live map."""
    deleted = (
        db.query(Geofence)
        .filter(Geofence.name.in_(DEFAULT_LEGACY_GEOFENCE_NAMES))
        .delete(synchronize_session=False)
    )
    if deleted:
        db.commit()


def ensure_default_users(db):
    """Ensures the default SaaS admin & viewer accounts exist even on pre-seeded databases."""
    admin = db.query(User).filter(User.email == "admin@filotakip.com").first()
    if not admin:
        legacy_admin = db.query(User).filter(User.username == "admin").first()
        if legacy_admin:
            legacy_admin.email = "admin@filotakip.com"
            legacy_admin.full_name = "Sistem Yöneticisi"
            legacy_admin.hashed_password = hash_password("Admin123!")
            legacy_admin.role = "admin"
            legacy_admin.is_active = True
        else:
            db.add(
                User(
                    username="admin",
                    email="admin@filotakip.com",
                    full_name="Sistem Yöneticisi",
                    hashed_password=hash_password("Admin123!"),
                    role="admin",
                    is_active=True,
                )
            )

    viewer = db.query(User).filter(User.email == "izleyici@filotakip.com").first()
    if not viewer:
        legacy_viewer = db.query(User).filter(User.username == "izleyici").first()
        if legacy_viewer:
            legacy_viewer.email = "izleyici@filotakip.com"
            legacy_viewer.full_name = "Operasyon İzleyici"
            legacy_viewer.hashed_password = hash_password("Viewer123!")
            legacy_viewer.role = "viewer"
            legacy_viewer.is_active = True
        else:
            db.add(
                User(
                    username="izleyici",
                    email="izleyici@filotakip.com",
                    full_name="Operasyon İzleyici",
                    hashed_password=hash_password("Viewer123!"),
                    role="viewer",
                    is_active=True,
                )
            )
    db.commit()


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
    init_db()
    db = SessionLocal()
    try:
        ensure_default_users(db)
        remove_default_seed_geofences(db)

        if db.query(Vehicle).first():
            backfill_vehicle_maintenance_defaults(db)
            print("Database already seeded.")
            return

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

            loc = LiveLocation(
                vehicle_id=vehicle.id,
                latitude=37.0662 + lat_offset,
                longitude=37.3833 + lng_offset,
                speed=speed,
                heading=float(i * 36),
                ignition=ignition,
                accuracy=5.0,
                is_mock=False,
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
    seed_data()
