from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from pydantic import BaseModel
import json
import os
import asyncio
from datetime import datetime, timedelta
from typing import List, Dict, Optional

from shapely.geometry import Point, shape
from db import SessionLocal, engine
from models import Vehicle, LiveLocation, Driver, Geofence, User, HistoryRoute
from seed import seed_data
import models

models.Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    models.Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(Vehicle).count() == 0:
            seed_data()
    finally:
        db.close()
    heartbeat_task = asyncio.create_task(monitor_heartbeats())
    try:
        yield
    finally:
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Filo Takip Sistemi API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:3000",
        "http://127.0.0.1:5173",
        "https://vercel.app",
    ],
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class LocationUpdate(BaseModel):
    vehicle_id: int
    latitude: float
    longitude: float
    speed: float
    heading: float
    ignition: bool
    accuracy: float
    is_mock: bool = False
    timestamp: Optional[str] = None

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except:
                pass

manager = ConnectionManager()

def get_fleet_data_sync(db: Session):
    vehicles = db.query(Vehicle).all()
    result = []
    for v in vehicles:
        loc = db.query(LiveLocation).filter(LiveLocation.vehicle_id == v.id).first()
        driver = db.query(Driver).filter(Driver.vehicle_id == v.id).first()
        result.append({
            "id": v.id,
            "plate": v.plate,
            "brand": v.brand,
            "model": v.model,
            "year": v.year,
            "status": v.status,
            "latitude": loc.latitude if loc else None,
            "longitude": loc.longitude if loc else None,
            "speed": loc.speed if (loc and loc.speed is not None) else 0.0,
            "heading": loc.heading if (loc and loc.heading is not None) else 0.0,
            "ignition": loc.ignition if loc else False,
            "accuracy": loc.accuracy if (loc and loc.accuracy is not None) else 0.0,
            "is_mock": loc.is_mock if loc else False,
            "last_updated": loc.last_updated.isoformat() if (loc and loc.last_updated) else None,
            "driver": driver.full_name if driver else None
        })
    return result

def get_geofences_sync(db: Session):
    geofences = db.query(Geofence).filter(Geofence.is_active == True).all()
    result = []
    for g in geofences:
        result.append({
            "id": g.id,
            "name": g.name,
            "coordinates": json.loads(g.coordinates)
        })
    return result

@app.websocket("/ws/tracking")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            db = SessionLocal()
            try:
                fleet_data = get_fleet_data_sync(db)
                geofences = get_geofences_sync(db)
            finally:
                db.close()

            await websocket.send_json({
                "type": "fleet_update",
                "timestamp": datetime.utcnow().isoformat(),
                "vehicles": fleet_data,
                "geofences": geofences
            })
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        print(f"WebSocket error: {e}")
        manager.disconnect(websocket)

@app.post("/api/locations/batch")
async def receive_location_batch(updates: List[LocationUpdate], db: Session = Depends(get_db)):
    # Önce aktif geofenceleri yükle
    geofences = db.query(Geofence).filter(Geofence.is_active == True).all()
    geofence_data = []
    for g in geofences:
        coords = json.loads(g.coordinates)
        # Shapely Polygon oluştur: coordinates [lng, lat] formatı olacaktı
        polygon_coords = [(c[1], c[0]) for c in coords]  # (lat, lng) -> (y, x)
        polygon = shape({'type': 'Polygon', 'coordinates': [polygon_coords]})
        geofence_data.append({"id": g.id, "name": g.name, "polygon": polygon})

    for update in updates:
        # GPS Gürültü Filtreleme (Accuracy > 30m ise reddet)
        if update.accuracy > 30:
            continue

        vehicle = db.query(Vehicle).filter(Vehicle.id == update.vehicle_id).first()
        if not vehicle:
            continue

        current_loc = db.query(LiveLocation).filter(LiveLocation.vehicle_id == update.vehicle_id).first()

        # Sahte Konum (Mock GPS) Kontrolü
        if update.is_mock:
            vehicle.status = "alarm"
            # Geofence ihlali olarak alarm kaydet
            db.commit()
            # WebSocket üzerinden anlık alarm gönder
            await manager.broadcast({
                "type": "ALARM",
                "level": "CRITICAL",
                "title": "Sahte Konum (Fake GPS) İhlali",
                "vehicle_id": vehicle.id,
                "plate": vehicle.plate,
                "message": "Cihazdan mock location tespit edildi - güvenlik ihlali!"
            })
            db.commit()
            continue

        # GEOFENCE KONTROLÜ: Koordinat poligonunda mı?
        point = Point(update.longitude, update.latitude)  # (x, y) = (lng, lat)
        geofence_violation = False
        geofence_enter = None
        geofence_exit = None

        for gf in geofence_data:
            if gf["polygon"].contains(point):
                # Araç poligon içinde - giriş/çıkış kontrolü
                if current_loc:
                    # Önceki konumda dışarıysa = giriş
                    prev_point = Point(current_loc.longitude, current_loc.latitude)
                    if not gf["polygon"].contains(prev_point):
                        geofence_enter = gf["name"]
                else:
                    # İlk kayıt ve içinde
                    geofence_enter = gf["name"]

                # Standing: araç girdi (status'u aktif yap)
                if vehicle.status != "active":
                    vehicle.status = "active"

                geofence_violation = True
                break  # En az bir geofence içinde

        # Eğer geofenceden çıktıysa (önce içindeydı, şimdi dışarıda)
        if current_loc and not geofence_violation:
            point_prev = Point(current_loc.longitude, current_loc.latitude)
            for gf in geofence_data:
                if gf["polygon"].contains(point_prev) and not gf["polygon"].contains(point):
                    # Poligondan çıktı - çıkış kaydı
                    geofence_exit = gf["name"]
                    # Status'u uyarı / alarm yapabiliriz, veya aktif kalabilir
                    # Burada sadece log/notification yapıyoruz

        # Drift Filtreleme (Durağan haldeyken küçük sapmaları engelle)
        if current_loc and update.speed < 3:
            # Yaklaşık 0.00015 derece ~ 15 metre
            lat_diff = abs(current_loc.latitude - update.latitude)
            lng_diff = abs(current_loc.longitude - update.longitude)
            if lat_diff < 0.00015 and lng_diff < 0.00015:
                # Drift olduğu için konumu güncellemeyi atla, sadece zaman güncelle
                current_loc.last_updated = datetime.utcnow()
                db.commit()
                continue

        if current_loc:
            current_loc.latitude = update.latitude
            current_loc.longitude = update.longitude
            current_loc.speed = update.speed
            current_loc.heading = update.heading
            current_loc.ignition = update.ignition
            current_loc.accuracy = update.accuracy
            current_loc.is_mock = update.is_mock
            current_loc.last_updated = datetime.utcnow()
        else:
            new_loc = LiveLocation(
                vehicle_id=update.vehicle_id,
                latitude=update.latitude,
                longitude=update.longitude,
                speed=update.speed,
                heading=update.heading,
                ignition=update.ignition,
                accuracy=update.accuracy,
                is_mock=update.is_mock
            )
            db.add(new_loc)

        # Geçmiş rotaya kaydet
        history = HistoryRoute(
            vehicle_id=update.vehicle_id,
            latitude=update.latitude,
            longitude=update.longitude,
            speed=update.speed,
            recorded_at=datetime.fromisoformat(update.timestamp) if update.timestamp else datetime.utcnow()
        )
        db.add(history)

        # Durum güncelleme
        if not update.is_mock:
            if update.speed > 5:
                vehicle.status = "active"
            elif update.speed > 0:
                vehicle.status = "idle"
            else:
                vehicle.status = "stopped"

        # Geofence ihlali tespitinde uyarı gönder (her konum güncellemesinde değil, sadece ihalede)
        if geofence_violation or geofence_enter or geofence_exit:
            alert_type = "GEOFENCE_ENTER" if geofence_enter else ("GEOFENCE_EXIT" if geofence_exit else "GEOFENCE_VIOLATION")
            await manager.broadcast({
                "type": "ALARM",
                "level": "WARNING",
                "title": f"Geofence {alert_type}",
                "vehicle_id": vehicle.id,
                "plate": vehicle.plate,
                "geofence_name": geofence_enter or geofence_exit or gf["name"],
                "message": f"Araç {alert_type.lower()}: {geofence_enter or geofence_exit or gf['name']} bölgesi"
            })

    db.commit()
    return {"status": "ok", "received": len(updates), "geofence_checks": len(geofence_data)}

# Heartbeat monitor (2 dakika sinyal yoksa alarm)
async def monitor_heartbeats():
    while True:
        await asyncio.sleep(60) # Her dakika kontrol et
        db = SessionLocal()
        try:
            two_minutes_ago = datetime.utcnow() - timedelta(minutes=2)
            # Son güncellemesi 2 dakikadan eski olan ama 'stopped' veya 'offline' olmayan araçları bul
            stale_vehicles = db.query(LiveLocation).join(Vehicle).filter(
                LiveLocation.last_updated < two_minutes_ago,
                Vehicle.status.in_(["active", "idle"])
            ).all()

            for loc in stale_vehicles:
                loc.vehicle.status = "alarm" # "Sinyal Kesildi" alarmı

            db.commit()
        except Exception as e:
            print(f"Heartbeat monitor error: {e}")
        finally:
            db.close()

@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.get("/api/vehicles")
async def get_vehicles(db: Session = Depends(get_db)):
    return get_fleet_data_sync(db)

@app.get("/api/vehicles/{vehicle_id}")
async def get_vehicle(vehicle_id: int, db: Session = Depends(get_db)):
    vehicle = db.query(Vehicle).filter(Vehicle.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    loc = db.query(LiveLocation).filter(LiveLocation.vehicle_id == vehicle_id).first()
    driver = db.query(Driver).filter(Driver.vehicle_id == vehicle_id).first()
    return {
        "id": vehicle.id,
        "plate": vehicle.plate,
        "brand": vehicle.brand,
        "model": vehicle.model,
        "year": vehicle.year,
        "status": vehicle.status,
        "location": {
            "latitude": loc.latitude,
            "longitude": loc.longitude,
            "speed": loc.speed,
            "heading": loc.heading,
            "ignition": loc.ignition,
            "accuracy": loc.accuracy,
            "last_updated": loc.last_updated.isoformat() if loc.last_updated else None
        } if loc else None,
        "driver": {
            "id": driver.id,
            "full_name": driver.full_name,
            "phone": driver.phone,
            "license_no": driver.license_no
        } if driver else None
    }

@app.get("/api/drivers")
async def get_drivers(db: Session = Depends(get_db)):
    drivers = db.query(Driver).all()
    return drivers

@app.get("/api/geofences")
async def get_geofences_api(db: Session = Depends(get_db)):
    geofences = db.query(Geofence).filter(Geofence.is_active == True).all()
    return [{"id": g.id, "name": g.name, "coordinates": json.loads(g.coordinates)} for g in geofences]

@app.get("/api/stats")
async def get_stats(db: Session = Depends(get_db)):
    total = db.query(Vehicle).count()
    active = db.query(Vehicle).filter(Vehicle.status == "active").count()
    idle = db.query(Vehicle).filter(Vehicle.status == "idle").count()
    alarm = db.query(Vehicle).filter(Vehicle.status == "alarm").count()
    offline = db.query(Vehicle).filter(Vehicle.status == "stopped").count() # stopped as offline in stats

    locations = db.query(LiveLocation).all()
    avg_speed = sum((l.speed or 0.0) for l in locations) / len(locations) if locations else 0.0

    return {
        "total_vehicles": total,
        "active_count": active,
        "idle_count": idle,
        "alarm_count": alarm,
        "offline_count": offline,
        "average_speed": round(avg_speed, 1)
    }

@app.get("/api/vehicles/{vehicle_id}/history")
async def get_vehicle_history(vehicle_id: int, db: Session = Depends(get_db)):
    history = db.query(HistoryRoute).filter(HistoryRoute.vehicle_id == vehicle_id).order_by(HistoryRoute.recorded_at.asc()).all()
    return [{
        "latitude": h.latitude,
        "longitude": h.longitude,
        "speed": h.speed,
        "recorded_at": h.recorded_at.isoformat()
    } for h in history]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
