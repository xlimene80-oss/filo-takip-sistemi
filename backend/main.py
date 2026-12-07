from contextlib import asynccontextmanager
from dataclasses import dataclass
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, Depends, HTTPException, Header, Query, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import and_, delete, func, or_, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from pydantic import BaseModel, Field, field_validator
import json
import math
import os
import random
import asyncio
import time
from datetime import datetime, date, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import Point, Polygon
from db import SessionLocal, engine, ensure_utc, run_migrations, to_utc_iso, utcnow
from models import (
    Organization,
    Vehicle,
    DeviceApiKey,
    LiveLocation,
    Driver,
    Geofence,
    VehicleGeofenceState,
    User,
    HistoryRoute,
    Alert,
    AlertRead,
    DrivingEvent,
    AlertSettings,
)
from notifications import is_smtp_configured, schedule_alert_email
from services.alerts import (
    build_alarm_broadcast,
    create_alert_record,
    serialize_alert,
)
from services.location_ingest import (
    MAX_BATCH_SIZE,
    build_ingest_context,
    finalize_ingest,
    get_active_geofences_cached,
    get_alert_settings_cached,
    invalidate_alert_settings_cache,
    invalidate_geofence_cache,
    process_location_batch,
    process_location_update,
    validate_raw_packet,
)
from security import (
    JWT_EXPIRE_SECONDS,
    JWT_REFRESH_EXPIRE_SECONDS,
    create_access_token,
    create_refresh_token,
    decode_access_token,
    decode_refresh_token,
    generate_device_api_key,
    hash_device_api_key,
    hash_password,
    is_development,
    is_legacy_shared_device_key_allowed,
    is_production,
    login_rate_limiter,
    needs_password_rehash,
    validate_security_config,
    verify_device_api_key,
    verify_password,
)
import models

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


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10, max_length=4096)


class LocationUpdate(BaseModel):
    vehicle_id: int
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    speed: float = Field(..., ge=0.0, le=300.0)
    heading: float = Field(default=0.0, ge=0.0, le=360.0)
    ignition: bool
    accuracy: float = Field(..., ge=0.0, le=1000.0)
    is_mock: bool = False
    timestamp: Optional[str] = None


class TrackingPingRequest(BaseModel):
    vehicle_id: int
    event_type: str = Field(default="PING")  # REGION_ENTER, REGION_EXIT, PARK_LOCK, PING
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    speed: float = Field(default=0.0, ge=0.0, le=300.0)
    heading: float = Field(default=0.0, ge=0.0, le=360.0)
    ignition: Optional[bool] = None
    accuracy: float = Field(default=5.0, ge=0.0, le=1000.0)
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
    signal_lost_threshold_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    total_odometer_km: float = Field(default=0.0, ge=0.0, le=10_000_000.0)
    next_maintenance_km: Optional[float] = Field(default=15000.0, ge=0.0, le=10_000_000.0)
    fuel_consumption_per_100km: float = Field(default=8.5, ge=1.0, le=100.0)
    inspection_date: Optional[date] = None
    insurance_date: Optional[date] = None
    inspection_expiry_date: Optional[date] = None
    insurance_expiry_date: Optional[date] = None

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

    @field_validator("inspection_date", "insurance_date", "inspection_expiry_date", "insurance_expiry_date", mode="before")
    @classmethod
    def empty_str_to_none_date(cls, v):
        if v == "" or v is None:
            return None
        return v

    @field_validator("next_maintenance_km", mode="before")
    @classmethod
    def empty_str_to_none_float(cls, v):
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
    signal_lost_threshold_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    total_odometer_km: Optional[float] = Field(default=None, ge=0.0, le=10_000_000.0)
    next_maintenance_km: Optional[float] = Field(default=None, ge=0.0, le=10_000_000.0)
    fuel_consumption_per_100km: Optional[float] = Field(default=None, ge=1.0, le=100.0)
    inspection_date: Optional[date] = None
    insurance_date: Optional[date] = None
    inspection_expiry_date: Optional[date] = None
    insurance_expiry_date: Optional[date] = None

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

    @field_validator("inspection_date", "insurance_date", "inspection_expiry_date", "insurance_expiry_date", mode="before")
    @classmethod
    def empty_str_to_none_date(cls, v):
        if v == "" or v is None:
            return None
        return v

    @field_validator("next_maintenance_km", mode="before")
    @classmethod
    def empty_str_to_none_float(cls, v):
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


class AlertSettingsUpdate(BaseModel):
    default_speed_limit: Optional[float] = Field(default=None, ge=10.0, le=300.0)
    signal_lost_threshold_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    signal_lost_ignition_off_minutes: Optional[int] = Field(default=None, ge=5, le=10080)
    alert_email_to: Optional[str] = Field(default=None, max_length=255)
    whatsapp_manager_phone: Optional[str] = Field(default=None, max_length=32)
    apply_speed_limit_to_all: bool = False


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
        "organization_id": user.organization_id,
        "email": user.email,
        "full_name": user.full_name or user.username or "Kullanıcı",
        "role": user.role or "viewer",
        "is_active": bool(user.is_active),
    }


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_hop = forwarded.split(",")[0].strip()
        if first_hop:
            return first_hop
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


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
    user = (
        db.query(User)
        .options(joinedload(User.organization))
        .filter(User.id == user_id)
        .first()
    )
    if not user or not user.is_active:
        return None
    if user.organization is not None and not user.organization.is_active:
        return None
    token_ver = payload.get("tv")
    if token_ver is None:
        return None
    try:
        if int(token_ver) != int(user.token_version or 1):
            return None
    except (TypeError, ValueError):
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


def require_roles(*allowed_roles: str):
    allowed = set(allowed_roles)

    def _dependency(current_user: User = Depends(get_current_user)) -> User:
        if (current_user.role or "viewer") not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bu işlem için yetkiniz bulunmuyor.",
            )
        return current_user

    return _dependency


require_admin = require_roles("admin")
require_manager = require_roles("admin", "fleet_manager")


@dataclass(frozen=True)
class DeviceAuthContext:
    vehicle_id: Optional[int]
    organization_id: Optional[int]
    key_id: Optional[int] = None
    is_legacy: bool = False


def resolve_device_auth(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> DeviceAuthContext:
    if not x_api_key or not x_api_key.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz veya eksik X-API-Key başlığı.",
        )

    key_hash = hash_device_api_key(x_api_key)
    key_row = (
        db.query(DeviceApiKey)
        .join(Vehicle, Vehicle.id == DeviceApiKey.vehicle_id)
        .join(Organization, Organization.id == DeviceApiKey.organization_id)
        .filter(
            DeviceApiKey.key_hash == key_hash,
            DeviceApiKey.is_active == True,
            Vehicle.deleted_at.is_(None),
            Organization.is_active == True,
        )
        .first()
    )
    if key_row is not None:
        db.execute(
            update(DeviceApiKey)
            .where(DeviceApiKey.id == key_row.id)
            .values(last_used_at=utcnow())
        )
        db.commit()
        return DeviceAuthContext(
            vehicle_id=int(key_row.vehicle_id),
            organization_id=int(key_row.organization_id),
            key_id=int(key_row.id),
            is_legacy=False,
        )

    if is_legacy_shared_device_key_allowed() and verify_device_api_key(x_api_key):
        return DeviceAuthContext(vehicle_id=None, organization_id=None, key_id=None, is_legacy=True)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Geçersiz veya iptal edilmiş cihaz X-API-Key anahtarı.",
    )


# --- Helpers & Serializers ---

def parse_iso_datetime(value: str, field_name: str = "tarih") -> datetime:
    try:
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        dt = datetime.fromisoformat(normalized)
        return ensure_utc(dt)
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
    if days_left <= 7:
        return "critical", days_left
    if days_left <= 30:
        return "expiring", days_left
    return "ok", days_left


def compute_maintenance_status(total_odometer_km: float, next_maintenance_km: Optional[float]):
    if next_maintenance_km is None:
        return "none", None
    remaining = round(float(next_maintenance_km) - float(total_odometer_km or 0.0), 1)
    if remaining < 0:
        return "expired", remaining
    if remaining <= 500:
        return "critical", remaining
    if remaining <= 2000:
        return "expiring", remaining
    return "ok", remaining


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlng / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def accumulate_odometer(
    vehicle: Vehicle,
    prev_lat: Optional[float],
    prev_lng: Optional[float],
    new_lat: Optional[float],
    new_lng: Optional[float],
) -> float:
    """Computes Haversine delta between consecutive GPS points and adds realistic movement to total_odometer_km."""
    if prev_lat is None or prev_lng is None or new_lat is None or new_lng is None:
        return 0.0
    delta_km = haversine_km(float(prev_lat), float(prev_lng), float(new_lat), float(new_lng))
    # Ignore micro-jitter (<5m) and impossible single-ping teleports (>50km)
    if 0.005 <= delta_km <= 50.0:
        vehicle.total_odometer_km = round(float(vehicle.total_odometer_km or 0.0) + delta_km, 3)
        return delta_km
    return 0.0


def get_or_create_alert_settings(db: Session, organization_id: int = 1) -> AlertSettings:
    settings = (
        db.query(AlertSettings)
        .filter(AlertSettings.organization_id == organization_id)
        .order_by(AlertSettings.id.asc())
        .first()
    )
    if not settings:
        settings = AlertSettings(
            organization_id=organization_id,
            default_speed_limit=110.0,
            signal_lost_threshold_minutes=5,
            signal_lost_ignition_off_minutes=60,
            alert_email_to=os.getenv("ALERT_EMAIL_TO", "").strip() or None,
            whatsapp_manager_phone=None,
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def evaluate_driving_events(
    db: Session,
    vehicle: Vehicle,
    prev_speed: Optional[float],
    prev_time: Optional[datetime],
    new_speed: float,
    new_time: datetime,
    lat: Optional[float],
    lng: Optional[float],
    ignition: bool = True,
    settings: Optional[AlertSettings] = None,
) -> List[DrivingEvent]:
    """
    Analyzes sequential GPS pings (Δv / Δt) and speed limits to record DrivingEvent entries:
    - SPEEDING: new_speed > effective speed limit (default 110 km/h)
    - HARSH_BRAKE: sudden speed drop > 15 km/h per second
    - HARSH_ACCEL: sudden speed increase > 12 km/h per second
    - IDLE_LONG: ignition on & speed < 3 km/h for >= 5 minutes
    """
    created: List[DrivingEvent] = []
    driver_name = vehicle.driver.full_name if vehicle.driver else None
    default_limit = float(settings.default_speed_limit) if (settings and settings.default_speed_limit) else 110.0
    speed_limit = float(vehicle.speed_limit) if vehicle.speed_limit is not None else default_limit

    if new_speed > speed_limit:
        ev = DrivingEvent(
            vehicle_id=vehicle.id,
            driver_name=driver_name,
            event_type="SPEEDING",
            speed_kmh=round(float(new_speed), 1),
            lat=lat,
            lng=lng,
            created_at=new_time,
        )
        db.add(ev)
        created.append(ev)
        maps_url = f"https://www.google.com/maps?q={lat},{lng}" if (lat is not None and lng is not None) else "-"
        schedule_alert_email(
            subject=f"[KRİTİK HIZ İHLALİ] {vehicle.plate} ({new_speed:.1f} km/s)",
            body=(
                f"Araç Plakası: {vehicle.plate}\n"
                f"Sürücü: {driver_name or 'Atanmadı'}\n"
                f"Hız: {new_speed:.1f} km/s (Limit: {speed_limit:.0f} km/s)\n"
                f"Zaman (UTC): {to_utc_iso(new_time)}\n"
                f"Konum: {maps_url}\n"
            ),
            recipient_override=settings.alert_email_to if settings else None,
        )

    if prev_speed is not None and prev_time is not None:
        dt_sec = (ensure_utc(new_time) - ensure_utc(prev_time)).total_seconds()
        if 0.5 <= dt_sec <= 60.0:
            dv_per_sec = (float(new_speed) - float(prev_speed)) / dt_sec
            if dv_per_sec <= -15.0:
                ev = DrivingEvent(
                    vehicle_id=vehicle.id,
                    driver_name=driver_name,
                    event_type="HARSH_BRAKE",
                    speed_kmh=round(float(new_speed), 1),
                    lat=lat,
                    lng=lng,
                    created_at=new_time,
                )
                db.add(ev)
                created.append(ev)
            elif dv_per_sec >= 12.0:
                ev = DrivingEvent(
                    vehicle_id=vehicle.id,
                    driver_name=driver_name,
                    event_type="HARSH_ACCEL",
                    speed_kmh=round(float(new_speed), 1),
                    lat=lat,
                    lng=lng,
                    created_at=new_time,
                )
                db.add(ev)
                created.append(ev)
        elif ignition and float(new_speed) < 3.0 and float(prev_speed) < 3.0 and dt_sec >= 300.0:
            ev = DrivingEvent(
                vehicle_id=vehicle.id,
                driver_name=driver_name,
                event_type="IDLE_LONG",
                speed_kmh=round(float(new_speed), 1),
                lat=lat,
                lng=lng,
                created_at=new_time,
            )
            db.add(ev)
            created.append(ev)

    return created


def notify_vehicle_policy_email_if_urgent(vehicle: Vehicle, settings: Optional[AlertSettings] = None):
    insp_status, insp_days = compute_document_status(vehicle.inspection_expiry_date or vehicle.inspection_date)
    ins_status, ins_days = compute_document_status(vehicle.insurance_expiry_date or vehicle.insurance_date)
    maint_status, maint_rem = compute_maintenance_status(vehicle.total_odometer_km or 0.0, vehicle.next_maintenance_km)
    warnings = []
    if ins_status in ("expired", "critical"):
        warnings.append(f"Sigorta: {'Süresi Doldu' if ins_status == 'expired' else f'{ins_days} gün kaldı'}")
    if insp_status in ("expired", "critical"):
        warnings.append(f"Muayene: {'Süresi Doldu' if insp_status == 'expired' else f'{insp_days} gün kaldı'}")
    if maint_status in ("expired", "critical"):
        warnings.append(f"Bakım KM: {maint_rem} km kaldı")
    if warnings:
        schedule_alert_email(
            subject=f"[BAKIM / POLİÇE UYARISI] {vehicle.plate}",
            body=(
                f"Araç: {vehicle.plate} ({vehicle.brand} {vehicle.model})\n"
                f"Uyarılar:\n- " + "\n- ".join(warnings) + "\n"
            ),
            recipient_override=settings.alert_email_to if settings else None,
            vehicle_id=vehicle.id,
            alert_type="POLICY_WARNING",
        )


def serialize_vehicle(v: Vehicle, *, mask_pii: bool = False) -> dict:
    loc = v.live_location
    driver = v.driver
    insp_dt = v.inspection_expiry_date or v.inspection_date
    ins_dt = v.insurance_expiry_date or v.insurance_date
    insp_status, insp_days = compute_document_status(insp_dt)
    ins_status, ins_days = compute_document_status(ins_dt)
    odo_km = round(float(v.total_odometer_km or 0.0), 2)
    next_maint = round(float(v.next_maintenance_km), 1) if v.next_maintenance_km is not None else None
    maint_status, maint_remaining = compute_maintenance_status(odo_km, next_maint)
    fuel_rate = round(float(v.fuel_consumption_per_100km or 8.5), 2)
    return {
        "id": v.id,
        "plate": v.plate,
        "brand": v.brand,
        "model": v.model,
        "year": v.year,
        "status": v.status,
        "speed_limit": float(v.speed_limit) if v.speed_limit is not None else 110.0,
        "signal_lost_threshold_minutes": v.signal_lost_threshold_minutes,
        "total_odometer_km": odo_km,
        "next_maintenance_km": next_maint,
        "maintenance_remaining_km": maint_remaining,
        "maintenance_status": maint_status,
        "fuel_consumption_per_100km": fuel_rate,
        "inspection_date": insp_dt.isoformat() if insp_dt else None,
        "insurance_date": ins_dt.isoformat() if ins_dt else None,
        "inspection_expiry_date": insp_dt.isoformat() if insp_dt else None,
        "insurance_expiry_date": ins_dt.isoformat() if ins_dt else None,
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
        "last_updated": to_utc_iso(loc.last_updated) if (loc and loc.last_updated) else None,
        "driver": driver.full_name if driver else None,
        "driver_id": driver.id if driver else None,
        "driver_phone": None if mask_pii else (driver.phone if driver else None),
    }


def serialize_driver(d: Driver, *, mask_pii: bool = False) -> dict:
    return {
        "id": d.id,
        "full_name": d.full_name,
        "phone": None if mask_pii else d.phone,
        "license_no": None if mask_pii else d.license_no,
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
        "created_at": to_utc_iso(g.created_at) if g.created_at else None,
    }


def build_shapely_polygon(coords: list) -> Optional[Polygon]:
    if not coords or len(coords) < 3:
        return None
    # Coordinates are stored as [latitude, longitude]; Shapely uses (x=longitude, y=latitude)
    polygon_coords = [(float(c[1]), float(c[0])) for c in coords]
    poly = Polygon(polygon_coords)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return poly if not poly.is_empty else None


def get_fleet_data_sync(
    db: Session,
    organization_id: int = 1,
    *,
    mask_pii: bool = False,
) -> List[dict]:
    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.organization_id == organization_id, Vehicle.deleted_at.is_(None))
        .order_by(Vehicle.id.asc())
        .all()
    )
    return [serialize_vehicle(v, mask_pii=mask_pii) for v in vehicles]


def get_geofences_sync(
    db: Session,
    organization_id: int = 1,
    active_only: bool = True,
) -> List[dict]:
    if active_only:
        return [
            {
                "id": gf["id"],
                "name": gf["name"],
                "coordinates": gf["coordinates"],
                "is_active": gf["is_active"],
                "created_at": gf["created_at"],
            }
            for gf in get_active_geofences_cached(db, organization_id)
        ]
    geofences = (
        db.query(Geofence)
        .filter(Geofence.organization_id == organization_id)
        .order_by(Geofence.id.asc())
        .all()
    )
    return [serialize_geofence(g) for g in geofences]


def _mask_snapshot_for_viewer(snapshot: dict) -> dict:
    masked_vehicles = [
        {**v, "driver_phone": None}
        for v in snapshot.get("vehicles", [])
    ]
    return {**snapshot, "vehicles": masked_vehicles}


# --- Connection Manager & Single Background Fleet Broadcaster ---

WS_SEND_TIMEOUT_SECONDS = max(0.2, float(os.getenv("WS_SEND_TIMEOUT_SECONDS", "2.0")))
WS_SNAPSHOT_INTERVAL_SECONDS = max(0.2, float(os.getenv("WS_SNAPSHOT_INTERVAL_SECONDS", "2.0")))
WS_TOKEN_REVALIDATE_SECONDS = max(1.0, float(os.getenv("WS_TOKEN_REVALIDATE_SECONDS", "30.0")))
HEARTBEAT_ADVISORY_LOCK_ID = 74190231


def should_run_background_tasks() -> bool:
    raw = (os.getenv("RUN_BACKGROUND_TASKS") or "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[WebSocket, dict] = {}
        self._last_snapshot_by_org: Dict[int, Tuple[float, dict]] = {}

    def has_connections(self) -> bool:
        return bool(self.active_connections)

    def active_organization_ids(self) -> List[int]:
        return sorted(
            {
                int(meta.get("organization_id", 1))
                for meta in self.active_connections.values()
            }
        )

    async def connect(
        self,
        websocket: WebSocket,
        token: Optional[str] = None,
        user_id: Optional[int] = None,
        organization_id: int = 1,
        role: str = "viewer",
        token_version: int = 1,
    ):
        await websocket.accept()
        self.active_connections[websocket] = {
            "token": token,
            "user_id": user_id,
            "organization_id": int(organization_id),
            "role": role or "viewer",
            "token_version": int(token_version or 1),
            "last_verified_mono": time.monotonic(),
        }

    def disconnect(self, websocket: WebSocket):
        self.active_connections.pop(websocket, None)

    async def _send_with_timeout(self, websocket: WebSocket, message: dict) -> bool:
        try:
            await asyncio.wait_for(websocket.send_json(message), timeout=WS_SEND_TIMEOUT_SECONDS)
            return True
        except Exception:
            self.disconnect(websocket)
            try:
                await asyncio.wait_for(websocket.close(code=1008, reason="Slow or closed connection"), timeout=0.5)
            except Exception:
                pass
            return False

    async def broadcast(self, message: dict, organization_id: Optional[int] = None):
        target_org = organization_id
        if target_org is None and "_organization_id" in message:
            target_org = message.get("_organization_id")

        if "_organization_id" in message:
            clean_message = {k: v for k, v in message.items() if k != "_organization_id"}
        else:
            clean_message = message

        connections = [
            ws
            for ws, meta in list(self.active_connections.items())
            if target_org is None or int(meta.get("organization_id", 1)) == int(target_org)
        ]
        if not connections:
            return
        await asyncio.gather(
            *(self._send_with_timeout(conn, clean_message) for conn in connections),
            return_exceptions=True,
        )

    async def broadcast_fleet_snapshot(self, organization_id: int, snapshot: dict):
        full_sockets = []
        viewer_sockets = []
        for ws, meta in list(self.active_connections.items()):
            if int(meta.get("organization_id", 1)) != int(organization_id):
                continue
            if meta.get("role") == "viewer":
                viewer_sockets.append(ws)
            else:
                full_sockets.append(ws)

        tasks = [self._send_with_timeout(ws, snapshot) for ws in full_sockets]
        if viewer_sockets:
            masked = _mask_snapshot_for_viewer(snapshot)
            tasks.extend(self._send_with_timeout(ws, masked) for ws in viewer_sockets)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def disconnect_unauthorized(self, sockets: List[WebSocket]):
        for ws in sockets:
            self.disconnect(ws)
            try:
                await asyncio.wait_for(
                    ws.close(code=4401, reason="Token expired, revoked, or user inactive"),
                    timeout=0.5,
                )
            except Exception:
                pass

    def get_cached_snapshot(self, organization_id: int = 1, max_age_seconds: float = 1.0) -> Optional[dict]:
        entry = self._last_snapshot_by_org.get(int(organization_id))
        if entry is not None and (time.monotonic() - entry[0]) < max_age_seconds:
            return entry[1]
        return None

    def set_cached_snapshot(self, organization_id: int, snapshot: dict) -> None:
        self._last_snapshot_by_org[int(organization_id)] = (time.monotonic(), snapshot)


manager = ConnectionManager()


def _build_fleet_snapshots_and_check_users(
    org_ids: List[int],
    user_ids_to_verify: List[int],
) -> Tuple[Dict[int, dict], Dict[int, Tuple[bool, int, int]]]:
    """
    Runs in threadpool: prepares one fleet snapshot per active organization
    and optionally revalidates active users + token_version in 1 batch query.
    """
    db = SessionLocal()
    try:
        ts_iso = to_utc_iso(utcnow())
        snapshots: Dict[int, dict] = {}
        for oid in org_ids:
            fleet_data = get_fleet_data_sync(db, organization_id=oid, mask_pii=False)
            geofences = get_geofences_sync(db, organization_id=oid, active_only=True)
            snapshots[oid] = {
                "type": "fleet_update",
                "timestamp": ts_iso,
                "vehicles": fleet_data,
                "geofences": geofences,
            }

        user_states: Dict[int, Tuple[bool, int, int]] = {}
        if user_ids_to_verify:
            rows = (
                db.query(User.id, User.is_active, User.token_version, User.organization_id, Organization.is_active)
                .join(Organization, Organization.id == User.organization_id)
                .filter(User.id.in_(user_ids_to_verify))
                .all()
            )
            for uid, u_active, t_ver, org_id, org_active in rows:
                user_states[int(uid)] = (bool(u_active) and bool(org_active), int(t_ver or 1), int(org_id))
        return snapshots, user_states
    finally:
        db.close()


async def run_ws_snapshot_broadcaster():
    """
    Single background broadcaster: builds fleet snapshot at most once every 2s per active org
    ONLY when >= 1 WebSocket client is connected, revalidates tokens + token_version periodically,
    and fans out concurrently with per-client send timeouts and viewer PII masking.
    """
    try:
        while True:
            await asyncio.sleep(WS_SNAPSHOT_INTERVAL_SECONDS)
            if not manager.has_connections():
                continue

            now_mono = time.monotonic()
            expired_sockets: List[WebSocket] = []
            due_for_db_check: List[Tuple[WebSocket, int, int]] = []

            for ws, meta in list(manager.active_connections.items()):
                if (now_mono - meta["last_verified_mono"]) >= WS_TOKEN_REVALIDATE_SECONDS:
                    payload = decode_access_token(meta.get("token") or "")
                    if not payload:
                        expired_sockets.append(ws)
                        continue
                    try:
                        uid = int(payload.get("sub"))
                        tv = int(payload.get("tv"))
                    except (TypeError, ValueError):
                        expired_sockets.append(ws)
                        continue
                    due_for_db_check.append((ws, uid, tv))

            if expired_sockets:
                await manager.disconnect_unauthorized(expired_sockets)
                if not manager.has_connections():
                    continue

            active_orgs = manager.active_organization_ids()
            uids_to_check = sorted({uid for _, uid, _ in due_for_db_check})
            try:
                snapshots_by_org, user_states = await asyncio.to_thread(
                    _build_fleet_snapshots_and_check_users,
                    active_orgs,
                    uids_to_check,
                )
            except Exception as exc:
                print(f"WebSocket broadcaster snapshot error: {exc}")
                continue

            if due_for_db_check:
                inactive_sockets: List[WebSocket] = []
                for ws, uid, token_tv in due_for_db_check:
                    state = user_states.get(uid)
                    if state is None or not state[0] or state[1] != token_tv:
                        inactive_sockets.append(ws)
                    elif ws in manager.active_connections:
                        manager.active_connections[ws]["last_verified_mono"] = now_mono
                if inactive_sockets:
                    await manager.disconnect_unauthorized(inactive_sockets)

            if manager.has_connections():
                for oid, snapshot in snapshots_by_org.items():
                    manager.set_cached_snapshot(oid, snapshot)
                    await manager.broadcast_fleet_snapshot(oid, snapshot)
    except asyncio.CancelledError:
        pass


# --- App Lifespan & Heartbeat Monitor ---

def check_stale_heartbeats_sync(db: Session, now_override: Optional[datetime] = None) -> List[dict]:
    """
    Checks stale vehicle heartbeats safely across multiple workers/instances:
    - Uses LiveLocation.last_seen_at (falling back to last_updated for legacy rows).
    - Monitors all active (non-deleted) vehicles EXCEPT parked ignition-off (status == 'stopped' & ignition == False).
    - Uses per-vehicle signal_lost_threshold_minutes or AlertSettings default (5 min),
      and a longer threshold when ignition is False (AlertSettings.signal_lost_ignition_off_minutes, default 60 min).
    - Emits SIGNAL_LOST once per outage via LiveLocation.signal_lost_at + create_alert_record dedupe.
    """
    is_postgres = db.get_bind().dialect.name == "postgresql"
    if is_postgres:
        locked = db.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_id)"),
            {"lock_id": HEARTBEAT_ADVISORY_LOCK_ID},
        ).scalar()
        if not locked:
            return []

    now = ensure_utc(now_override) if now_override is not None else utcnow()

    # Exclude only parked ignition-off vehicles (status == 'stopped' AND ignition IS FALSE)
    parked_ignition_off = and_(Vehicle.status == "stopped", LiveLocation.ignition == False)
    query = (
        db.query(
            Vehicle.id,
            Vehicle.organization_id,
            Vehicle.plate,
            Vehicle.status,
            Vehicle.signal_lost_threshold_minutes,
            LiveLocation.ignition,
            LiveLocation.last_seen_at,
            LiveLocation.last_updated,
        )
        .join(LiveLocation, LiveLocation.vehicle_id == Vehicle.id)
        .filter(
            Vehicle.deleted_at.is_(None),
            LiveLocation.signal_lost_at.is_(None),
            ~parked_ignition_off,
            or_(LiveLocation.last_seen_at.isnot(None), LiveLocation.last_updated.isnot(None)),
        )
    )
    if is_postgres:
        query = query.with_for_update(of=LiveLocation, skip_locked=True)

    candidates = query.all()
    if not candidates:
        return []

    settings_by_org: Dict[int, Any] = {}
    pending_broadcasts: List[dict] = []
    for vid, org_id, plate, v_status, veh_threshold, ignition, last_seen_at, last_updated in candidates:
        last_seen = ensure_utc(last_seen_at or last_updated)
        if last_seen is None:
            continue

        org_key = int(org_id or 1)
        org_settings = settings_by_org.get(org_key)
        if org_settings is None:
            org_settings = get_alert_settings_cached(db, org_key)
            settings_by_org[org_key] = org_settings

        default_threshold_min = max(1, int(org_settings.signal_lost_threshold_minutes or 5))
        ignition_off_threshold_min = max(
            default_threshold_min,
            int(org_settings.signal_lost_ignition_off_minutes or 60),
        )

        base_min = max(1, int(veh_threshold)) if veh_threshold is not None else default_threshold_min
        if ignition is False:
            threshold_min = max(base_min, ignition_off_threshold_min)
        else:
            threshold_min = base_min

        if (now - last_seen) < timedelta(minutes=threshold_min):
            continue

        # Atomically claim SIGNAL_LOST transition on live_locations so concurrent workers never duplicate
        loc_res = db.execute(
            update(LiveLocation)
            .where(
                LiveLocation.vehicle_id == vid,
                LiveLocation.signal_lost_at.is_(None),
            )
            .values(signal_lost_at=now)
        )
        if loc_res.rowcount != 1:
            continue

        db.execute(
            update(Vehicle)
            .where(Vehicle.id == vid, Vehicle.deleted_at.is_(None))
            .values(status="alarm")
        )

        alert = create_alert_record(
            db=db,
            vehicle_id=vid,
            plate=plate,
            alert_type="SIGNAL_LOST",
            severity="CRITICAL",
            message=f"{plate} aracından {threshold_min} dakikadan uzun süredir GPS sinyali alınamıyor.",
            organization_id=org_key,
            created_at=now,
            dedupe_window_seconds=float(threshold_min * 60),
        )
        if alert is not None:
            pending_broadcasts.append(
                build_alarm_broadcast(alert, title="Sinyal Kaybı (Heartbeat)")
            )

    if pending_broadcasts:
        db.commit()
    else:
        db.rollback()

    return pending_broadcasts


async def check_stale_heartbeats(db: Session) -> List[dict]:
    return check_stale_heartbeats_sync(db)


def _run_heartbeat_cycle_sync() -> List[dict]:
    db = SessionLocal()
    try:
        return check_stale_heartbeats_sync(db)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


async def monitor_heartbeats():
    try:
        while True:
            await asyncio.sleep(60)
            try:
                broadcasts = await asyncio.to_thread(_run_heartbeat_cycle_sync)
                for payload in broadcasts:
                    await manager.broadcast(payload)
            except Exception as e:
                print(f"Heartbeat monitor error: {e}")
    except asyncio.CancelledError:
        pass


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
    if is_production():
        raise RuntimeError("Simülasyon production ortamında devre dışıdır.")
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
            geofence_data.append(
                {"id": g.id, "organization_id": g.organization_id, "name": g.name, "polygon": poly}
            )

    now = utcnow()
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
                device_time=now,
                last_seen_at=now,
                ignition_changed_at=now,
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
            old_lat, old_lng = float(loc.latitude), float(loc.longitude)
            new_lat, new_lng = _move_geo_point(old_lat, old_lng, loc.speed, loc.heading, 12.0)
            loc.latitude = max(36.98, min(37.18, new_lat))
            loc.longitude = max(37.30, min(37.56, new_lng))
            accumulate_odometer(v, old_lat, old_lng, loc.latitude, loc.longitude)

        loc.device_time = now
        loc.last_seen_at = now
        loc.last_updated = now

        # Real Geofence transition check (enter/exit only — scoped to vehicle's organization)
        new_point = Point(float(loc.longitude), float(loc.latitude))
        for gf in geofence_data:
            if gf["organization_id"] != v.organization_id:
                continue
            was_inside = bool(prev_point and gf["polygon"].contains(prev_point))
            is_inside = gf["polygon"].contains(new_point)

            if not was_inside and is_inside:
                alert = create_alert_record(
                    db=db,
                    vehicle_id=v.id,
                    geofence_id=gf["id"],
                    plate=v.plate,
                    alert_type="GEOFENCE_ENTER",
                    severity="INFO",
                    message=f"{v.plate} aracı '{gf['name']}' bölgesine giriş yaptı.",
                    organization_id=v.organization_id,
                )
                if alert is not None:
                    pending_broadcasts.append(
                        build_alarm_broadcast(alert, title="Bölgeye Giriş (Geofence)", geofence_name=gf["name"])
                    )
            elif was_inside and not is_inside:
                alert = create_alert_record(
                    db=db,
                    vehicle_id=v.id,
                    geofence_id=gf["id"],
                    plate=v.plate,
                    alert_type="GEOFENCE_EXIT",
                    severity="WARNING",
                    message=f"{v.plate} aracı '{gf['name']}' bölgesinden çıkış yaptı.",
                    organization_id=v.organization_id,
                )
                if alert is not None:
                    pending_broadcasts.append(
                        build_alarm_broadcast(alert, title="Bölgeden Çıkış (Geofence)", geofence_name=gf["name"])
                    )

        # Save history point every 2nd tick so History Replay & Reports populate smoothly without bloating DB
        if simulation_tick_counter % 2 == 1:
            db.add(
                HistoryRoute(
                    vehicle_id=v.id,
                    latitude=loc.latitude,
                    longitude=loc.longitude,
                    speed=loc.speed,
                    heading=loc.heading,
                    accuracy=loc.accuracy,
                    ignition=loc.ignition,
                    is_mock=loc.is_mock,
                    recorded_at=now,
                    received_at=now,
                )
            )

    db.commit()
    return pending_broadcasts


async def run_simulation_loop():
    global simulation_running
    if is_production():
        simulation_running = False
        return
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
    validate_security_config()
    if os.getenv("SKIP_STARTUP_MIGRATIONS", "").strip() != "1":
        run_migrations()

    bg_tasks: List[asyncio.Task] = []
    if should_run_background_tasks():
        bg_tasks.append(asyncio.create_task(monitor_heartbeats()))
        bg_tasks.append(asyncio.create_task(run_ws_snapshot_broadcaster()))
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
        for task in bg_tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


_is_prod = is_production()
app = FastAPI(
    title="Filo Takip Sistemi SaaS API",
    lifespan=lifespan,
    docs_url=None if _is_prod else "/docs",
    redoc_url=None if _is_prod else "/redoc",
    openapi_url=None if _is_prod else "/openapi.json",
)

# Strict CORS configuration: explicit FRONTEND_URL origins only (+ localhost only in development)
allowed_origins: List[str] = []
if is_development():
    allowed_origins.extend(
        [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ]
    )
extra_frontend = os.getenv("FRONTEND_URL", "").strip()
if extra_frontend:
    for origin in extra_frontend.split(","):
        cleaned = origin.strip().rstrip("/")
        if cleaned and cleaned not in allowed_origins:
            allowed_origins.append(cleaned)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    expose_headers=[
        "Retry-After",
        "X-History-Sampled",
        "X-History-Truncated",
        "X-History-Total-Count",
        "X-History-Returned-Count",
    ],
)


# --- Public Health & Landing Summary ---

@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/api/public/summary")
def get_public_summary():
    """Anonymous service health summary for the SaaS Landing Page (zero fleet/DB telemetry leaked)."""
    return {
        "status": "ok",
        "uptime_pct": 99.9,
    }


# --- Authentication API ---

def _issue_auth_tokens(user: User) -> dict:
    claims = {
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "org": user.organization_id,
        "tv": int(user.token_version or 1),
    }
    access_token = create_access_token(claims)
    refresh_token = create_refresh_token(claims)
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_EXPIRE_SECONDS,
        "refresh_expires_in": JWT_REFRESH_EXPIRE_SECONDS,
        "user": serialize_user(user),
    }


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    client_ip = _extract_client_ip(request)
    locked_for = login_rate_limiter.check_locked(client_ip, payload.email)
    if locked_for is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Çok fazla başarısız giriş denemesi. Lütfen daha sonra tekrar deneyin.",
            headers={"Retry-After": str(locked_for)},
        )

    user = (
        db.query(User)
        .options(joinedload(User.organization))
        .filter(User.email == payload.email)
        .first()
    )
    if not user or not verify_password(payload.password, user.hashed_password):
        lockout_sec = login_rate_limiter.record_failure(client_ip, payload.email)
        if lockout_sec is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Çok fazla başarısız giriş denemesi. Hesap geçici olarak kilitlendi.",
                headers={"Retry-After": str(lockout_sec)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="E-posta veya şifre hatalı.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Kullanıcı hesabı pasif durumda.",
        )
    if user.organization is not None and not user.organization.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bağlı organizasyon pasif durumda.",
        )

    login_rate_limiter.record_success(client_ip, payload.email)

    # Transparently upgrade legacy PBKDF2 iteration counts (e.g. 120k -> 600k) on successful login
    if needs_password_rehash(user.hashed_password):
        user.hashed_password = hash_password(payload.password)
        db.commit()

    return _issue_auth_tokens(user)


@app.post("/api/auth/refresh")
def refresh_tokens(payload: RefreshTokenRequest, db: Session = Depends(get_db)):
    claims = decode_refresh_token(payload.refresh_token)
    if not claims:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz veya süresi dolmuş yenileme anahtarı (refresh token).",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        user_id = int(claims.get("sub"))
        token_ver = int(claims.get("tv"))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz yenileme anahtarı.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = (
        db.query(User)
        .options(joinedload(User.organization))
        .filter(User.id == user_id)
        .first()
    )
    if (
        not user
        or not user.is_active
        or (user.organization is not None and not user.organization.is_active)
        or int(user.token_version or 1) != token_ver
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Oturum iptal edilmiş veya kullanıcı pasif durumda.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return _issue_auth_tokens(user)


@app.post("/api/auth/logout")
def logout(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revokes all active access and refresh tokens for the authenticated user."""
    current_user.token_version = int(current_user.token_version or 1) + 1
    db.commit()
    return {"status": "ok"}


@app.post("/api/users/{user_id}/revoke-tokens")
def admin_revoke_user_tokens(
    user_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Admin-only: immediately revokes all active tokens for a user within the same organization."""
    target = (
        db.query(User)
        .filter(User.id == user_id, User.organization_id == current_user.organization_id)
        .first()
    )
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Kullanıcı bulunamadı.")
    target.token_version = int(target.token_version or 1) + 1
    db.commit()
    return {
        "status": "ok",
        "user_id": target.id,
        "token_version": target.token_version,
    }


@app.get("/api/auth/me")
def auth_me(current_user: User = Depends(get_current_user)):
    return serialize_user(current_user)


# --- Protected WebSocket (/ws/tracking?token=...) ---

def _authenticate_ws_token_sync(token: Optional[str]) -> Optional[dict]:
    db = SessionLocal()
    try:
        user = get_user_from_token(token, db)
        if not user:
            return None
        return {
            "user_id": int(user.id),
            "organization_id": int(user.organization_id),
            "role": user.role or "viewer",
            "token_version": int(user.token_version or 1),
        }
    finally:
        db.close()


@app.websocket("/ws/tracking")
async def websocket_endpoint(
    websocket: WebSocket,
    token: Optional[str] = Query(default=None),
):
    auth_info = await asyncio.to_thread(_authenticate_ws_token_sync, token)
    if auth_info is None:
        await websocket.close(code=4401, reason="Unauthorized")
        return

    org_id = auth_info["organization_id"]
    role = auth_info["role"]
    await manager.connect(
        websocket,
        token=token,
        user_id=auth_info["user_id"],
        organization_id=org_id,
        role=role,
        token_version=auth_info["token_version"],
    )
    try:
        # Reuse recent per-org snapshot (<1s) so bursts of simultaneous connects share one DB query
        initial_snapshot = manager.get_cached_snapshot(organization_id=org_id, max_age_seconds=1.0)
        if initial_snapshot is None:
            snaps, _ = await asyncio.to_thread(_build_fleet_snapshots_and_check_users, [org_id], [])
            initial_snapshot = snaps[org_id]
            manager.set_cached_snapshot(org_id, initial_snapshot)
        outgoing = _mask_snapshot_for_viewer(initial_snapshot) if role == "viewer" else initial_snapshot
        ok = await manager._send_with_timeout(websocket, outgoing)
        if not ok:
            return

        # Keep socket open cleanly while the single background broadcaster pushes org-scoped snapshots
        while websocket in manager.active_connections:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


# --- Device Endpoints (Protected by per-vehicle X-API-Key) ---

@app.get("/api/device/vehicles")
def get_device_vehicles(
    device_auth: DeviceAuthContext = Depends(resolve_device_auth),
    db: Session = Depends(get_db),
):
    """
    Lightweight vehicle info for the mobile driver terminal (/driver).
    Per-vehicle API keys receive ONLY their own bound vehicle (never the full fleet).
    """
    query = db.query(Vehicle).filter(Vehicle.deleted_at.is_(None))
    if device_auth.vehicle_id is not None:
        query = query.filter(
            Vehicle.id == device_auth.vehicle_id,
            Vehicle.organization_id == device_auth.organization_id,
        )
    vehicles = query.order_by(Vehicle.id.asc()).all()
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


def _ingest_ping_sync(payload_dict: dict, device_auth: DeviceAuthContext) -> Tuple[dict, List[dict]]:
    now = utcnow()
    pkt, err_res = validate_raw_packet(
        payload_dict,
        index=0,
        server_now=now,
        is_ping=True,
    )
    if err_res is not None or pkt is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Geçersiz konum paketi: {err_res.reason if err_res else 'invalid_payload'}",
        )

    if device_auth.vehicle_id is not None and pkt.vehicle_id != device_auth.vehicle_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bu cihaz anahtarı yalnızca kendi aracı adına konum gönderebilir.",
        )

    db = SessionLocal()
    try:
        ctx = build_ingest_context(
            db,
            [pkt],
            server_now=now,
            organization_id=device_auth.organization_id,
            allowed_vehicle_id=device_auth.vehicle_id,
        )
        vehicle = ctx.vehicles.get(pkt.vehicle_id)
        if not vehicle:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

        result = process_location_update(db, pkt, ctx, server_now=now)
        finalize_ingest(db, ctx)

        parked_coords = (
            {"latitude": result.resolved_lat, "longitude": result.resolved_lng}
            if (pkt.is_park_event and result.resolved_lat is not None and result.resolved_lng is not None)
            else None
        )
        response = {
            "status": "ok",
            "vehicle_id": vehicle.id,
            "plate": vehicle.plate,
            "event_type": pkt.event_type,
            "vehicle_status": result.vehicle_status or vehicle.status,
            "ignition": pkt.ignition if result.ignition is None else result.ignition,
            "parked_coords": parked_coords,
            "ingest_status": result.status,
            "reason": result.reason,
        }
        return response, ctx.pending_broadcasts
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@app.post("/api/tracking/ping")
async def receive_tracking_ping(
    payload: TrackingPingRequest,
    device_auth: DeviceAuthContext = Depends(resolve_device_auth),
):
    """
    24/7 iBeacon cross-platform ping & region event endpoint (Android + iOS).
    Offloads sync DB work to threadpool and broadcasts alarms asynchronously.
    """
    response, broadcasts = await run_in_threadpool(_ingest_ping_sync, payload.model_dump(), device_auth)
    for broadcast_payload in broadcasts:
        await manager.broadcast(broadcast_payload)
    return response


def _ingest_batch_sync(updates: List[Any], device_auth: DeviceAuthContext) -> Tuple[dict, List[dict]]:
    db = SessionLocal()
    try:
        return process_location_batch(
            db,
            updates,
            organization_id=device_auth.organization_id,
            allowed_vehicle_id=device_auth.vehicle_id,
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@app.post("/api/locations/batch")
async def receive_location_batch(
    updates: List[Any],
    device_auth: DeviceAuthContext = Depends(resolve_device_auth),
):
    if len(updates) > MAX_BATCH_SIZE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tek batch en fazla {MAX_BATCH_SIZE} paket içerebilir.",
        )

    response_payload, pending_broadcasts = await run_in_threadpool(_ingest_batch_sync, updates, device_auth)
    for payload in pending_broadcasts:
        await manager.broadcast(payload)

    return response_payload


# --- Live Demo Simulation API (JWT Protected, Development Only) ---

def require_simulation_enabled() -> None:
    if is_production():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Simülasyon production ortamında devre dışıdır.",
        )


@app.get("/api/simulation/status")
async def get_simulation_status(
    _: User = Depends(get_current_user),
    __: None = Depends(require_simulation_enabled),
):
    return {"running": bool(simulation_running)}


@app.post("/api/simulation/toggle")
async def toggle_simulation(
    payload: Optional[SimulationToggleRequest] = None,
    _: User = Depends(require_admin),
    __: None = Depends(require_simulation_enabled),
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


# --- Alerts API (JWT Protected, Org-Scoped, Per-User Read Status via alert_reads) ---

def _count_user_unread_alerts(db: Session, user_id: int, organization_id: int) -> int:
    return (
        db.query(func.count(Alert.id))
        .outerjoin(
            AlertRead,
            and_(AlertRead.alert_id == Alert.id, AlertRead.user_id == user_id),
        )
        .filter(
            Alert.organization_id == organization_id,
            AlertRead.alert_id.is_(None),
        )
        .scalar()
        or 0
    )


@app.get("/api/alerts")
def get_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    alert_type: Optional[str] = Query(default=None),
    unread_only: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = (
        db.query(Alert, AlertRead.alert_id)
        .outerjoin(
            AlertRead,
            and_(AlertRead.alert_id == Alert.id, AlertRead.user_id == current_user.id),
        )
        .filter(Alert.organization_id == current_user.organization_id)
    )
    if alert_type:
        query = query.filter(Alert.alert_type == alert_type)
    if unread_only:
        query = query.filter(AlertRead.alert_id.is_(None))

    rows = query.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit).all()
    unread_count = _count_user_unread_alerts(db, current_user.id, current_user.organization_id)
    return {
        "unread_count": unread_count,
        "alerts": [serialize_alert(alert, is_read=(read_alert_id is not None)) for alert, read_alert_id in rows],
    }


@app.patch("/api/alerts/read-all")
def mark_all_alerts_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    unread_ids = [
        row[0]
        for row in (
            db.query(Alert.id)
            .outerjoin(
                AlertRead,
                and_(AlertRead.alert_id == Alert.id, AlertRead.user_id == current_user.id),
            )
            .filter(
                Alert.organization_id == current_user.organization_id,
                AlertRead.alert_id.is_(None),
            )
            .all()
        )
    ]
    now = utcnow()
    for aid in unread_ids:
        try:
            with db.begin_nested():
                db.add(AlertRead(alert_id=aid, user_id=current_user.id, read_at=now))
                db.flush()
        except IntegrityError:
            pass
    db.commit()
    return {"status": "ok", "updated": len(unread_ids), "unread_count": 0}


@app.patch("/api/alerts/{alert_id}/read")
def mark_alert_read(
    alert_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    alert = (
        db.query(Alert)
        .filter(Alert.id == alert_id, Alert.organization_id == current_user.organization_id)
        .first()
    )
    if not alert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alarm kaydı bulunamadı.")

    existing_read = (
        db.query(AlertRead)
        .filter(AlertRead.alert_id == alert_id, AlertRead.user_id == current_user.id)
        .first()
    )
    if not existing_read:
        try:
            with db.begin_nested():
                db.add(AlertRead(alert_id=alert_id, user_id=current_user.id, read_at=utcnow()))
                db.flush()
        except IntegrityError:
            pass
    db.commit()
    unread_count = _count_user_unread_alerts(db, current_user.id, current_user.organization_id)
    return {"status": "ok", "alert": serialize_alert(alert, is_read=True), "unread_count": unread_count}


# --- Vehicles CRUD, Per-Vehicle Device Keys & History Replay (JWT Protected, Org-Scoped) ---

@app.get("/api/vehicles")
def get_vehicles(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_fleet_data_sync(
        db,
        organization_id=current_user.organization_id,
        mask_pii=(current_user.role == "viewer"),
    )


@app.get("/api/vehicles/archived")
def get_archived_vehicles(
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Lists soft-deleted (archived) vehicles for admin review or confirmed purge."""
    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.isnot(None),
        )
        .order_by(Vehicle.deleted_at.desc(), Vehicle.id.asc())
        .all()
    )
    results = []
    for v in vehicles:
        item = serialize_vehicle(v)
        item["deleted_at"] = to_utc_iso(v.deleted_at) if v.deleted_at else None
        results.append(item)
    return results


@app.get("/api/vehicles/{vehicle_id}")
def get_vehicle(
    vehicle_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")
    return serialize_vehicle(vehicle, mask_pii=(current_user.role == "viewer"))


@app.post("/api/vehicles", status_code=status.HTTP_201_CREATED)
def create_vehicle(
    payload: VehicleCreate,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    existing = (
        db.query(Vehicle)
        .filter(
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.plate == payload.plate,
        )
        .first()
    )
    if existing:
        if existing.deleted_at is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"'{payload.plate}' plakalı araç arşivde (silinmiş) durumda.",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{payload.plate}' plakalı araç zaten kayıtlı.",
        )

    insp_dt = payload.inspection_expiry_date or payload.inspection_date
    ins_dt = payload.insurance_expiry_date or payload.insurance_date
    vehicle = Vehicle(
        organization_id=current_user.organization_id,
        plate=payload.plate,
        brand=payload.brand,
        model=payload.model,
        year=payload.year,
        status=payload.status,
        speed_limit=payload.speed_limit,
        signal_lost_threshold_minutes=payload.signal_lost_threshold_minutes,
        total_odometer_km=payload.total_odometer_km,
        next_maintenance_km=payload.next_maintenance_km,
        fuel_consumption_per_100km=payload.fuel_consumption_per_100km,
        inspection_date=insp_dt,
        insurance_date=ins_dt,
        inspection_expiry_date=insp_dt,
        insurance_expiry_date=ins_dt,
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
def update_vehicle(
    vehicle_id: int,
    payload: VehicleUpdate,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    if payload.plate is not None and payload.plate != vehicle.plate:
        collision = (
            db.query(Vehicle)
            .filter(
                Vehicle.organization_id == current_user.organization_id,
                Vehicle.plate == payload.plate,
                Vehicle.id != vehicle_id,
            )
            .first()
        )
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
    if "signal_lost_threshold_minutes" in payload.model_fields_set:
        vehicle.signal_lost_threshold_minutes = payload.signal_lost_threshold_minutes
    if payload.total_odometer_km is not None:
        vehicle.total_odometer_km = payload.total_odometer_km
    if payload.fuel_consumption_per_100km is not None:
        vehicle.fuel_consumption_per_100km = payload.fuel_consumption_per_100km
    if "inspection_expiry_date" in payload.model_fields_set or "inspection_date" in payload.model_fields_set:
        insp_val = (
            payload.inspection_expiry_date
            if "inspection_expiry_date" in payload.model_fields_set
            else payload.inspection_date
        )
        vehicle.inspection_expiry_date = insp_val
        vehicle.inspection_date = insp_val
    if "insurance_expiry_date" in payload.model_fields_set or "insurance_date" in payload.model_fields_set:
        ins_val = (
            payload.insurance_expiry_date
            if "insurance_expiry_date" in payload.model_fields_set
            else payload.insurance_date
        )
        vehicle.insurance_expiry_date = ins_val
        vehicle.insurance_date = ins_val
    if "next_maintenance_km" in payload.model_fields_set:
        vehicle.next_maintenance_km = payload.next_maintenance_km

    db.commit()
    db.refresh(vehicle)
    settings = get_alert_settings_cached(db, current_user.organization_id)
    notify_vehicle_policy_email_if_urgent(vehicle, settings)
    return serialize_vehicle(vehicle)


@app.delete("/api/vehicles/{vehicle_id}")
def delete_vehicle(
    vehicle_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    """Soft-deletes a vehicle (sets deleted_at), revokes its active device keys, and preserves history."""
    vehicle = (
        db.query(Vehicle)
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    now = utcnow()
    db.query(Driver).filter(
        Driver.vehicle_id == vehicle_id,
        Driver.organization_id == current_user.organization_id,
    ).update({"vehicle_id": None}, synchronize_session=False)
    db.query(DeviceApiKey).filter(
        DeviceApiKey.vehicle_id == vehicle_id,
        DeviceApiKey.is_active == True,
    ).update({"is_active": False, "revoked_at": now}, synchronize_session=False)
    vehicle.deleted_at = now
    vehicle.status = "offline"
    db.commit()
    return {"status": "ok", "deleted_id": vehicle_id, "soft_deleted": True}


@app.delete("/api/vehicles/{vehicle_id}/purge")
def purge_archived_vehicle(
    vehicle_id: int,
    confirm: bool = Query(default=False),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """
    Admin-confirmed permanent hard-delete for an already soft-deleted (archived) vehicle.
    Uses DB-level ON DELETE CASCADE without loading history_routes into ORM memory.
    """
    if not confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kalıcı silme işlemi için confirm=true onayı gereklidir.",
        )

    vehicle = (
        db.query(Vehicle)
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")
    if vehicle.deleted_at is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kalıcı silme yalnızca önce soft-delete edilmiş (arşivdeki) araçlar için yapılabilir.",
        )

    db.query(Driver).filter(Driver.vehicle_id == vehicle_id).update(
        {"vehicle_id": None}, synchronize_session=False
    )
    db.query(Alert).filter(Alert.vehicle_id == vehicle_id).update(
        {"vehicle_id": None}, synchronize_session=False
    )
    db.query(DrivingEvent).filter(DrivingEvent.vehicle_id == vehicle_id).update(
        {"vehicle_id": None}, synchronize_session=False
    )
    db.execute(delete(Vehicle).where(Vehicle.id == vehicle_id))
    db.commit()
    return {"status": "ok", "purged_id": vehicle_id}


@app.get("/api/vehicles/{vehicle_id}/device-key")
def get_vehicle_device_key_metadata(
    vehicle_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    """Returns active device API key metadata (prefix, timestamps) without exposing hash or secret."""
    vehicle = (
        db.query(Vehicle)
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    active_key = (
        db.query(DeviceApiKey)
        .filter(
            DeviceApiKey.vehicle_id == vehicle_id,
            DeviceApiKey.organization_id == current_user.organization_id,
            DeviceApiKey.is_active == True,
        )
        .order_by(DeviceApiKey.id.desc())
        .first()
    )
    if not active_key:
        return {
            "vehicle_id": vehicle.id,
            "has_active_key": False,
            "key_prefix": None,
            "created_at": None,
            "last_used_at": None,
        }
    return {
        "vehicle_id": vehicle.id,
        "has_active_key": True,
        "key_prefix": active_key.key_prefix,
        "created_at": to_utc_iso(active_key.created_at) if active_key.created_at else None,
        "last_used_at": to_utc_iso(active_key.last_used_at) if active_key.last_used_at else None,
    }


@app.post("/api/vehicles/{vehicle_id}/device-key", status_code=status.HTTP_201_CREATED)
def issue_or_rotate_vehicle_device_key(
    vehicle_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    """
    Generates (or rotates) a per-vehicle device API key.
    Revokes any previously active key for this vehicle, stores ONLY the SHA-256 hash,
    and returns the plaintext `api_key` ONCE in this response.
    """
    vehicle = (
        db.query(Vehicle)
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    now = utcnow()
    db.query(DeviceApiKey).filter(
        DeviceApiKey.vehicle_id == vehicle_id,
        DeviceApiKey.is_active == True,
    ).update({"is_active": False, "revoked_at": now}, synchronize_session=False)

    raw_key, key_prefix, key_hash = generate_device_api_key()
    key_row = DeviceApiKey(
        organization_id=current_user.organization_id,
        vehicle_id=vehicle.id,
        key_prefix=key_prefix,
        key_hash=key_hash,
        is_active=True,
        created_at=now,
    )
    db.add(key_row)
    db.commit()
    db.refresh(key_row)
    return {
        "vehicle_id": vehicle.id,
        "plate": vehicle.plate,
        "key_prefix": key_row.key_prefix,
        "api_key": raw_key,
        "created_at": to_utc_iso(key_row.created_at),
    }


@app.delete("/api/vehicles/{vehicle_id}/device-key")
def revoke_vehicle_device_key(
    vehicle_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    """Revokes all active device API keys for a vehicle immediately."""
    vehicle = (
        db.query(Vehicle)
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    now = utcnow()
    revoked = (
        db.query(DeviceApiKey)
        .filter(
            DeviceApiKey.vehicle_id == vehicle_id,
            DeviceApiKey.is_active == True,
        )
        .update({"is_active": False, "revoked_at": now}, synchronize_session=False)
    )
    db.commit()
    return {"status": "ok", "vehicle_id": vehicle.id, "revoked": int(revoked)}


MAX_REPORT_RANGE_DAYS = max(1, int(os.getenv("MAX_REPORT_RANGE_DAYS", "7")))
MAX_RETURNED_POINTS = max(10, int(os.getenv("MAX_RETURNED_POINTS", "5000")))


def resolve_bounded_date_range(
    start_str: Optional[str],
    end_str: Optional[str],
    *,
    start_field: str = "start",
    end_field: str = "end",
    default_hours: int = 24,
    max_days: int = MAX_REPORT_RANGE_DAYS,
) -> Tuple[datetime, datetime]:
    """
    Resolves and validates a bounded UTC date range:
    - Both start and end are ALWAYS bounded (no open-ended scans).
    - Range cannot exceed max_days (default 7 days).
    """
    now = utcnow()
    start_dt = parse_iso_datetime(start_str, start_field) if start_str else None
    end_dt = parse_iso_datetime(end_str, end_field) if end_str else None

    if start_dt is None and end_dt is None:
        end_dt = now
        start_dt = now - timedelta(hours=default_hours)
    elif start_dt is not None and end_dt is None:
        end_dt = min(now, start_dt + timedelta(days=max_days))
        if end_dt < start_dt:
            end_dt = start_dt + timedelta(hours=default_hours)
    elif start_dt is None and end_dt is not None:
        start_dt = end_dt - timedelta(hours=default_hours)

    if start_dt > end_dt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Başlangıç tarihi bitiş tarihinden büyük olamaz.",
        )

    if (end_dt - start_dt) > timedelta(days=max_days):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tarih aralığı en fazla {max_days} gün olabilir.",
        )

    return start_dt, end_dt


def _build_even_sample_indices(total_count: int, max_points: int = MAX_RETURNED_POINTS) -> Optional[set]:
    """Returns exact evenly-spaced index set (preserving first & last point) if downsampling is needed."""
    if total_count <= max_points:
        return None
    if max_points <= 1:
        return {0}
    return {round(i * (total_count - 1) / (max_points - 1)) for i in range(max_points)}


@app.get("/api/vehicles/{vehicle_id}/history")
def get_vehicle_history(
    vehicle_id: int,
    response: Response,
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vehicle = (
        db.query(Vehicle)
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    start_dt, end_dt = resolve_bounded_date_range(
        start_date,
        end_date,
        start_field="start_date",
        end_field="end_date",
        default_hours=24,
    )

    base_filter = (
        HistoryRoute.vehicle_id == vehicle_id,
        HistoryRoute.recorded_at >= start_dt,
        HistoryRoute.recorded_at <= end_dt,
    )
    total_count = db.query(func.count(HistoryRoute.id)).filter(*base_filter).scalar() or 0
    sample_indices = _build_even_sample_indices(total_count, MAX_RETURNED_POINTS)
    is_sampled = sample_indices is not None

    rows_iter = (
        db.query(
            HistoryRoute.latitude,
            HistoryRoute.longitude,
            HistoryRoute.speed,
            HistoryRoute.recorded_at,
        )
        .filter(*base_filter)
        .order_by(HistoryRoute.recorded_at.asc())
        .yield_per(2000)
    )

    points = []
    for idx, (lat, lng, spd, rec_at) in enumerate(rows_iter):
        if sample_indices is not None and idx not in sample_indices:
            continue
        points.append(
            {
                "latitude": lat,
                "longitude": lng,
                "speed": spd if spd is not None else 0.0,
                "recorded_at": to_utc_iso(rec_at) if rec_at else None,
            }
        )

    response.headers["X-History-Sampled"] = "true" if is_sampled else "false"
    response.headers["X-History-Truncated"] = "true" if is_sampled else "false"
    response.headers["X-History-Total-Count"] = str(total_count)
    response.headers["X-History-Returned-Count"] = str(len(points))
    return points


# --- Drivers CRUD (JWT Protected, Org-Scoped, PII Masked for Viewer) ---

@app.get("/api/drivers")
def get_drivers(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    drivers = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .filter(Driver.organization_id == current_user.organization_id)
        .order_by(Driver.id.asc())
        .all()
    )
    mask_pii = current_user.role == "viewer"
    return [serialize_driver(d, mask_pii=mask_pii) for d in drivers]


@app.post("/api/drivers", status_code=status.HTTP_201_CREATED)
def create_driver(
    payload: DriverCreate,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    if payload.vehicle_id is not None:
        vehicle = (
            db.query(Vehicle)
            .filter(
                Vehicle.id == payload.vehicle_id,
                Vehicle.organization_id == current_user.organization_id,
                Vehicle.deleted_at.is_(None),
            )
            .first()
        )
        if not vehicle:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Atanacak araç bulunamadı.")
        db.query(Driver).filter(
            Driver.vehicle_id == payload.vehicle_id,
            Driver.organization_id == current_user.organization_id,
        ).update({"vehicle_id": None}, synchronize_session=False)

    driver = Driver(
        organization_id=current_user.organization_id,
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
def update_driver(
    driver_id: int,
    payload: DriverUpdate,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    driver = (
        db.query(Driver)
        .options(joinedload(Driver.vehicle))
        .filter(Driver.id == driver_id, Driver.organization_id == current_user.organization_id)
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
            vehicle = (
                db.query(Vehicle)
                .filter(
                    Vehicle.id == payload.vehicle_id,
                    Vehicle.organization_id == current_user.organization_id,
                    Vehicle.deleted_at.is_(None),
                )
                .first()
            )
            if not vehicle:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Atanacak araç bulunamadı.")
            db.query(Driver).filter(
                Driver.vehicle_id == payload.vehicle_id,
                Driver.organization_id == current_user.organization_id,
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
def delete_driver(
    driver_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    driver = (
        db.query(Driver)
        .filter(Driver.id == driver_id, Driver.organization_id == current_user.organization_id)
        .first()
    )
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sürücü bulunamadı.")
    db.delete(driver)
    db.commit()
    return {"status": "ok", "deleted_id": driver_id}


# --- Geofences CRUD (JWT Protected, Org-Scoped) ---

@app.get("/api/geofences")
def get_geofences_api(
    active_only: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_geofences_sync(
        db,
        organization_id=current_user.organization_id,
        active_only=active_only,
    )


@app.post("/api/geofences", status_code=status.HTTP_201_CREATED)
def create_geofence(
    payload: GeofenceCreate,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    polygon = build_shapely_polygon(payload.coordinates)
    if polygon is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçerli bir çokgen (poligon) oluşturulamadı.",
        )

    geofence = Geofence(
        organization_id=current_user.organization_id,
        name=payload.name,
        coordinates=json.dumps(payload.coordinates),
        is_active=payload.is_active,
    )
    db.add(geofence)
    db.commit()
    db.refresh(geofence)
    invalidate_geofence_cache(current_user.organization_id)
    return serialize_geofence(geofence)


@app.patch("/api/geofences/{geofence_id}/toggle")
def toggle_geofence(
    geofence_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    geofence = (
        db.query(Geofence)
        .filter(
            Geofence.id == geofence_id,
            Geofence.organization_id == current_user.organization_id,
        )
        .first()
    )
    if not geofence:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bölge (Geofence) bulunamadı.")
    geofence.is_active = not bool(geofence.is_active)
    db.commit()
    db.refresh(geofence)
    invalidate_geofence_cache(current_user.organization_id)
    return serialize_geofence(geofence)


@app.delete("/api/geofences/{geofence_id}")
def delete_geofence(
    geofence_id: int,
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    geofence = (
        db.query(Geofence)
        .filter(
            Geofence.id == geofence_id,
            Geofence.organization_id == current_user.organization_id,
        )
        .first()
    )
    if not geofence:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bölge (Geofence) bulunamadı.")
    db.delete(geofence)
    db.commit()
    invalidate_geofence_cache(current_user.organization_id)
    return {"status": "ok", "deleted_id": geofence_id}


# --- Fleet Stats (JWT Protected, Org-Scoped) ---

@app.get("/api/stats")
def get_stats(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location))
        .filter(
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .all()
    )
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
        insp_status, _ = compute_document_status(v.inspection_expiry_date or v.inspection_date)
        ins_status, _ = compute_document_status(v.insurance_expiry_date or v.insurance_date)
        maint_status, _ = compute_maintenance_status(v.total_odometer_km or 0.0, v.next_maintenance_km)
        if insp_status in ("expired", "critical") or ins_status in ("expired", "critical") or maint_status in ("expired", "critical"):
            expired_docs += 1
        if insp_status in ("expired", "critical", "expiring") or ins_status in ("expired", "critical", "expiring") or maint_status in ("expired", "critical", "expiring"):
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


# --- Driver Performance Scores & Alert Settings API (JWT Protected) ---

@app.get("/api/reports/driver-scores")
def get_driver_scores_report(
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    start_dt, end_dt = resolve_bounded_date_range(
        start,
        end,
        start_field="start",
        end_field="end",
        default_hours=24 * MAX_REPORT_RANGE_DAYS,
    )
    mask_pii = current_user.role == "viewer"

    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.driver), joinedload(Vehicle.live_location))
        .filter(
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .order_by(Vehicle.id.asc())
        .all()
    )
    vehicles_map = {v.id: v for v in vehicles}

    ev_query = db.query(DrivingEvent).filter(
        DrivingEvent.organization_id == current_user.organization_id
    )
    if start_dt is not None:
        ev_query = ev_query.filter(DrivingEvent.created_at >= start_dt)
    if end_dt is not None:
        ev_query = ev_query.filter(DrivingEvent.created_at <= end_dt)
    events = ev_query.order_by(DrivingEvent.created_at.desc(), DrivingEvent.id.desc()).all()

    events_by_vehicle = {}
    for ev in events:
        if ev.vehicle_id is not None:
            events_by_vehicle.setdefault(ev.vehicle_id, []).append(ev)

    scores = []
    a_plus = 0
    normal_cnt = 0
    risky_cnt = 0

    for v in vehicles:
        v_events = events_by_vehicle.get(v.id, [])
        speeding = sum(1 for e in v_events if e.event_type == "SPEEDING")
        harsh_brake = sum(1 for e in v_events if e.event_type == "HARSH_BRAKE")
        harsh_accel = sum(1 for e in v_events if e.event_type == "HARSH_ACCEL")
        idle_long = sum(1 for e in v_events if e.event_type == "IDLE_LONG")

        raw_score = 100 - (speeding * 5 + harsh_brake * 4 + harsh_accel * 3 + idle_long * 2)
        score = max(0, min(100, raw_score))

        if score >= 85:
            grade_code = "A+"
            grade_label = "A+ Çok İyi"
            a_plus += 1
        elif score >= 65:
            grade_code = "B"
            grade_label = "B Normal"
            normal_cnt += 1
        else:
            grade_code = "C"
            grade_label = "C Riskli"
            risky_cnt += 1

        latest_ev = v_events[0] if v_events else None
        loc = v.live_location
        lat = latest_ev.lat if (latest_ev and latest_ev.lat is not None) else (loc.latitude if loc else None)
        lng = latest_ev.lng if (latest_ev and latest_ev.lng is not None) else (loc.longitude if loc else None)

        scores.append({
            "vehicle_id": v.id,
            "plate": v.plate,
            "brand": v.brand,
            "model": v.model,
            "driver_name": v.driver.full_name if v.driver else "Sürücü Atanmadı",
            "driver_phone": None if mask_pii else (v.driver.phone if v.driver else None),
            "score": score,
            "grade_code": grade_code,
            "grade_label": grade_label,
            "speeding_count": speeding,
            "harsh_brake_count": harsh_brake,
            "harsh_accel_count": harsh_accel,
            "idle_long_count": idle_long,
            "total_violations": len(v_events),
            "last_lat": lat,
            "last_lng": lng,
            "latest_event": {
                "id": latest_ev.id,
                "event_type": latest_ev.event_type,
                "speed_kmh": latest_ev.speed_kmh,
                "lat": latest_ev.lat,
                "lng": latest_ev.lng,
                "created_at": to_utc_iso(latest_ev.created_at) if latest_ev.created_at else None,
            } if latest_ev else None,
        })

    # Sort lowest score first so risky drivers stand out immediately
    scores.sort(key=lambda item: (item["score"], -item["total_violations"], item["plate"]))

    recent_events = []
    for ev in events[:100]:
        veh = vehicles_map.get(ev.vehicle_id)
        recent_events.append({
            "id": ev.id,
            "vehicle_id": ev.vehicle_id,
            "plate": veh.plate if veh else f"#{ev.vehicle_id or '-'}",
            "driver_name": ev.driver_name or (veh.driver.full_name if (veh and veh.driver) else "Sürücü Atanmadı"),
            "driver_phone": None if mask_pii else (veh.driver.phone if (veh and veh.driver) else None),
            "event_type": ev.event_type,
            "speed_kmh": round(float(ev.speed_kmh or 0.0), 1),
            "lat": ev.lat,
            "lng": ev.lng,
            "created_at": to_utc_iso(ev.created_at) if ev.created_at else None,
        })

    avg_score = round(sum(s["score"] for s in scores) / len(scores), 1) if scores else 100.0
    return {
        "period": {
            "start": to_utc_iso(start_dt) if start_dt else None,
            "end": to_utc_iso(end_dt) if end_dt else None,
        },
        "summary": {
            "avg_score": avg_score,
            "a_plus_count": a_plus,
            "normal_count": normal_cnt,
            "risky_count": risky_cnt,
            "total_events": len(events),
        },
        "scores": scores,
        "recent_events": recent_events,
    }


@app.get("/api/settings/alerts")
def get_alert_settings_api(
    current_user: User = Depends(require_manager),
    db: Session = Depends(get_db),
):
    settings = get_alert_settings_cached(db, current_user.organization_id)
    return {
        "default_speed_limit": float(settings.default_speed_limit or 110.0),
        "signal_lost_threshold_minutes": int(settings.signal_lost_threshold_minutes or 5),
        "signal_lost_ignition_off_minutes": int(settings.signal_lost_ignition_off_minutes or 60),
        "alert_email_to": settings.alert_email_to or "",
        "whatsapp_manager_phone": settings.whatsapp_manager_phone or "",
        "smtp_configured": is_smtp_configured(),
    }


@app.put("/api/settings/alerts")
def update_alert_settings_api(
    payload: AlertSettingsUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    settings = get_or_create_alert_settings(db, current_user.organization_id)
    if payload.default_speed_limit is not None:
        settings.default_speed_limit = float(payload.default_speed_limit)
        if payload.apply_speed_limit_to_all:
            db.query(Vehicle).filter(
                Vehicle.organization_id == current_user.organization_id,
                Vehicle.deleted_at.is_(None),
            ).update(
                {"speed_limit": float(payload.default_speed_limit)},
                synchronize_session=False,
            )
    if payload.signal_lost_threshold_minutes is not None:
        settings.signal_lost_threshold_minutes = int(payload.signal_lost_threshold_minutes)
    if payload.signal_lost_ignition_off_minutes is not None:
        settings.signal_lost_ignition_off_minutes = int(payload.signal_lost_ignition_off_minutes)
    if "alert_email_to" in payload.model_fields_set:
        settings.alert_email_to = (payload.alert_email_to or "").strip() or None
    if "whatsapp_manager_phone" in payload.model_fields_set:
        settings.whatsapp_manager_phone = (payload.whatsapp_manager_phone or "").strip() or None

    db.commit()
    db.refresh(settings)
    invalidate_alert_settings_cache(current_user.organization_id)
    return {
        "default_speed_limit": float(settings.default_speed_limit or 110.0),
        "signal_lost_threshold_minutes": int(settings.signal_lost_threshold_minutes or 5),
        "signal_lost_ignition_off_minutes": int(settings.signal_lost_ignition_off_minutes or 60),
        "alert_email_to": settings.alert_email_to or "",
        "whatsapp_manager_phone": settings.whatsapp_manager_phone or "",
        "smtp_configured": is_smtp_configured(),
    }


# --- Reports API (JWT Protected) ---

class _StreamingStopDetector:
    """Computes stationary stop clusters (>5 minutes with speed < 3 km/h or within 40m radius) over full raw stream."""

    def __init__(self, min_stop_minutes: float = 5.0):
        self.min_stop_minutes = min_stop_minutes
        self.stops: List[dict] = []
        self._start_time: Optional[datetime] = None
        self._end_time: Optional[datetime] = None
        self._anchor_lat: Optional[float] = None
        self._anchor_lng: Optional[float] = None

    def _flush(self) -> None:
        if self._start_time is not None and self._end_time is not None:
            dur_min = (ensure_utc(self._end_time) - ensure_utc(self._start_time)).total_seconds() / 60.0
            if dur_min > self.min_stop_minutes:
                self.stops.append(
                    {
                        "latitude": self._anchor_lat,
                        "longitude": self._anchor_lng,
                        "start_time": to_utc_iso(self._start_time),
                        "end_time": to_utc_iso(self._end_time),
                        "duration_minutes": round(dur_min, 1),
                    }
                )
        self._start_time = None
        self._end_time = None
        self._anchor_lat = None
        self._anchor_lng = None

    def feed(self, lat: Optional[float], lng: Optional[float], speed: Optional[float], recorded_at: Optional[datetime]) -> None:
        if lat is None or lng is None or recorded_at is None:
            return
        spd = float(speed or 0.0)
        is_stationary = spd < 3.0
        if self._start_time is None:
            if is_stationary:
                self._start_time = recorded_at
                self._end_time = recorded_at
                self._anchor_lat = float(lat)
                self._anchor_lng = float(lng)
        else:
            dist_from_anchor = haversine_km(self._anchor_lat, self._anchor_lng, float(lat), float(lng))
            if is_stationary or dist_from_anchor <= 0.04:
                self._end_time = recorded_at
            else:
                self._flush()

    def finish(self) -> List[dict]:
        self._flush()
        return self.stops


@app.get("/api/reports/route-history")
def get_route_history_report(
    vehicle_id: int = Query(...),
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vehicle = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.driver), joinedload(Vehicle.live_location))
        .filter(
            Vehicle.id == vehicle_id,
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .first()
    )
    if not vehicle:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    start_dt, end_dt = resolve_bounded_date_range(
        start,
        end,
        start_field="start",
        end_field="end",
        default_hours=24,
    )

    base_filter = (
        HistoryRoute.vehicle_id == vehicle_id,
        HistoryRoute.recorded_at >= start_dt,
        HistoryRoute.recorded_at <= end_dt,
    )
    total_raw_points = db.query(func.count(HistoryRoute.id)).filter(*base_filter).scalar() or 0
    sample_indices = _build_even_sample_indices(total_raw_points, MAX_RETURNED_POINTS)
    is_sampled = sample_indices is not None

    rows_iter = (
        db.query(
            HistoryRoute.latitude,
            HistoryRoute.longitude,
            HistoryRoute.speed,
            HistoryRoute.recorded_at,
        )
        .filter(*base_filter)
        .order_by(HistoryRoute.recorded_at.asc())
        .yield_per(2000)
    )

    total_distance = 0.0
    speed_sum = 0.0
    valid_point_count = 0
    max_speed = 0.0
    prev_lat: Optional[float] = None
    prev_lng: Optional[float] = None
    stop_detector = _StreamingStopDetector(min_stop_minutes=5.0)
    points = []

    for idx, (lat, lng, speed_val, rec_at) in enumerate(rows_iter):
        stop_detector.feed(lat, lng, speed_val, rec_at)
        if lat is None or lng is None:
            continue
        spd = float(speed_val or 0.0)
        valid_point_count += 1
        speed_sum += spd
        if spd > max_speed:
            max_speed = spd
        if prev_lat is not None and prev_lng is not None:
            seg = haversine_km(prev_lat, prev_lng, float(lat), float(lng))
            if 0.005 <= seg <= 50.0:
                total_distance += seg
        prev_lat, prev_lng = float(lat), float(lng)

        if sample_indices is None or idx in sample_indices:
            points.append({
                "latitude": lat,
                "longitude": lng,
                "speed": round(spd, 1),
                "recorded_at": to_utc_iso(rec_at) if rec_at else None,
            })

    stops = stop_detector.finish()
    fuel_rate = float(vehicle.fuel_consumption_per_100km or 8.5)
    est_fuel = round((total_distance / 100.0) * fuel_rate, 2)
    total_stop_min = round(sum(s["duration_minutes"] for s in stops), 1)

    return {
        "vehicle": serialize_vehicle(vehicle, mask_pii=(current_user.role == "viewer")),
        "sampled": is_sampled,
        "truncated": is_sampled,
        "summary": {
            "total_points": valid_point_count,
            "returned_points": len(points),
            "sampled": is_sampled,
            "truncated": is_sampled,
            "total_distance_km": round(total_distance, 2),
            "estimated_fuel_liters": est_fuel,
            "fuel_consumption_per_100km": round(fuel_rate, 2),
            "avg_speed": round(speed_sum / valid_point_count, 1) if valid_point_count else 0.0,
            "max_speed": round(max_speed, 1),
            "stop_count": len(stops),
            "total_stop_minutes": total_stop_min,
        },
        "stops": stops,
        "points": points,
    }


def _query_fleet_summary_aggregates(
    db: Session,
    start_dt: datetime,
    end_dt: datetime,
    organization_id: int,
) -> Dict[int, dict]:
    """
    Computes per-vehicle distance, driving/parked minutes, avg/max speed directly in SQL
    using window functions + GROUP BY so raw HistoryRoute rows are never loaded into memory.
    """
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        clamp_expr = "LEAST(1.0, GREATEST(0.0, SQRT(dlat_sin * dlat_sin + COS(RADIANS(prev_lat)) * COS(RADIANS(latitude)) * dlng_sin * dlng_sin)))"
        dt_min_expr = "EXTRACT(EPOCH FROM (recorded_at - prev_recorded_at)) / 60.0"
        params = {"start_dt": start_dt, "end_dt": end_dt, "org_id": int(organization_id)}
    else:
        clamp_expr = "MIN(1.0, MAX(0.0, SQRT(dlat_sin * dlat_sin + COS(RADIANS(prev_lat)) * COS(RADIANS(latitude)) * dlng_sin * dlng_sin)))"
        dt_min_expr = "(julianday(recorded_at) - julianday(prev_recorded_at)) * 1440.0"
        params = {
            "start_dt": start_dt.replace(tzinfo=None),
            "end_dt": end_dt.replace(tzinfo=None),
            "org_id": int(organization_id),
        }

    sql = text(
        f"""
        WITH ordered AS (
            SELECT
                hr.vehicle_id,
                hr.latitude,
                hr.longitude,
                COALESCE(hr.speed, 0.0) AS speed,
                hr.recorded_at,
                LAG(hr.latitude) OVER (PARTITION BY hr.vehicle_id ORDER BY hr.recorded_at ASC) AS prev_lat,
                LAG(hr.longitude) OVER (PARTITION BY hr.vehicle_id ORDER BY hr.recorded_at ASC) AS prev_lng,
                LAG(COALESCE(hr.speed, 0.0)) OVER (PARTITION BY hr.vehicle_id ORDER BY hr.recorded_at ASC) AS prev_speed,
                LAG(hr.recorded_at) OVER (PARTITION BY hr.vehicle_id ORDER BY hr.recorded_at ASC) AS prev_recorded_at
            FROM history_routes hr
            INNER JOIN vehicles v
                ON v.id = hr.vehicle_id
                AND v.deleted_at IS NULL
                AND v.organization_id = :org_id
            WHERE hr.recorded_at >= :start_dt AND hr.recorded_at <= :end_dt
        ),
        trig AS (
            SELECT
                vehicle_id,
                latitude,
                prev_lat,
                longitude,
                prev_lng,
                speed,
                prev_speed,
                recorded_at,
                prev_recorded_at,
                CASE
                    WHEN prev_lat IS NOT NULL AND prev_lng IS NOT NULL AND latitude IS NOT NULL AND longitude IS NOT NULL
                    THEN SIN(RADIANS(latitude - prev_lat) / 2.0)
                    ELSE NULL
                END AS dlat_sin,
                CASE
                    WHEN prev_lat IS NOT NULL AND prev_lng IS NOT NULL AND latitude IS NOT NULL AND longitude IS NOT NULL
                    THEN SIN(RADIANS(longitude - prev_lng) / 2.0)
                    ELSE NULL
                END AS dlng_sin
            FROM ordered
        ),
        segments AS (
            SELECT
                vehicle_id,
                speed,
                prev_speed,
                CASE
                    WHEN dlat_sin IS NOT NULL AND dlng_sin IS NOT NULL
                    THEN 12742.0 * ASIN({clamp_expr})
                    ELSE 0.0
                END AS seg_km,
                CASE
                    WHEN prev_recorded_at IS NOT NULL THEN {dt_min_expr}
                    ELSE 0.0
                END AS dt_min
            FROM trig
        )
        SELECT
            vehicle_id,
            COUNT(*) AS point_count,
            COALESCE(AVG(speed), 0.0) AS avg_speed,
            COALESCE(MAX(speed), 0.0) AS max_speed,
            COALESCE(SUM(CASE WHEN seg_km >= 0.005 AND seg_km <= 50.0 THEN seg_km ELSE 0.0 END), 0.0) AS dist_km,
            COALESCE(SUM(CASE WHEN dt_min > 0.0 AND dt_min <= 15.0 AND (speed >= 3.0 OR prev_speed >= 3.0) THEN dt_min ELSE 0.0 END), 0.0) AS driving_min,
            COALESCE(SUM(CASE WHEN dt_min > 0.0 AND dt_min <= 15.0 AND speed < 3.0 AND prev_speed < 3.0 THEN dt_min ELSE 0.0 END), 0.0) AS parked_min
        FROM segments
        GROUP BY vehicle_id
        """
    )

    rows = db.execute(sql, params).fetchall()
    return {
        int(r[0]): {
            "point_count": int(r[1] or 0),
            "avg_speed": float(r[2] or 0.0),
            "max_speed": float(r[3] or 0.0),
            "dist_km": float(r[4] or 0.0),
            "driving_min": float(r[5] or 0.0),
            "parked_min": float(r[6] or 0.0),
        }
        for r in rows
    }


@app.get("/api/reports/fleet-summary")
def get_fleet_summary_report(
    start: Optional[str] = Query(default=None),
    end: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    start_dt, end_dt = resolve_bounded_date_range(
        start,
        end,
        start_field="start",
        end_field="end",
        default_hours=24 * MAX_REPORT_RANGE_DAYS,
    )

    vehicles = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.driver), joinedload(Vehicle.live_location))
        .filter(
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
        .order_by(Vehicle.id.asc())
        .all()
    )

    agg_by_vehicle = _query_fleet_summary_aggregates(
        db,
        start_dt,
        end_dt,
        current_user.organization_id,
    )
    window_minutes = max(0.0, (end_dt - start_dt).total_seconds() / 60.0)

    rows = []
    fleet_total_km = 0.0
    fleet_total_fuel = 0.0
    fleet_driving_min = 0.0
    fleet_parked_min = 0.0
    warning_count = 0

    for v in vehicles:
        agg = agg_by_vehicle.get(v.id)
        dist_km = agg["dist_km"] if agg else 0.0
        driving_min = agg["driving_min"] if agg else 0.0
        parked_min = agg["parked_min"] if agg else 0.0
        avg_spd = agg["avg_speed"] if agg else 0.0
        max_spd = agg["max_speed"] if agg else 0.0

        if parked_min == 0.0 and window_minutes > 0:
            parked_min = max(0.0, window_minutes - driving_min)

        v_info = serialize_vehicle(v)
        fuel_rate = float(v_info["fuel_consumption_per_100km"] or 8.5)
        est_fuel = round((dist_km / 100.0) * fuel_rate, 2)

        statuses = (
            v_info["inspection_status"],
            v_info["insurance_status"],
            v_info["maintenance_status"],
        )
        has_critical = any(s in ("expired", "critical") for s in statuses)
        has_warning = has_critical or any(s == "expiring" for s in statuses)
        if has_warning:
            warning_count += 1

        fleet_total_km += dist_km
        fleet_total_fuel += est_fuel
        fleet_driving_min += driving_min
        fleet_parked_min += parked_min

        rows.append({
            "vehicle_id": v.id,
            "plate": v.plate,
            "brand": v.brand,
            "model": v.model,
            "driver": v_info["driver"] or "-",
            "status": v.status,
            "period_distance_km": round(dist_km, 2),
            "total_odometer_km": v_info["total_odometer_km"],
            "fuel_consumption_per_100km": fuel_rate,
            "estimated_fuel_liters": est_fuel,
            "driving_minutes": round(driving_min, 1),
            "parked_minutes": round(parked_min, 1),
            "avg_speed": round(avg_spd, 1),
            "max_speed": round(max_spd, 1),
            "next_maintenance_km": v_info["next_maintenance_km"],
            "maintenance_remaining_km": v_info["maintenance_remaining_km"],
            "maintenance_status": v_info["maintenance_status"],
            "insurance_expiry_date": v_info["insurance_expiry_date"],
            "insurance_days_left": v_info["insurance_days_left"],
            "insurance_status": v_info["insurance_status"],
            "inspection_expiry_date": v_info["inspection_expiry_date"],
            "inspection_days_left": v_info["inspection_days_left"],
            "inspection_status": v_info["inspection_status"],
            "has_warning": has_warning,
            "has_critical": has_critical,
        })

    return {
        "period": {
            "start": to_utc_iso(start_dt),
            "end": to_utc_iso(end_dt),
        },
        "totals": {
            "vehicle_count": len(rows),
            "total_distance_km": round(fleet_total_km, 2),
            "total_fuel_liters": round(fleet_total_fuel, 2),
            "total_driving_minutes": round(fleet_driving_min, 1),
            "total_parked_minutes": round(fleet_parked_min, 1),
            "warning_vehicles_count": warning_count,
        },
        "vehicles": rows,
    }


@app.get("/api/reports/route")
def get_route_report(
    vehicle_id: Optional[int] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    start_dt, end_dt = resolve_bounded_date_range(
        start_date,
        end_date,
        start_field="start_date",
        end_field="end_date",
        default_hours=24,
    )

    vehicles_query = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.driver))
        .filter(
            Vehicle.organization_id == current_user.organization_id,
            Vehicle.deleted_at.is_(None),
        )
    )
    if vehicle_id is not None:
        vehicles_query = vehicles_query.filter(Vehicle.id == vehicle_id)
    vehicles_map = {v.id: v for v in vehicles_query.all()}
    if vehicle_id is not None and vehicle_id not in vehicles_map:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Araç bulunamadı.")

    filters = [
        HistoryRoute.recorded_at >= start_dt,
        HistoryRoute.recorded_at <= end_dt,
    ]
    if vehicle_id is not None:
        filters.append(HistoryRoute.vehicle_id == vehicle_id)
    elif vehicles_map:
        filters.append(HistoryRoute.vehicle_id.in_(list(vehicles_map.keys())))
    else:
        return {
            "sampled": False,
            "truncated": False,
            "summary": {
                "total_points": 0,
                "returned_points": 0,
                "sampled": False,
                "truncated": False,
                "total_distance_km": 0.0,
                "avg_speed": 0.0,
                "max_speed": 0.0,
                "speed_violation_count": 0,
            },
            "rows": [],
        }

    total_raw_points = db.query(func.count(HistoryRoute.id)).filter(*filters).scalar() or 0
    sample_indices = _build_even_sample_indices(total_raw_points, MAX_RETURNED_POINTS)
    is_sampled = sample_indices is not None

    rows_iter = (
        db.query(
            HistoryRoute.id,
            HistoryRoute.vehicle_id,
            HistoryRoute.latitude,
            HistoryRoute.longitude,
            HistoryRoute.speed,
            HistoryRoute.recorded_at,
        )
        .filter(*filters)
        .order_by(HistoryRoute.vehicle_id.asc(), HistoryRoute.recorded_at.asc())
        .yield_per(2000)
    )

    rows = []
    total_distance = 0.0
    speed_sum = 0.0
    max_speed = 0.0
    violation_count = 0
    processed_count = 0
    prev_by_vehicle: Dict[int, Tuple[float, float]] = {}

    for idx, (rec_id, rec_vid, lat, lng, spd_val, rec_at) in enumerate(rows_iter):
        v = vehicles_map.get(rec_vid)
        limit = float(v.speed_limit) if (v and v.speed_limit is not None) else 110.0
        spd = float(spd_val) if spd_val is not None else 0.0
        is_violation = spd > limit
        if is_violation:
            violation_count += 1
        processed_count += 1
        speed_sum += spd
        if spd > max_speed:
            max_speed = spd

        if lat is not None and lng is not None:
            prev = prev_by_vehicle.get(rec_vid)
            if prev is not None:
                seg = haversine_km(prev[0], prev[1], float(lat), float(lng))
                if 0.005 <= seg <= 50.0:
                    total_distance += seg
            prev_by_vehicle[rec_vid] = (float(lat), float(lng))

        if sample_indices is None or idx in sample_indices:
            rows.append({
                "id": rec_id,
                "vehicle_id": rec_vid,
                "plate": v.plate if v else f"#{rec_vid}",
                "driver": v.driver.full_name if (v and v.driver) else "-",
                "recorded_at": to_utc_iso(rec_at) if rec_at else None,
                "latitude": lat,
                "longitude": lng,
                "speed": round(spd, 1),
                "speed_limit": round(limit, 1),
                "is_violation": is_violation,
            })

    return {
        "sampled": is_sampled,
        "truncated": is_sampled,
        "summary": {
            "total_points": processed_count,
            "returned_points": len(rows),
            "sampled": is_sampled,
            "truncated": is_sampled,
            "total_distance_km": round(total_distance, 2),
            "avg_speed": round(speed_sum / processed_count, 1) if processed_count else 0.0,
            "max_speed": round(max_speed, 1),
            "speed_violation_count": violation_count,
        },
        "rows": rows,
    }


@app.get("/api/reports/alerts")
def get_alerts_report(
    vehicle_id: Optional[int] = Query(default=None),
    alert_type: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    start_dt, end_dt = resolve_bounded_date_range(
        start_date,
        end_date,
        start_field="start_date",
        end_field="end_date",
        default_hours=24 * MAX_REPORT_RANGE_DAYS,
    )

    query = (
        db.query(Alert, AlertRead.alert_id)
        .outerjoin(
            AlertRead,
            and_(AlertRead.alert_id == Alert.id, AlertRead.user_id == current_user.id),
        )
        .filter(Alert.organization_id == current_user.organization_id)
    )
    if vehicle_id is not None:
        query = query.filter(Alert.vehicle_id == vehicle_id)
    if alert_type:
        query = query.filter(Alert.alert_type == alert_type)
    query = query.filter(Alert.created_at >= start_dt, Alert.created_at <= end_dt)

    alert_rows = query.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(2000).all()
    rows = [serialize_alert(a, is_read=(read_aid is not None)) for a, read_aid in alert_rows]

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
