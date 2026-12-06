import json
from db import SessionLocal, init_db
from models import User, Vehicle, Driver, LiveLocation, Geofence


def seed_data():
    init_db()
    db = SessionLocal()
    try:
        if db.query(Vehicle).first():
            print("Database already seeded.")
            return

        print("Seeding database...")

        if not db.query(User).first():
            admin = User(username="admin", hashed_password="admin_hashed_pw", role="admin")
            manager = User(username="yonetici", hashed_password="manager_hashed_pw", role="fleet_manager")
            viewer = User(username="izleyici", hashed_password="viewer_hashed_pw", role="viewer")
            db.add_all([admin, manager, viewer])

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

        for i in range(10):
            plate_num = 27 + (i // 5)
            plate_letters = ["ABC", "XYZ", "KLT", "MNG", "PRT"][i % 5]
            plate = f"{plate_num} {plate_letters} {100 + i}"

            v_brand, v_model, v_year = vehicle_types[i]
            status = statuses[i]

            vehicle = Vehicle(
                plate=plate,
                brand=v_brand,
                model=v_model,
                year=v_year,
                status=status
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
