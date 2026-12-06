from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session, joinedload
from pydantic import BaseModel, Field, field_validator
import json
import os
import asyncio
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from shapely.geometry import Point, Polygon
from db import SessionLocal, engine
from models import Vehicle, LiveLocation, Driver, Geofence, User, HistoryRoute, Alert
from seed import seed_data
import models

models.Base.metadata.create_all(bind=engine)

VALID_VEHICLE_STATUSES = {"active", "idle", "offline", "stopped", "alarm"}


# --- Pydantic Schemas ---

class LocationUpdate(BaseModel):
    vehicle_id: int
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    speed: float = Field(..., ge=0.0)
    heading: float = 0.0
    ignition: bool
    accuracy: float = Field(..., ge=0.0)
    is_mock: bool = False
    timestamp: Optional[str] = None


class VehicleCreate(BaseModel):
    plate: str = Field(..., min_length=2, max_length=32)
    brand: str = Field(..., min_length=1, max_length=64)
    model: str = Field(..., min_length=1, max_length=64)
    year: int = Field(..., ge=1950, le=2100)
    status: str = Field(default="offline")

    @field_validator("plate", "brand", "model")
    @classmethod
    def strip_required_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Bu alan boş bırakılamaz.")
        return cleaned

    @field_validator("plate")
    @classmethod
    def uppercase_plate(cls, v: str) -> str:
        return v.upper()

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        val = v.strip().lower()
        if val not in VALID_VEHICLE_STATUSES:
            raise ValueError(f"Geçersiz araç durumu. İzin verilenler: {', '.join(sorted(VALID_VEHICLE_STATUSES))}")
        return val


class VehicleUpdate(BaseModel):
    plate: Optional[str] = Field(default=None, min_length=2, max_length=32)
    brand: Optional[str] = Field(default=None, min_length=1, max_length=64)
    model: Optional[str] = Field(default=None, min_length=1, max_length=64)
    year: Optional[int] = Field(default=None, ge=1950, le=2100)
    status: Optional[str] = None

    @field_validator("plate", "brand", "model")
    @classmethod
    def strip_optional_text(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Bu alan boş bırakılamaz.")
        return cleaned

    @field_validator("plate")
    @classmethod
    def uppercase_plate(cls, v: Optional[str]) -> Optional[str]:
        return v.upper() if v is not None else None

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        val = v.strip().lower()
        if val not in VALID_VEHICLE_STATUSES:
            raise ValueError(f"Geçersiz araç durumu. İzin verilenler: {', '.join(sorted(VALID_VEHICLE_STATUSES))}")
        return val


class DriverCreate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=100)
    phone: str = Field(..., min_length=5, max_length=32)
    license_no: str = Field(..., min_length=2, max_length=40)
    vehicle_id: Optional[int] = None

    @field_validator("full_name", "phone", "license_no")
    @classmethod
    def strip_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Bu alan boş bırakılamaz.")
        return cleaned


class DriverUpdate(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    phone: Optional[str] = Field(default=None, min_length=5, max_length=32)
    license_no: Optional[str] = Field(default=None, min_length=2, max_length=40)
    vehicle_id: Optional[int] = None

    @field_validator("full_name", "phone", "license_no")
    @classmethod
    def strip_optional_text(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Bu alan boş bırakılamaz.")
        return cleaned


class GeofenceCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    coordinates: List[List[float]] = Field(..., min_length=3)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Bölge adı boş bırakılamaz.")
        return cleaned

    @field_validator("coordinates")
    @classmethod
    def validate_coordinates(cls, coords: List[List[float]]) -> List[List[float]]:
        if len(coords) < 3:
            raise ValueError("Bir poligon için en az 3 koordinat noktası gereklidir.")
        validated = []
        for pt in coords:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                raise ValueError("Her koordinat [latitude, longitude] formatında 2 sayı içermelidir.")
            lat, lng = float(pt[0]), float(pt[1])
            if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
                raise ValueError("Koordinat değerleri geçerli enlem/boylam aralığında olmalıdır.")
            validated.append([lat, lng])
        return validated


# --- Helpers & Serializers ---

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def parse_iso_datetime(value: str, field_name: str = "tarih") -> datetime:
    try:
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Geçersiz {field_name} formatı. ISO 8601 formatı bekleniyor (örn. 2026-12-06T12:00:00).",
        )


def serialize_vehicle(v: Vehicle) -> dict:
    loc = v.live_location
    driver = v.driver
    return {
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
        "driver": driver.full_name if driver else None,
        "driver_id": driver.id if driver else None,
        "driver_phone": driver.phone if driver else None,
    }


def serialize_driver(d: Driver) -> dict:
    return {
        "id": d.id,
        "full_name": d.full_name,
        "phone": d.phone,
        "license_no": d.license_no,
        "vehicle_id": d.vehicle_id,
        "vehicle_plate": d.vehicle.plate if d.vehicle else None,
        "vehicle_label": f"{d.vehicle.brand} {d.vehicle.model}" if d.vehicle else None,
    }


def serialize_geofence(g: Geofence) -> dict:
    return {
        "id": g.id,
        "name": g.name,
        "coordinates": json.loads(g.coordinates),
        "is_active": bool(g.is_active),
        "created_at": g.created_at.isoformat() if g.created_at else None,
    }


def serialize_alert(a: Alert) -> dict:
    return {
        "id": a.id,
        "vehicle_id": a.vehicle_id,
        "plate": a.plate,
        "alert_type": a.alert_type,
        "severity": a.severity,
        "message": a.message,
        "is_read": bool(a.is_read),
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def create_alert_record(
    db: Session,
    vehicle_id: Optional[int],
    plate: str,
    alert_type: str,
    severity: str,
    message: str,
) -> Alert:
    alert = Alert(
        vehicle_id=vehicle_id,
        plate=plate,
        alert_type=alert_type,
        severity=severity,
        message=message,
        is_read=False,
        created_at=datetime.utcnow(),
    )
    db.add(alert)
    db.flush()
    return alert


def build_shapely_polygon(coords: list) -> Optional[Polygon]:
    if not coords or len(coords) < 3:
        return None
    # Coordinates are stored as [latitude, longitude]; Shapely uses (x=longitude, y=latitude)
    polygon_coords = [(float(c[1]), float(c[0])) for c in coords]
    poly = Polygon(polygon_coords)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return poly if not poly.is_empty else None


def get_fleet_data_sync(db: Session) -> List[dict]:
    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .order_by(Vehicle.id.asc())
        .all()
    )
    return [serialize_vehicle(v) for v in vehicles]


def get_geofences_sync(db: Session, active_only: bool = True) -> List[dict]:
    query = db.query(Geofence)
    if active_only:
        query = query.filter(Geofence.is_active == True)
    geofences = query.order_by(Geofence.id.asc()).all()
    return [serialize_geofence(g) for g in geofences]


# --- Connection Manager ---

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
        disconnected = []
        for connection in list(self.active_connections):
            try:
                await connection.send_json(message)
            except Exception:
                disconnected.append(connection)
        for conn in disconnected:
            self.disconnect(conn)


manager = ConnectionManager()


# --- App Lifespan & Heartbeat Monitor ---

async def check_stale_heartbeats(db: Session) -> List[dict]:
    """Marks vehicles with no signal for >2 minutes as alarm and creates SIGNAL_LOST alerts."""
    two_minutes_ago = datetime.utcnow() - timedelta(minutes=2)
    stale_locations = (
        db.query(LiveLocation)
        .options(joinedload(LiveLocation.vehicle))
        .join(Vehicle)
        .filter(
            LiveLocation.last_updated < two_minutes_ago,
            Vehicle.status.in_(["active", "idle"]),
        )
        .all()
    )

    pending_broadcasts = []
    for loc in stale_locations:
        vehicle = loc.vehicle
        if not vehicle:
            continue
        vehicle.status = "alarm"
        alert = create_alert_record(
            db=db,
            vehicle_id=vehicle.id,
            plate=vehicle.plate,
            alert_type="SIGNAL_LOST",
            severity="CRITICAL",
            message=f"{vehicle.plate} aracından 2 dakikadan uzun süredir GPS sinyali alınamıyor.",
        )
        pending_broadcasts.append({
            "type": "ALARM",
            "level": alert.severity,
            "alert_type": alert.alert_type,
            "title": "Sinyal Kaybı (Heartbeat)",
            "vehicle_id": vehicle.id,
            "plate": vehicle.plate,
            "message": alert.message,
            "alert": serialize_alert(alert),
        })

    if stale_locations:
        db.commit()

    return pending_broadcasts


async def monitor_heartbeats():
    while True:
        await asyncio.sleep(60)
        db = SessionLocal()
        try:
            broadcasts = await check_stale_heartbeats(db)
            for payload in broadcasts:
                await manager.broadcast(payload)
        except Exception as e:
            db.rollback()
            print(f"Heartbeat monitor error: {e}")
        finally:
            db.close()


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


# --- Health & WebSocket ---

@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.websocket("/ws/tracking")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            db = SessionLocal()
            try:
                fleet_data = get_fleet_data_sync(db)
                geofences = get_geofences_sync(db, active_only=True)
            finally:
                db.close()

            await websocket.send_json({
                "type": "fleet_update",
                "timestamp": datetime.utcnow().isoformat(),
                "vehicles": fleet_data,
                "geofences": geofences,
            })
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        print(f"WebSocket error: {e}")
        manager.disconnect(websocket)


# --- Telemetry Ingestion (Location Batch) ---

@app.post("/api/locations/batch")
async def receive_location_batch(updates: List[LocationUpdate], db: Session = Depends(get_db)):
    if not updates:
        return {"status": "ok", "received": 0, "geofence_checks": 0, "alerts_created": 0}

    # Preload active geofences once with Shapely Polygon in (longitude, latitude) order
    geofences = db.query(Geofence).filter(Geofence.is_active == True).all()
    geofence_data = []
    for g in geofences:
        coords = json.loads(g.coordinates)
        polygon = build_shapely_polygon(coords)
        if polygon is not None:
            geofence_data.append({"id": g.id, "name": g.name, "polygon": polygon})

    # Preload all referenced vehicles + their live locations in a single query (no N+1)
    vehicle_ids = {u.vehicle_id for u in updates}
    vehicles_list = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location))
        .filter(Vehicle.id.in_(vehicle_ids))
        .all()
    )
    vehicles_map = {v.id: v for v in vehicles_list}

    pending_broadcasts = []

    for update in updates:
        # GPS noise filter (reject accuracy > 30m)
        if update.accuracy > 30:
            continue

        vehicle = vehicles_map.get(update.vehicle_id)
        if not vehicle:
            continue

        current_loc = vehicle.live_location

        # 1. Mock GPS check
        if update.is_mock:
            vehicle.status = "alarm"
            alert = create_alert_record(
                db=db,
                vehicle_id=vehicle.id,
                plate=vehicle.plate,
                alert_type="MOCK_GPS",
                severity="CRITICAL",
                message=f"{vehicle.plate} aracında sahte konum (Fake GPS) tespit edildi — güvenlik ihlali!",
            )
            pending_broadcasts.append({
                "type": "ALARM",
                "level": alert.severity,
                "alert_type": alert.alert_type,
                "title": "Sahte Konum (Fake GPS) İhlali",
                "vehicle_id": vehicle.id,
                "plate": vehicle.plate,
                "message": alert.message,
                "alert": serialize_alert(alert),
            })
            continue

        # 2. Drift filter when stationary
        if current_loc and current_loc.latitude is not None and current_loc.longitude is not None and update.speed < 3:
            lat_diff = abs(current_loc.latitude - update.latitude)
            lng_diff = abs(current_loc.longitude - update.longitude)
            if lat_diff < 0.00015 and lng_diff < 0.00015:
                current_loc.last_updated = datetime.utcnow()
                continue

        # 3. Geofence transition check: ONLY trigger on actual ENTER or EXIT (no spam while staying inside)
        # Both Point and Polygon use (longitude, latitude) coordinate ordering
        point = Point(float(update.longitude), float(update.latitude))
        prev_point = (
            Point(float(current_loc.longitude), float(current_loc.latitude))
            if (current_loc and current_loc.latitude is not None and current_loc.longitude is not None)
            else None
        )

        for gf in geofence_data:
            was_inside = bool(prev_point and gf["polygon"].contains(prev_point))
            is_inside = gf["polygon"].contains(point)

            if not was_inside and is_inside:
                alert = create_alert_record(
                    db=db,
                    vehicle_id=vehicle.id,
                    plate=vehicle.plate,
                    alert_type="GEOFENCE_ENTER",
                    severity="INFO",
                    message=f"{vehicle.plate} aracı '{gf['name']}' bölgesine giriş yaptı.",
                )
                pending_broadcasts.append({
                    "type": "ALARM",
                    "level": alert.severity,
                    "alert_type": alert.alert_type,
                    "title": "Bölgeye Giriş (Geofence)",
                    "vehicle_id": vehicle.id,
                    "plate": vehicle.plate,
                    "geofence_name": gf["name"],
                    "message": alert.message,
                    "alert": serialize_alert(alert),
                })
            elif was_inside and not is_inside:
                alert = create_alert_record(
                    db=db,
                    vehicle_id=vehicle.id,
                    plate=vehicle.plate,
                    alert_type="GEOFENCE_EXIT",
                    severity="WARNING",
                    message=f"{vehicle.plate} aracı '{gf['name']}' bölgesinden çıkış yaptı.",
                )
                pending_broadcasts.append({
                    "type": "ALARM",
                    "level": alert.severity,
                    "alert_type": alert.alert_type,
                    "title": "Bölgeden Çıkış (Geofence)",
                    "vehicle_id": vehicle.id,
                    "plate": vehicle.plate,
                    "geofence_name": gf["name"],
                    "message": alert.message,
                    "alert": serialize_alert(alert),
                })

        # 4. Update or insert LiveLocation
        now = datetime.utcnow()
        if current_loc:
            current_loc.latitude = update.latitude
            current_loc.longitude = update.longitude
            current_loc.speed = update.speed
            current_loc.heading = update.heading
            current_loc.ignition = update.ignition
            current_loc.accuracy = update.accuracy
            current_loc.is_mock = False
            current_loc.last_updated = now
        else:
            new_loc = LiveLocation(
                vehicle_id=update.vehicle_id,
                latitude=update.latitude,
                longitude=update.longitude,
                speed=update.speed,
                heading=update.heading,
                ignition=update.ignition,
                accuracy=update.accuracy,
                is_mock=False,
                last_updated=now,
            )
            db.add(new_loc)
            vehicle.live_location = new_loc

        # 5. Append to HistoryRoute
        recorded_at = parse_iso_datetime(update.timestamp, "timestamp") if update.timestamp else now
        history = HistoryRoute(
            vehicle_id=update.vehicle_id,
            latitude=update.latitude,
            longitude=update.longitude,
            speed=update.speed,
            recorded_at=recorded_at,
        )
        db.add(history)

        # 6. Update vehicle status
        if update.speed > 5:
            vehicle.status = "active"
        elif update.speed > 0:
            vehicle.status = "idle"
        else:
            vehicle.status = "stopped"

    db.commit()

    for payload in pending_broadcasts:
        await manager.broadcast(payload)

    return {
        "status": "ok",
        "received": len(updates),
        "geofence_checks": len(geofence_data),
        "alerts_created": len(pending_broadcasts),
    }


# --- Alerts API ---

@app.get("/api/alerts")
async def get_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    alert_type: Optional[str] = Query(default=None),
    unread_only: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    query = db.query(Alert)
    if alert_type:
        query = query.filter(Alert.alert_type == alert_type)
    if unread_only:
        query = query.filter(Alert.is_read == False)

    alerts = query.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit).all()
    unread_count = db.query(Alert).filter(Alert.is_read == False).count()
    return {
        "unread_count": unread_count,
        "alerts": [serialize_alert(a) for a in alerts],
    }


@app.patch("/api/alerts/read-all")
async def mark_all_alerts_read(db: Session = Depends(get_db)):
    updated = (
        db.query(Alert)
        .filter(Alert.is_read == False)
        .update({"is_read": True}, synchronize_session=False)
    )
    db.commit()
    return {"status": "ok", "updated": updated, "unread_count": 0}


@app.patch("/api/alerts/{alert_id}/read")
async def mark_alert_read(alert_id: int, db: Session = Depends(get_db)):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alarm kaydı bulunamadı.")
    alert.is_read = True
    db.commit()
    db.refresh(alert)
    unread_count = db.query(Alert).filter(Alert.is_read == False).count()
    return {"status": "ok", "alert": serialize_alert(alert), "unread_count": unread_count}


# --- Vehicles CRUD & History Replay ---

@app.get("/api/vehicles")
async def get_vehicles(db: Session = Depends(get_db)):
    return get_fleet_data_sync(db)


@app.get("/api/vehicles/{vehicle_id}")
async def get_vehicle(vehicle_id: int, db: Session = Depends(get_db)):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.id == vehicle_id)
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")
    loc = vehicle.live_location
    driver = vehicle.driver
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
            "last_updated": loc.last_updated.isoformat() if loc.last_updated else None,
        } if loc else None,
        "driver": {
            "id": driver.id,
            "full_name": driver.full_name,
            "phone": driver.phone,
            "license_no": driver.license_no,
        } if driver else None,
    }


@app.post("/api/vehicles", status_code=status.HTTP_201_CREATED)
async def create_vehicle(payload: VehicleCreate, db: Session = Depends(get_db)):
    existing = db.query(Vehicle).filter(Vehicle.plate == payload.plate).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{payload.plate}' plakalı araç zaten kayıtlı.",
        )

    vehicle = Vehicle(
        plate=payload.plate,
        brand=payload.brand,
        model=payload.model,
        year=payload.year,
        status=payload.status,
    )
    db.add(vehicle)
    db.commit()
    db.refresh(vehicle)

    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.id == vehicle.id)
        .first()
    )
    return serialize_vehicle(vehicle)


@app.put("/api/vehicles/{vehicle_id}")
async def update_vehicle(vehicle_id: int, payload: VehicleUpdate, db: Session = Depends(get_db)):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.id == vehicle_id)
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    if payload.plate is not None and payload.plate != vehicle.plate:
        collision = db.query(Vehicle).filter(Vehicle.plate == payload.plate, Vehicle.id != vehicle_id).first()
        if collision:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"'{payload.plate}' plakası başka bir araçta kayıtlı.",
            )
        vehicle.plate = payload.plate

    if payload.brand is not None:
        vehicle.brand = payload.brand
    if payload.model is not None:
        vehicle.model = payload.model
    if payload.year is not None:
        vehicle.year = payload.year
    if payload.status is not None:
        vehicle.status = payload.status

    db.commit()
    db.refresh(vehicle)
    return serialize_vehicle(vehicle)


@app.delete("/api/vehicles/{vehicle_id}")
async def delete_vehicle(vehicle_id: int, db: Session = Depends(get_db)):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.driver), joinedload(Vehicle.live_location))
        .filter(Vehicle.id == vehicle_id)
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    # Clean up driver link and preserve historical alerts by clearing FK;
    # LiveLocation and HistoryRoute are removed cleanly via ORM cascade="all, delete-orphan".
    db.query(Driver).filter(Driver.vehicle_id == vehicle_id).update(
        {"vehicle_id": None}, synchronize_session=False
    )
    db.query(Alert).filter(Alert.vehicle_id == vehicle_id).update(
        {"vehicle_id": None}, synchronize_session=False
    )

    db.delete(vehicle)
    db.commit()
    return {"status": "ok", "deleted_id": vehicle_id}


@app.get("/api/vehicles/{vehicle_id}/history")
async def get_vehicle_history(
    vehicle_id: int,
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    vehicle = db.query(Vehicle).filter(Vehicle.id == vehicle_id).first()
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    now = datetime.utcnow()
    start_dt = parse_iso_datetime(start_date, "start_date") if start_date else None
    end_dt = parse_iso_datetime(end_date, "end_date") if end_date else None

    if start_dt is None and end_dt is None:
        start_dt = now - timedelta(hours=24)
        end_dt = now
    elif start_dt is not None and end_dt is not None and start_dt > end_dt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Başlangıç tarihi bitiş tarihinden büyük olamaz.",
        )

    query = db.query(HistoryRoute).filter(HistoryRoute.vehicle_id == vehicle_id)
    if start_dt is not None:
        query = query.filter(HistoryRoute.recorded_at >= start_dt)
    if end_dt is not None:
        query = query.filter(HistoryRoute.recorded_at <= end_dt)

    history = query.order_by(HistoryRoute.recorded_at.asc()).all()
    return [
        {
            "latitude": h.latitude,
            "longitude": h.longitude,
            "speed": h.speed if h.speed is not None else 0.0,
            "recorded_at": h.recorded_at.isoformat() if h.recorded_at else None,
        }
        for h in history
    ]


# --- Drivers CRUD ---

@app.get("/api/drivers")
async def get_drivers(db: Session = Depends(get_db)):
    drivers = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .order_by(Driver.id.asc())
        .all()
    )
    return [serialize_driver(d) for d in drivers]


@app.post("/api/drivers", status_code=status.HTTP_201_CREATED)
async def create_driver(payload: DriverCreate, db: Session = Depends(get_db)):
    if payload.vehicle_id is not None:
        vehicle = db.query(Vehicle).filter(Vehicle.id == payload.vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Atanacak araç bulunamadı.")
        # Keep 1-to-1 driver-vehicle assignment clean
        db.query(Driver).filter(Driver.vehicle_id == payload.vehicle_id).update(
            {"vehicle_id": None}, synchronize_session=False
        )

    driver = Driver(
        full_name=payload.full_name,
        phone=payload.phone,
        license_no=payload.license_no,
        vehicle_id=payload.vehicle_id,
    )
    db.add(driver)
    db.commit()

    driver = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .filter(Driver.id == driver.id)
        .first()
    )
    return serialize_driver(driver)


@app.put("/api/drivers/{driver_id}")
async def update_driver(driver_id: int, payload: DriverUpdate, db: Session = Depends(get_db)):
    driver = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .filter(Driver.id == driver_id)
        .first()
    )
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sürücü bulunamadı.")

    if payload.full_name is not None:
        driver.full_name = payload.full_name
    if payload.phone is not None:
        driver.phone = payload.phone
    if payload.license_no is not None:
        driver.license_no = payload.license_no

    if "vehicle_id" in payload.model_fields_set:
        if payload.vehicle_id is not None:
            vehicle = db.query(Vehicle).filter(Vehicle.id == payload.vehicle_id).first()
            if not vehicle:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Atanacak araç bulunamadı.")
            db.query(Driver).filter(
                Driver.vehicle_id == payload.vehicle_id,
                Driver.id != driver_id,
            ).update({"vehicle_id": None}, synchronize_session=False)
        driver.vehicle_id = payload.vehicle_id

    db.commit()

    driver = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .filter(Driver.id == driver_id)
        .first()
    )
    return serialize_driver(driver)


@app.delete("/api/drivers/{driver_id}")
async def delete_driver(driver_id: int, db: Session = Depends(get_db)):
    driver = db.query(Driver).filter(Driver.id == driver_id).first()
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sürücü bulunamadı.")
    db.delete(driver)
    db.commit()
    return {"status": "ok", "deleted_id": driver_id}


# --- Geofences CRUD ---

@app.get("/api/geofences")
async def get_geofences_api(
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    return get_geofences_sync(db, active_only=active_only)


@app.post("/api/geofences", status_code=status.HTTP_201_CREATED)
async def create_geofence(payload: GeofenceCreate, db: Session = Depends(get_db)):
    polygon = build_shapely_polygon(payload.coordinates)
    if polygon is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçerli bir çokgen (poligon) oluşturulamadı.",
        )

    geofence = Geofence(
        name=payload.name,
        coordinates=json.dumps(payload.coordinates),
        is_active=payload.is_active,
    )
    db.add(geofence)
    db.commit()
    db.refresh(geofence)
    return serialize_geofence(geofence)


@app.patch("/api/geofences/{geofence_id}/toggle")
async def toggle_geofence(geofence_id: int, db: Session = Depends(get_db)):
    geofence = db.query(Geofence).filter(Geofence.id == geofence_id).first()
    if not geofence:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bölge (Geofence) bulunamadı.")
    geofence.is_active = not bool(geofence.is_active)
    db.commit()
    db.refresh(geofence)
    return serialize_geofence(geofence)


@app.delete("/api/geofences/{geofence_id}")
async def delete_geofence(geofence_id: int, db: Session = Depends(get_db)):
    geofence = db.query(Geofence).filter(Geofence.id == geofence_id).first()
    if not geofence:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bölge (Geofence) bulunamadı.")
    db.delete(geofence)
    db.commit()
    return {"status": "ok", "deleted_id": geofence_id}


# --- Fleet Stats ---

@app.get("/api/stats")
async def get_stats(db: Session = Depends(get_db)):
    vehicles = db.query(Vehicle).options(joinedload(Vehicle.live_location)).all()
    total = len(vehicles)
    active = sum(1 for v in vehicles if v.status == "active")
    idle = sum(1 for v in vehicles if v.status == "idle")
    alarm = sum(1 for v in vehicles if v.status == "alarm")
    offline = sum(1 for v in vehicles if v.status in ("stopped", "offline"))

    speeds = [
        (v.live_location.speed or 0.0)
        for v in vehicles
        if v.live_location is not None
    ]
    avg_speed = sum(speeds) / len(speeds) if speeds else 0.0

    return {
        "total_vehicles": total,
        "active_count": active,
        "idle_count": idle,
        "alarm_count": alarm,
        "offline_count": offline,
        "average_speed": round(avg_speed, 1),
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
