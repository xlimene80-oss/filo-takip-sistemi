import json
from datetime import date, timedelta
from db import SessionLocal, init_db
from models import User, Vehicle, Driver, LiveLocation, Geofence
from security import hash_password


def ensure_default_users(db):
    """Ensures the default SaaS admin & viewer accounts exist even on pre-seeded databases."""
    admin = db.query(User).filter(User.email == "admin@filotakip.com").first()
    if not admin:
        # Upgrade legacy username="admin" row if present without email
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


def backfill_vehicle_maintenance_defaults(db):
    """Populates sensible default speed limits & sample inspection/insurance dates for legacy seeded rows."""
    today = date.today()
    vehicles = db.query(Vehicle).order_by(Vehicle.id.asc()).all()
    changed = False
    for idx, v in enumerate(vehicles):
        if v.speed_limit is None:
            v.speed_limit = 110.0
            changed = True
        if v.inspection_date is None and v.insurance_date is None and v.next_maintenance_km is None:
            # Give realistic varied schedules including 1 expired & 2 expiring within 30 days
            if idx == 0:
                v.inspection_date = today + timedelta(days=12)
                v.insurance_date = today + timedelta(days=95)
            elif idx == 1:
                v.inspection_date = today + timedelta(days=140)
                v.insurance_date = today - timedelta(days=4)
            elif idx == 2:
                v.inspection_date = today + timedelta(days=24)
                v.insurance_date = today + timedelta(days=18)
            else:
                v.inspection_date = today + timedelta(days=90 + idx * 25)
                v.insurance_date = today + timedelta(days=110 + idx * 20)
            v.next_maintenance_km = 85000 + idx * 15000
            changed = True
    if changed:
        db.commit()


def seed_data():
    init_db()
    db = SessionLocal()
    try:
        ensure_default_users(db)

        if db.query(Vehicle).first():
            backfill_vehicle_maintenance_defaults(db)
            print("Database already seeded.")
            return

        print("Seeding database...")

        if not db.query(Geofence).first():
            gf1 = Geofence(
                name="Şehitkamil Depo Bölgesi",
                coordinates=json.dumps([
                    [37.0700, 37.3800],
                    [37.0850, 37.3800],
                    [37.0850, 37.4000],
                    [37.0700, 37.4000]
                ]),
                is_active=True
            )
            gf2 = Geofence(
                name="Organize Sanayi Bölgesi (OSB)",
                coordinates=json.dumps([
                    [37.1200, 37.4800],
                    [37.1400, 37.4800],
                    [37.1400, 37.5200],
                    [37.1200, 37.5200]
                ]),
                is_active=True
            )
            db.add_all([gf1, gf2])
            db.commit()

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

            if i == 0:
                insp_dt = today + timedelta(days=12)
                ins_dt = today + timedelta(days=95)
            elif i == 1:
                insp_dt = today + timedelta(days=140)
                ins_dt = today - timedelta(days=4)
            elif i == 2:
                insp_dt = today + timedelta(days=24)
                ins_dt = today + timedelta(days=18)
            else:
                insp_dt = today + timedelta(days=90 + i * 25)
                ins_dt = today + timedelta(days=110 + i * 20)

            vehicle = Vehicle(
                plate=plate,
                brand=v_brand,
                model=v_model,
                year=v_year,
                status=status,
                speed_limit=90.0 if v_model == "Kamyon" else 110.0,
                inspection_date=insp_dt,
                insurance_date=ins_dt,
                next_maintenance_km=85000 + i * 15000,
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
