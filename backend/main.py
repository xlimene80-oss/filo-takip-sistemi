from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException, Header, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session, joinedload
from pydantic import BaseModel, Field, field_validator
import json
import math
import os
import random
import asyncio
from datetime import datetime, date, timedelta, timezone
from typing import List, Optional

from shapely.geometry import Point, Polygon
from db import SessionLocal, engine, init_db
from models import Vehicle, LiveLocation, Driver, Geofence, User, HistoryRoute, Alert
from seed import seed_data, ensure_default_users
from security import (
    JWT_EXPIRE_SECONDS,
    create_access_token,
    decode_access_token,
    verify_device_api_key,
    verify_password,
)
import models

init_db()

VALID_VEHICLE_STATUSES = {"active", "idle", "offline", "stopped", "alarm"}
bearer_scheme = HTTPBearer(auto_error=False)


# --- Pydantic Schemas ---

class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=255)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()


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


class TrackingPingRequest(BaseModel):
    vehicle_id: int
    event_type: str = Field(default="PING")  # REGION_ENTER, REGION_EXIT, PARK_LOCK, PING
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    speed: float = Field(default=0.0, ge=0.0)
    heading: float = 0.0
    ignition: Optional[bool] = None
    accuracy: float = Field(default=5.0, ge=0.0)
    beacon_uuid: Optional[str] = None
    beacon_major: Optional[int] = None
    beacon_minor: Optional[int] = None
    rssi: Optional[int] = None
    is_mock: bool = False
    timestamp: Optional[str] = None

    @field_validator("event_type")
    @classmethod
    def normalize_event_type(cls, v: str) -> str:
        val = v.strip().upper()
        if val not in {"REGION_ENTER", "REGION_EXIT", "PARK_LOCK", "PING"}:
            raise ValueError("Geçersiz event_type. İzin verilenler: REGION_ENTER, REGION_EXIT, PARK_LOCK, PING")
        return val


class VehicleCreate(BaseModel):
    plate: str = Field(..., min_length=2, max_length=32)
    brand: str = Field(..., min_length=1, max_length=64)
    model: str = Field(..., min_length=1, max_length=64)
    year: int = Field(..., ge=1950, le=2100)
    status: str = Field(default="offline")
    speed_limit: float = Field(default=110.0, ge=10.0, le=300.0)
    inspection_date: Optional[date] = None
    insurance_date: Optional[date] = None
    next_maintenance_km: Optional[int] = Field(default=None, ge=0, le=5_000_000)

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

    @field_validator("inspection_date", "insurance_date", mode="before")
    @classmethod
    def empty_str_to_none_date(cls, v):
        if v == "" or v is None:
            return None
        return v

    @field_validator("next_maintenance_km", mode="before")
    @classmethod
    def empty_str_to_none_int(cls, v):
        if v == "" or v is None:
            return None
        return v


class VehicleUpdate(BaseModel):
    plate: Optional[str] = Field(default=None, min_length=2, max_length=32)
    brand: Optional[str] = Field(default=None, min_length=1, max_length=64)
    model: Optional[str] = Field(default=None, min_length=1, max_length=64)
    year: Optional[int] = Field(default=None, ge=1950, le=2100)
    status: Optional[str] = None
    speed_limit: Optional[float] = Field(default=None, ge=10.0, le=300.0)
    inspection_date: Optional[date] = None
    insurance_date: Optional[date] = None
    next_maintenance_km: Optional[int] = Field(default=None, ge=0, le=5_000_000)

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

    @field_validator("inspection_date", "insurance_date", mode="before")
    @classmethod
    def empty_str_to_none_date(cls, v):
        if v == "" or v is None:
            return None
        return v

    @field_validator("next_maintenance_km", mode="before")
    @classmethod
    def empty_str_to_none_int(cls, v):
        if v == "" or v is None:
            return None
        return v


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


class SimulationToggleRequest(BaseModel):
    enabled: Optional[bool] = None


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


# --- Auth & DB Dependencies ---

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name or user.username or "Kullanıcı",
        "role": user.role or "viewer",
        "is_active": bool(user.is_active),
    }


def get_user_from_token(token: Optional[str], db: Session) -> Optional[User]:
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload:
        return None
    sub = payload.get("sub")
    if not sub:
        return None
    try:
        user_id = int(sub)
    except (TypeError, ValueError):
        return None
    user = db.query(User).filter(User.id == user_id).first()
    if not user or not user.is_active:
        return None
    return user


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    token = credentials.credentials if credentials else None
    user = get_user_from_token(token, db)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Oturum doğrulanamadı veya süresi doldu. Lütfen giriş yapın.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bu işlem için yönetici (admin) yetkisi gereklidir.",
        )
    return current_user


def require_device_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> str:
    if not verify_device_api_key(x_api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz veya eksik X-API-Key başlığı.",
        )
    return x_api_key


# --- Helpers & Serializers ---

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
            detail=f"Geçersiz {field_name} formatı. ISO 8601 formatı bekleniyor.",
        )


def compute_document_status(target_date: Optional[date]):
    if target_date is None:
        return "none", None
    days_left = (target_date - date.today()).days
    if days_left < 0:
        return "expired", days_left
    if days_left <= 30:
        return "expiring", days_left
    return "ok", days_left


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlng / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def serialize_vehicle(v: Vehicle) -> dict:
    loc = v.live_location
    driver = v.driver
    insp_status, insp_days = compute_document_status(v.inspection_date)
    ins_status, ins_days = compute_document_status(v.insurance_date)
    return {
        "id": v.id,
        "plate": v.plate,
        "brand": v.brand,
        "model": v.model,
        "year": v.year,
        "status": v.status,
        "speed_limit": float(v.speed_limit) if v.speed_limit is not None else 110.0,
        "inspection_date": v.inspection_date.isoformat() if v.inspection_date else None,
        "insurance_date": v.insurance_date.isoformat() if v.insurance_date else None,
        "next_maintenance_km": v.next_maintenance_km,
        "inspection_status": insp_status,
        "inspection_days_left": insp_days,
        "insurance_status": ins_status,
        "insurance_days_left": ins_days,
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


# --- Live Demo Simulation Engine (Presentation Mode) ---

SIMULATION_WAYPOINTS = [
    (37.0775, 37.3900),  # Şehitkamil Depo Bölgesi (inside Geofence 1)
    (37.0640, 37.3720),  # Şahinbey Merkez (outside)
    (37.0950, 37.4150),  # İpekyolu Bulvarı (outside)
    (37.1300, 37.5000),  # Organize Sanayi Bölgesi (inside Geofence 2)
    (37.0550, 37.3950),  # Gaziantep Gar / Karataş (outside)
    (37.0780, 37.3860),  # Şehitkamil Depo Giriş (inside Geofence 1)
    (37.1150, 37.4600),  # OSB Bağlantı Yolu (outside)
]

simulation_task: Optional[asyncio.Task] = None
simulation_running: bool = False
simulation_targets: dict = {}
simulation_tick_counter: int = 0


def _move_geo_point(lat: float, lng: float, speed_kmh: float, heading_deg: float, dt_seconds: float):
    earth_r = 6371000.0
    distance_m = (speed_kmh * 1000.0 / 3600.0) * dt_seconds
    heading_rad = math.radians(heading_deg)
    new_lat = lat + (distance_m / earth_r) * math.cos(heading_rad) * (180.0 / math.pi)
    cos_lat = max(0.1, math.cos(math.radians(lat)))
    new_lng = lng + (distance_m / earth_r) * math.sin(heading_rad) * (180.0 / math.pi) / cos_lat
    return new_lat, new_lng


def step_simulation_once(db: Session, reset_alarms: bool = False) -> List[dict]:
    """Advances all vehicles realistically around Gaziantep & geofences, recording history and geofence alerts."""
    global simulation_tick_counter
    simulation_tick_counter += 1

    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location))
        .order_by(Vehicle.id.asc())
        .all()
    )
    if not vehicles:
        return []

    geofences = db.query(Geofence).filter(Geofence.is_active == True).all()
    geofence_data = []
    for g in geofences:
        coords = json.loads(g.coordinates)
        poly = build_shapely_polygon(coords)
        if poly is not None:
            geofence_data.append({"id": g.id, "name": g.name, "polygon": poly})

    now = datetime.utcnow()
    pending_broadcasts = []

    for idx, v in enumerate(vehicles):
        loc = v.live_location
        if not loc:
            loc = LiveLocation(
                vehicle_id=v.id,
                latitude=37.0662 + (idx - 4) * 0.006,
                longitude=37.3833 + ((idx % 3) - 1) * 0.008,
                speed=42.0,
                heading=float((idx * 45) % 360),
                ignition=True,
                accuracy=5.0,
                is_mock=False,
                last_updated=now,
            )
            db.add(loc)
            v.live_location = loc

        prev_point = (
            Point(float(loc.longitude), float(loc.latitude))
            if (loc.latitude is not None and loc.longitude is not None)
            else None
        )

        # Pick or advance target waypoint so vehicles naturally cross geofences
        target = simulation_targets.get(v.id)
        if not target:
            target = SIMULATION_WAYPOINTS[idx % len(SIMULATION_WAYPOINTS)]
            simulation_targets[v.id] = target

        dlat = target[0] - float(loc.latitude)
        dlng = target[1] - float(loc.longitude)
        dist_deg = math.hypot(dlat, dlng)
        if dist_deg < 0.003:
            next_idx = (SIMULATION_WAYPOINTS.index(target) + 1 + (idx % 2)) % len(SIMULATION_WAYPOINTS)
            target = SIMULATION_WAYPOINTS[next_idx]
            simulation_targets[v.id] = target
            dlat = target[0] - float(loc.latitude)
            dlng = target[1] - float(loc.longitude)

        desired_heading = (math.degrees(math.atan2(dlng, dlat)) + 360.0) % 360.0

        # Smooth active / idle transitions (never stuck in alarm during demo presentation)
        if reset_alarms or v.status in ("alarm", "offline", "stopped"):
            v.status = "idle" if idx % 4 == 3 else "active"
        elif random.random() < 0.06:
            v.status = "idle" if v.status == "active" else "active"

        loc.ignition = True
        loc.is_mock = False
        loc.accuracy = round(random.uniform(3.2, 8.5), 1)

        if v.status == "idle":
            loc.speed = round(random.uniform(0.0, 3.8), 1)
            loc.heading = desired_heading
        else:
            # Realistic urban/ring-road speeds (30 - 78 km/s, boosted step so smooth motion is clearly visible)
            base_speed = float(loc.speed) if (loc.speed and loc.speed >= 25.0) else random.uniform(35.0, 62.0)
            new_speed = max(28.0, min(78.0, base_speed + random.uniform(-4.0, 4.5)))
            loc.speed = round(new_speed, 1)
            loc.heading = round((desired_heading + random.uniform(-6.0, 6.0)) % 360.0, 1)
            # Move with dt=12s visual equivalent per 2s tick so movement & geofence crossings are lively in demos
            new_lat, new_lng = _move_geo_point(float(loc.latitude), float(loc.longitude), loc.speed, loc.heading, 12.0)
            loc.latitude = max(36.98, min(37.18, new_lat))
            loc.longitude = max(37.30, min(37.56, new_lng))

        loc.last_updated = now

        # Real Geofence transition check (enter/exit only — no spam)
        new_point = Point(float(loc.longitude), float(loc.latitude))
        for gf in geofence_data:
            was_inside = bool(prev_point and gf["polygon"].contains(prev_point))
            is_inside = gf["polygon"].contains(new_point)

            if not was_inside and is_inside:
                alert = create_alert_record(
                    db=db,
                    vehicle_id=v.id,
                    plate=v.plate,
                    alert_type="GEOFENCE_ENTER",
                    severity="INFO",
                    message=f"{v.plate} aracı '{gf['name']}' bölgesine giriş yaptı.",
                )
                pending_broadcasts.append({
                    "type": "ALARM",
                    "level": alert.severity,
                    "alert_type": alert.alert_type,
                    "title": "Bölgeye Giriş (Geofence)",
                    "vehicle_id": v.id,
                    "plate": v.plate,
                    "geofence_name": gf["name"],
                    "message": alert.message,
                    "alert": serialize_alert(alert),
                })
            elif was_inside and not is_inside:
                alert = create_alert_record(
                    db=db,
                    vehicle_id=v.id,
                    plate=v.plate,
                    alert_type="GEOFENCE_EXIT",
                    severity="WARNING",
                    message=f"{v.plate} aracı '{gf['name']}' bölgesinden çıkış yaptı.",
                )
                pending_broadcasts.append({
                    "type": "ALARM",
                    "level": alert.severity,
                    "alert_type": alert.alert_type,
                    "title": "Bölgeden Çıkış (Geofence)",
                    "vehicle_id": v.id,
                    "plate": v.plate,
                    "geofence_name": gf["name"],
                    "message": alert.message,
                    "alert": serialize_alert(alert),
                })

        # Save history point every 2nd tick so History Replay & Reports populate smoothly without bloating DB
        if simulation_tick_counter % 2 == 1:
            db.add(
                HistoryRoute(
                    vehicle_id=v.id,
                    latitude=loc.latitude,
                    longitude=loc.longitude,
                    speed=loc.speed,
                    recorded_at=now,
                )
            )

    db.commit()
    return pending_broadcasts


async def run_simulation_loop():
    global simulation_running
    try:
        while simulation_running:
            await asyncio.sleep(2)
            if not simulation_running:
                break
            db = SessionLocal()
            try:
                broadcasts = step_simulation_once(db, reset_alarms=False)
            except Exception as e:
                db.rollback()
                print(f"Simulation loop error: {e}")
                broadcasts = []
            finally:
                db.close()

            for payload in broadcasts:
                await manager.broadcast(payload)
    except asyncio.CancelledError:
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    global simulation_running, simulation_task
    init_db()
    seed_data()
    db = SessionLocal()
    try:
        ensure_default_users(db)
    finally:
        db.close()

    heartbeat_task = asyncio.create_task(monitor_heartbeats())
    try:
        yield
    finally:
        simulation_running = False
        if simulation_task and not simulation_task.done():
            simulation_task.cancel()
            try:
                await simulation_task
            except asyncio.CancelledError:
                pass
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Filo Takip Sistemi SaaS API", lifespan=lifespan)

# Strict CORS configuration: localhost + explicit FRONTEND_URL / project Vercel domain only
allowed_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
extra_frontend = os.getenv("FRONTEND_URL", "").strip()
if extra_frontend:
    for origin in extra_frontend.split(","):
        cleaned = origin.strip().rstrip("/")
        if cleaned and cleaned not in allowed_origins:
            allowed_origins.append(cleaned)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"^https://filo-takip[\w-]*\.vercel\.app$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


# --- Public Health & Landing Summary ---

@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.get("/api/public/summary")
async def get_public_summary(db: Session = Depends(get_db)):
    """Anonymous aggregate stats for the SaaS Landing Page (no sensitive fleet data)."""
    total_vehicles = db.query(Vehicle).count()
    active_vehicles = db.query(Vehicle).filter(Vehicle.status == "active").count()
    geofence_count = db.query(Geofence).filter(Geofence.is_active == True).count()
    return {
        "total_vehicles": total_vehicles,
        "active_vehicles": active_vehicles,
        "geofence_count": geofence_count,
        "uptime_pct": 99.9,
    }


# --- Authentication API ---

@app.post("/api/auth/login")
async def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="E-posta veya şifre hatalı.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Kullanıcı hesabı pasif durumda.",
        )

    token = create_access_token(
        {
            "sub": str(user.id),
            "email": user.email,
            "role": user.role,
        }
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": JWT_EXPIRE_SECONDS,
        "user": serialize_user(user),
    }


@app.get("/api/auth/me")
async def auth_me(current_user: User = Depends(get_current_user)):
    return serialize_user(current_user)


# --- Protected WebSocket (/ws/tracking?token=...) ---

@app.websocket("/ws/tracking")
async def websocket_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
):
    db = SessionLocal()
    try:
        user = get_user_from_token(token, db)
    finally:
        db.close()

    if not user:
        await websocket.close(code=4401, reason="Unauthorized")
        return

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


# --- Device Endpoints (Protected by X-API-Key) ---

@app.get("/api/device/vehicles")
async def get_device_vehicles(
    _: str = Depends(require_device_api_key),
    db: Session = Depends(get_db),
):
    """Lightweight vehicle list for the mobile driver terminal (/driver) protected by X-API-Key."""
    vehicles = db.query(Vehicle).order_by(Vehicle.id.asc()).all()
    return [
        {
            "id": v.id,
            "plate": v.plate,
            "brand": v.brand,
            "model": v.model,
            "year": v.year,
            "status": v.status,
        }
        for v in vehicles
    ]


@app.post("/api/tracking/ping")
async def receive_tracking_ping(
    payload: TrackingPingRequest,
    _: str = Depends(require_device_api_key),
    db: Session = Depends(get_db),
):
    """
    24/7 iBeacon cross-platform ping & region event endpoint (Android + iOS).
    Handles didEnterRegion (REGION_ENTER), didExitRegion (REGION_EXIT / PARK_LOCK), and live PING packets.
    """
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location))
        .filter(Vehicle.id == payload.vehicle_id)
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    now = datetime.utcnow()
    recorded_at = parse_iso_datetime(payload.timestamp, "timestamp") if payload.timestamp else now
    current_loc = vehicle.live_location

    is_park_event = payload.event_type in ("REGION_EXIT", "PARK_LOCK") or payload.ignition is False
    ignition_state = False if is_park_event else (True if payload.ignition is None else bool(payload.ignition))
    effective_speed = 0.0 if is_park_event else float(payload.speed or 0.0)

    # Resolve coordinates: use provided coords, or fall back to last known vehicle location on park lock
    lat = payload.latitude if payload.latitude is not None else (current_loc.latitude if current_loc else None)
    lng = payload.longitude if payload.longitude is not None else (current_loc.longitude if current_loc else None)

    if lat is not None and lng is not None:
        if current_loc:
            current_loc.latitude = lat
            current_loc.longitude = lng
            current_loc.speed = effective_speed
            current_loc.heading = payload.heading if not is_park_event else (current_loc.heading or 0.0)
            current_loc.ignition = ignition_state
            current_loc.accuracy = payload.accuracy
            current_loc.is_mock = bool(payload.is_mock)
            current_loc.last_updated = now
        else:
            new_loc = LiveLocation(
                vehicle_id=vehicle.id,
                latitude=lat,
                longitude=lng,
                speed=effective_speed,
                heading=payload.heading,
                ignition=ignition_state,
                accuracy=payload.accuracy,
                is_mock=bool(payload.is_mock),
                last_updated=now,
            )
            db.add(new_loc)
            vehicle.live_location = new_loc

        if not is_park_event and payload.accuracy <= 30:
            db.add(
                HistoryRoute(
                    vehicle_id=vehicle.id,
                    latitude=lat,
                    longitude=lng,
                    speed=effective_speed,
                    recorded_at=recorded_at,
                )
            )

    speed_limit = float(vehicle.speed_limit) if vehicle.speed_limit is not None else 110.0
    if is_park_event:
        vehicle.status = "stopped"
    elif payload.is_mock:
        vehicle.status = "alarm"
    elif effective_speed > speed_limit:
        vehicle.status = "alarm"
    elif effective_speed > 5:
        vehicle.status = "active"
    else:
        vehicle.status = "idle"

    db.commit()
    return {
        "status": "ok",
        "vehicle_id": vehicle.id,
        "plate": vehicle.plate,
        "event_type": payload.event_type,
        "vehicle_status": vehicle.status,
        "ignition": ignition_state,
        "parked_coords": {"latitude": lat, "longitude": lng} if (is_park_event and lat is not None) else None,
    }


@app.post("/api/locations/batch")
async def receive_location_batch(
    updates: List[LocationUpdate],
    _: str = Depends(require_device_api_key),
    db: Session = Depends(get_db),
):
    if not updates:
        return {"status": "ok", "received": 0, "geofence_checks": 0, "alerts_created": 0}

    geofences = db.query(Geofence).filter(Geofence.is_active == True).all()
    geofence_data = []
    for g in geofences:
        coords = json.loads(g.coordinates)
        polygon = build_shapely_polygon(coords)
        if polygon is not None:
            geofence_data.append({"id": g.id, "name": g.name, "polygon": polygon})

    vehicle_ids = {u.vehicle_id for u in updates}
    vehicles_list = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location))
        .filter(Vehicle.id.in_(vehicle_ids))
        .all()
    )
    vehicles_map = {v.id: v for v in vehicles_list}

    pending_broadcasts = []
    speed_alerted_in_batch = set()

    for update in updates:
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

        # 2. Drift filter when stationary (never skip explicit ignition-off park lock transitions)
        ignition_changed = current_loc is not None and bool(current_loc.ignition) != bool(update.ignition)
        if (
            current_loc
            and current_loc.latitude is not None
            and current_loc.longitude is not None
            and update.speed < 3
            and update.ignition
            and not ignition_changed
        ):
            lat_diff = abs(current_loc.latitude - update.latitude)
            lng_diff = abs(current_loc.longitude - update.longitude)
            if lat_diff < 0.00015 and lng_diff < 0.00015:
                current_loc.last_updated = datetime.utcnow()
                continue

        # 3. Speed Violation check (5-minute cooldown per vehicle)
        speed_limit = float(vehicle.speed_limit) if vehicle.speed_limit is not None else 110.0
        if update.speed > speed_limit and vehicle.id not in speed_alerted_in_batch:
            five_min_ago = datetime.utcnow() - timedelta(minutes=5)
            recent_speed_alert = (
                db.query(Alert)
                .filter(
                    Alert.vehicle_id == vehicle.id,
                    Alert.alert_type == "SPEED_VIOLATION",
                    Alert.created_at >= five_min_ago,
                )
                .first()
            )
            if not recent_speed_alert:
                speed_alerted_in_batch.add(vehicle.id)
                alert = create_alert_record(
                    db=db,
                    vehicle_id=vehicle.id,
                    plate=vehicle.plate,
                    alert_type="SPEED_VIOLATION",
                    severity="CRITICAL",
                    message=(
                        f"{vehicle.plate} aracı hız limitini aştı! "
                        f"({update.speed:.1f} km/s > {speed_limit:.0f} km/s)"
                    ),
                )
                pending_broadcasts.append({
                    "type": "ALARM",
                    "level": alert.severity,
                    "alert_type": alert.alert_type,
                    "title": "Hız Limiti İhlali",
                    "vehicle_id": vehicle.id,
                    "plate": vehicle.plate,
                    "message": alert.message,
                    "alert": serialize_alert(alert),
                })

        # 4. Geofence transition check: (longitude, latitude), ONLY trigger on enter/exit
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

        # 5. Update or insert LiveLocation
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

        # 6. Append to HistoryRoute
        recorded_at = parse_iso_datetime(update.timestamp, "timestamp") if update.timestamp else now
        history = HistoryRoute(
            vehicle_id=update.vehicle_id,
            latitude=update.latitude,
            longitude=update.longitude,
            speed=update.speed,
            recorded_at=recorded_at,
        )
        db.add(history)

        # 7. Update vehicle status (ignition off = locked parked/stopped state)
        if not update.ignition:
            vehicle.status = "stopped"
        elif update.speed > speed_limit:
            vehicle.status = "alarm"
        elif update.speed > 5:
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


# --- Live Demo Simulation API (JWT Protected) ---

@app.get("/api/simulation/status")
async def get_simulation_status(_: User = Depends(get_current_user)):
    return {"running": bool(simulation_running)}


@app.post("/api/simulation/toggle")
async def toggle_simulation(
    payload: Optional[SimulationToggleRequest] = None,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    global simulation_running, simulation_task
    target_state = (
        payload.enabled
        if (payload is not None and payload.enabled is not None)
        else (not simulation_running)
    )

    if target_state:
        if not simulation_running:
            simulation_running = True
            # Run one immediate tick & clear stale demo alarms so UI lights up right away
            broadcasts = step_simulation_once(db, reset_alarms=True)
            for item in broadcasts:
                await manager.broadcast(item)
            if simulation_task is None or simulation_task.done():
                simulation_task = asyncio.create_task(run_simulation_loop())
        return {"running": True, "message": "Canlı demo simülasyonu başlatıldı."}
    else:
        simulation_running = False
        if simulation_task and not simulation_task.done():
            simulation_task.cancel()
            try:
                await simulation_task
            except asyncio.CancelledError:
                pass
        simulation_task = None
        return {"running": False, "message": "Canlı demo simülasyonu durduruldu."}


# --- Alerts API (JWT Protected) ---

@app.get("/api/alerts")
async def get_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    alert_type: Optional[str] = Query(default=None),
    unread_only: bool = Query(default=False),
    _: User = Depends(get_current_user),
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
async def mark_all_alerts_read(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    updated = (
        db.query(Alert)
        .filter(Alert.is_read == False)
        .update({"is_read": True}, synchronize_session=False)
    )
    db.commit()
    return {"status": "ok", "updated": updated, "unread_count": 0}


@app.patch("/api/alerts/{alert_id}/read")
async def mark_alert_read(
    alert_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alarm kaydı bulunamadı.")
    alert.is_read = True
    db.commit()
    db.refresh(alert)
    unread_count = db.query(Alert).filter(Alert.is_read == False).count()
    return {"status": "ok", "alert": serialize_alert(alert), "unread_count": unread_count}


# --- Vehicles CRUD & History Replay (JWT Protected) ---

@app.get("/api/vehicles")
async def get_vehicles(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_fleet_data_sync(db)


@app.get("/api/vehicles/{vehicle_id}")
async def get_vehicle(
    vehicle_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.id == vehicle_id)
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")
    return serialize_vehicle(vehicle)


@app.post("/api/vehicles", status_code=status.HTTP_201_CREATED)
async def create_vehicle(
    payload: VehicleCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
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
        speed_limit=payload.speed_limit,
        inspection_date=payload.inspection_date,
        insurance_date=payload.insurance_date,
        next_maintenance_km=payload.next_maintenance_km,
    )
    db.add(vehicle)
    db.commit()

    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.id == vehicle.id)
        .first()
    )
    return serialize_vehicle(vehicle)


@app.put("/api/vehicles/{vehicle_id}")
async def update_vehicle(
    vehicle_id: int,
    payload: VehicleUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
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
    if payload.speed_limit is not None:
        vehicle.speed_limit = payload.speed_limit
    if "inspection_date" in payload.model_fields_set:
        vehicle.inspection_date = payload.inspection_date
    if "insurance_date" in payload.model_fields_set:
        vehicle.insurance_date = payload.insurance_date
    if "next_maintenance_km" in payload.model_fields_set:
        vehicle.next_maintenance_km = payload.next_maintenance_km

    db.commit()
    db.refresh(vehicle)
    return serialize_vehicle(vehicle)


@app.delete("/api/vehicles/{vehicle_id}")
async def delete_vehicle(
    vehicle_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.driver), joinedload(Vehicle.live_location))
        .filter(Vehicle.id == vehicle_id)
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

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
    _: User = Depends(get_current_user),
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


# --- Drivers CRUD (JWT Protected) ---

@app.get("/api/drivers")
async def get_drivers(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    drivers = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .order_by(Driver.id.asc())
        .all()
    )
    return [serialize_driver(d) for d in drivers]


@app.post("/api/drivers", status_code=status.HTTP_201_CREATED)
async def create_driver(
    payload: DriverCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if payload.vehicle_id is not None:
        vehicle = db.query(Vehicle).filter(Vehicle.id == payload.vehicle_id).first()
        if not vehicle:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Atanacak araç bulunamadı.")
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
async def update_driver(
    driver_id: int,
    payload: DriverUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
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
async def delete_driver(
    driver_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    driver = db.query(Driver).filter(Driver.id == driver_id).first()
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sürücü bulunamadı.")
    db.delete(driver)
    db.commit()
    return {"status": "ok", "deleted_id": driver_id}


# --- Geofences CRUD (JWT Protected) ---

@app.get("/api/geofences")
async def get_geofences_api(
    active_only: bool = Query(default=False),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_geofences_sync(db, active_only=active_only)


@app.post("/api/geofences", status_code=status.HTTP_201_CREATED)
async def create_geofence(
    payload: GeofenceCreate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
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
async def toggle_geofence(
    geofence_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    geofence = db.query(Geofence).filter(Geofence.id == geofence_id).first()
    if not geofence:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bölge (Geofence) bulunamadı.")
    geofence.is_active = not bool(geofence.is_active)
    db.commit()
    db.refresh(geofence)
    return serialize_geofence(geofence)


@app.delete("/api/geofences/{geofence_id}")
async def delete_geofence(
    geofence_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    geofence = db.query(Geofence).filter(Geofence.id == geofence_id).first()
    if not geofence:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bölge (Geofence) bulunamadı.")
    db.delete(geofence)
    db.commit()
    return {"status": "ok", "deleted_id": geofence_id}


# --- Fleet Stats (JWT Protected) ---

@app.get("/api/stats")
async def get_stats(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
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

    maintenance_warnings = 0
    expired_docs = 0
    for v in vehicles:
        insp_status, _ = compute_document_status(v.inspection_date)
        ins_status, _ = compute_document_status(v.insurance_date)
        if insp_status == "expired" or ins_status == "expired":
            expired_docs += 1
        if insp_status in ("expired", "expiring") or ins_status in ("expired", "expiring"):
            maintenance_warnings += 1

    return {
        "total_vehicles": total,
        "active_count": active,
        "idle_count": idle,
        "alarm_count": alarm,
        "offline_count": offline,
        "average_speed": round(avg_speed, 1),
        "maintenance_warning_count": maintenance_warnings,
        "expired_documents_count": expired_docs,
    }


# --- Reports API (JWT Protected) ---

@app.get("/api/reports/route")
async def get_route_report(
    vehicle_id: Optional[int] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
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

    query = (
        db.query(HistoryRoute)
        .options(joinedload(HistoryRoute.vehicle).joinedload(Vehicle.driver))
    )
    if vehicle_id is not None:
        query = query.filter(HistoryRoute.vehicle_id == vehicle_id)
    if start_dt is not None:
        query = query.filter(HistoryRoute.recorded_at >= start_dt)
    if end_dt is not None:
        query = query.filter(HistoryRoute.recorded_at <= end_dt)

    records = query.order_by(HistoryRoute.vehicle_id.asc(), HistoryRoute.recorded_at.asc()).limit(5000).all()

    rows = []
    total_distance = 0.0
    speed_sum = 0.0
    max_speed = 0.0
    violation_count = 0
    prev_by_vehicle = {}

    for rec in records:
        v = rec.vehicle
        limit = float(v.speed_limit) if (v and v.speed_limit is not None) else 110.0
        spd = float(rec.speed) if rec.speed is not None else 0.0
        is_violation = spd > limit
        if is_violation:
            violation_count += 1
        speed_sum += spd
        if spd > max_speed:
            max_speed = spd

        prev = prev_by_vehicle.get(rec.vehicle_id)
        if prev and rec.latitude is not None and rec.longitude is not None:
            total_distance += haversine_km(prev.latitude, prev.longitude, rec.latitude, rec.longitude)
        if rec.latitude is not None and rec.longitude is not None:
            prev_by_vehicle[rec.vehicle_id] = rec

        rows.append({
            "id": rec.id,
            "vehicle_id": rec.vehicle_id,
            "plate": v.plate if v else f"#{rec.vehicle_id}",
            "driver": v.driver.full_name if (v and v.driver) else "-",
            "recorded_at": rec.recorded_at.isoformat() if rec.recorded_at else None,
            "latitude": rec.latitude,
            "longitude": rec.longitude,
            "speed": round(spd, 1),
            "speed_limit": round(limit, 1),
            "is_violation": is_violation,
        })

    return {
        "summary": {
            "total_points": len(rows),
            "total_distance_km": round(total_distance, 2),
            "avg_speed": round(speed_sum / len(rows), 1) if rows else 0.0,
            "max_speed": round(max_speed, 1),
            "speed_violation_count": violation_count,
        },
        "rows": rows,
    }


@app.get("/api/reports/alerts")
async def get_alerts_report(
    vehicle_id: Optional[int] = Query(default=None),
    alert_type: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = datetime.utcnow()
    start_dt = parse_iso_datetime(start_date, "start_date") if start_date else None
    end_dt = parse_iso_datetime(end_date, "end_date") if end_date else None

    if start_dt is None and end_dt is None:
        start_dt = now - timedelta(days=7)
        end_dt = now
    elif start_dt is not None and end_dt is not None and start_dt > end_dt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Başlangıç tarihi bitiş tarihinden büyük olamaz.",
        )

    query = db.query(Alert)
    if vehicle_id is not None:
        query = query.filter(Alert.vehicle_id == vehicle_id)
    if alert_type:
        query = query.filter(Alert.alert_type == alert_type)
    if start_dt is not None:
        query = query.filter(Alert.created_at >= start_dt)
    if end_dt is not None:
        query = query.filter(Alert.created_at <= end_dt)

    alerts = query.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(2000).all()
    rows = [serialize_alert(a) for a in alerts]

    return {
        "summary": {
            "total_alerts": len(rows),
            "critical_count": sum(1 for a in rows if a["severity"] == "CRITICAL"),
            "geofence_count": sum(
                1 for a in rows if a["alert_type"] in ("GEOFENCE_ENTER", "GEOFENCE_EXIT")
            ),
            "speed_violation_count": sum(
                1 for a in rows if a["alert_type"] == "SPEED_VIOLATION"
            ),
        },
        "rows": rows,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
