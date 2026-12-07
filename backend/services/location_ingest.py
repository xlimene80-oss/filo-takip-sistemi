from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json
import math
import os
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from shapely.geometry import Point, Polygon
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from db import ensure_utc, to_utc_iso, utcnow
from models import (
    Alert,
    AlertSettings,
    DrivingEvent,
    Geofence,
    HistoryRoute,
    LiveLocation,
    Vehicle,
    VehicleGeofenceState,
)
from notifications import schedule_alert_email
from services.alerts import (
    build_alarm_broadcast,
    create_alert_record,
    make_alert_dedupe_key,
)

# --- Configurable Telemetry Constants ---

MAX_BATCH_SIZE = 500
MAX_FUTURE_SKEW_SECONDS = 120.0  # Reject timestamps > 2 minutes in the future
MIN_VALID_YEAR = 2000

MAX_SPEED_KMH = 300.0
MAX_HEADING_DEG = 360.0
MAX_ACCURACY_M = 1000.0
MAX_ACCEPTED_ACCURACY_M = 30.0

MAX_IMPLIED_SPEED_KMH = float(os.getenv("MAX_IMPLIED_SPEED_KMH", "250.0"))
TELEPORT_MIN_DISTANCE_KM = 0.05  # Ignore < 50m GPS jitter for teleport calculation

ODOMETER_MIN_DELTA_KM = 0.005  # 5 meters
ODOMETER_MAX_DELTA_KM = 50.0   # 50 km safety ceiling

DRIFT_SPEED_THRESHOLD_KMH = 3.0
DRIFT_COORD_DELTA_DEG = 0.00015

IDLE_SPEED_THRESHOLD_KMH = 3.0
IDLE_LONG_MIN_SECONDS = 300.0  # 5 minutes continuous idle

HARSH_BRAKE_THRESHOLD = -15.0  # km/h per second
HARSH_ACCEL_THRESHOLD = 12.0   # km/h per second

SPEEDING_COOLDOWN_SECONDS = 300.0  # 5 minutes
MOCK_GPS_COOLDOWN_SECONDS = 300.0  # 5 minutes
SIGNAL_RESTORED_DEDUPE_SECONDS = 60.0

GEOFENCE_HYSTERESIS_COUNT = 2
GEOFENCE_CACHE_TTL_SECONDS = 30.0
ALERT_SETTINGS_CACHE_TTL_SECONDS = 30.0

VALID_PING_EVENT_TYPES = {"REGION_ENTER", "REGION_EXIT", "PARK_LOCK", "PING"}

# --- Geofence & AlertSettings Caches (30s TTL, keyed by (DB URL, org_id), invalidated on CRUD) ---

_geofence_cache_lock = threading.Lock()
_geofence_cache: Dict[Tuple[str, int], Tuple[float, List[dict]]] = {}

_alert_settings_cache_lock = threading.Lock()
_alert_settings_cache: Dict[Tuple[str, int], Tuple[float, "AlertSettingsSnapshot"]] = {}


@dataclass(frozen=True)
class AlertSettingsSnapshot:
    default_speed_limit: float = 110.0
    signal_lost_threshold_minutes: int = 5
    signal_lost_ignition_off_minutes: int = 60
    alert_email_to: Optional[str] = None
    whatsapp_manager_phone: Optional[str] = None


def invalidate_alert_settings_cache(organization_id: Optional[int] = None) -> None:
    with _alert_settings_cache_lock:
        if organization_id is None:
            _alert_settings_cache.clear()
        else:
            for k in [k for k in _alert_settings_cache if k[1] == organization_id]:
                _alert_settings_cache.pop(k, None)


def get_alert_settings_cached(db: Session, organization_id: int = 1) -> AlertSettingsSnapshot:
    key = (_db_cache_key(db), int(organization_id))
    now_mono = time.monotonic()
    with _alert_settings_cache_lock:
        cached = _alert_settings_cache.get(key)
        if cached is not None and (now_mono - cached[0]) < ALERT_SETTINGS_CACHE_TTL_SECONDS:
            return cached[1]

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
        try:
            with db.begin_nested():
                db.add(settings)
                db.flush()
            db.commit()
            db.refresh(settings)
        except IntegrityError:
            settings = (
                db.query(AlertSettings)
                .filter(AlertSettings.organization_id == organization_id)
                .order_by(AlertSettings.id.asc())
                .first()
            )

    snapshot = AlertSettingsSnapshot(
        default_speed_limit=float(settings.default_speed_limit or 110.0),
        signal_lost_threshold_minutes=max(1, int(settings.signal_lost_threshold_minutes or 5)),
        signal_lost_ignition_off_minutes=max(5, int(settings.signal_lost_ignition_off_minutes or 60)),
        alert_email_to=settings.alert_email_to,
        whatsapp_manager_phone=settings.whatsapp_manager_phone,
    )
    with _alert_settings_cache_lock:
        _alert_settings_cache[key] = (now_mono, snapshot)
    return snapshot


def _db_cache_key(db: Session) -> str:
    bind = db.get_bind()
    if hasattr(bind, "url"):
        return bind.url.render_as_string(hide_password=False)
    return "default"


def build_shapely_polygon(coords: list) -> Optional[Polygon]:
    if not coords or len(coords) < 3:
        return None
    # Coordinates are stored as [latitude, longitude]; Shapely uses (x=longitude, y=latitude)
    polygon_coords = [(float(c[1]), float(c[0])) for c in coords]
    poly = Polygon(polygon_coords)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return poly if not poly.is_empty else None


def invalidate_geofence_cache(organization_id: Optional[int] = None) -> None:
    with _geofence_cache_lock:
        if organization_id is None:
            _geofence_cache.clear()
        else:
            for k in [k for k in _geofence_cache if k[1] == organization_id]:
                _geofence_cache.pop(k, None)


def get_active_geofences_cached(db: Session, organization_id: int = 1) -> List[dict]:
    key = (_db_cache_key(db), int(organization_id))
    now_mono = time.monotonic()
    with _geofence_cache_lock:
        cached = _geofence_cache.get(key)
        if cached is not None and (now_mono - cached[0]) < GEOFENCE_CACHE_TTL_SECONDS:
            return cached[1]

    geofences = (
        db.query(Geofence)
        .filter(Geofence.organization_id == organization_id, Geofence.is_active == True)
        .order_by(Geofence.id.asc())
        .all()
    )
    compiled: List[dict] = []
    for g in geofences:
        try:
            coords = json.loads(g.coordinates)
        except (TypeError, ValueError):
            continue
        poly = build_shapely_polygon(coords)
        if poly is not None:
            compiled.append(
                {
                    "id": g.id,
                    "organization_id": g.organization_id,
                    "name": g.name,
                    "coordinates": coords,
                    "is_active": bool(g.is_active),
                    "created_at": to_utc_iso(g.created_at) if g.created_at else None,
                    "polygon": poly,
                }
            )

    with _geofence_cache_lock:
        _geofence_cache[key] = (now_mono, compiled)
    return compiled


# --- Pure Helpers ---

def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlng / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def compute_vehicle_status(
    ignition: bool,
    speed: float,
    speed_limit: float,
    *,
    is_mock: bool = False,
    is_park_event: bool = False,
) -> str:
    """
    Single unified vehicle state machine shared by /api/tracking/ping and /api/locations/batch.
    Ignition ON + speed == 0 consistently produces 'idle'.
    """
    if is_mock:
        return "alarm"
    if is_park_event or not ignition:
        return "stopped"
    if speed > speed_limit:
        return "alarm"
    if speed > 5.0:
        return "active"
    return "idle"


def _is_valid_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(num)


def _parse_device_timestamp(raw_ts: Any, server_now: datetime) -> Tuple[Optional[datetime], Optional[str]]:
    if raw_ts is None or (isinstance(raw_ts, str) and not raw_ts.strip()):
        return server_now, None
    if not isinstance(raw_ts, str):
        return None, "invalid_timestamp"
    try:
        normalized = raw_ts.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        dt = datetime.fromisoformat(normalized)
        aware = ensure_utc(dt)
    except ValueError:
        return None, "invalid_timestamp"

    if aware.year < MIN_VALID_YEAR:
        return None, "invalid_timestamp"
    if aware > server_now + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        return None, "future_timestamp"
    return aware, None


def _advance_last_seen(loc: LiveLocation, server_now: datetime) -> None:
    if loc.last_seen_at is None or ensure_utc(loc.last_seen_at) < server_now:
        loc.last_seen_at = server_now


# --- Data Structures ---

@dataclass
class NormalizedPacket:
    index: int
    vehicle_id: int
    latitude: Optional[float]
    longitude: Optional[float]
    speed: float
    heading: float
    ignition: bool
    accuracy: float
    is_mock: bool
    device_time: datetime
    event_type: str = "PING"
    is_park_event: bool = False
    allow_missing_coords: bool = False


@dataclass
class PacketResult:
    index: int
    vehicle_id: Optional[int]
    status: str  # accepted | duplicate | stale | rejected
    reason: Optional[str] = None
    resolved_lat: Optional[float] = None
    resolved_lng: Optional[float] = None
    ignition: Optional[bool] = None
    vehicle_status: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "vehicle_id": self.vehicle_id,
            "status": self.status,
            "reason": self.reason,
        }


@dataclass
class IngestContext:
    settings: AlertSettingsSnapshot
    geofences: List[dict]
    vehicles: Dict[int, Vehicle]
    geofence_states: Dict[Tuple[int, int], VehicleGeofenceState]
    existing_history_keys: Set[Tuple[int, datetime]]
    alert_dedupe_cache: Dict[str, datetime]
    last_speeding_event_at: Dict[int, datetime]
    settings_by_org: Dict[int, AlertSettingsSnapshot] = field(default_factory=dict)
    geofences_by_org: Dict[int, List[dict]] = field(default_factory=dict)
    organization_id: Optional[int] = None
    allowed_vehicle_id: Optional[int] = None
    odometer_deltas: Dict[int, float] = field(default_factory=dict)
    pending_broadcasts: List[dict] = field(default_factory=list)
    pending_emails: List[Tuple[str, str, Optional[str], Optional[int], Optional[str]]] = field(default_factory=list)


# --- Validation ---

def validate_raw_packet(
    raw: Any,
    *,
    index: int,
    server_now: datetime,
    is_ping: bool = False,
) -> Tuple[Optional[NormalizedPacket], Optional[PacketResult]]:
    if not isinstance(raw, dict):
        return None, PacketResult(index=index, vehicle_id=None, status="rejected", reason="invalid_payload")

    raw_vid = raw.get("vehicle_id")
    if isinstance(raw_vid, bool) or not isinstance(raw_vid, int) or raw_vid <= 0:
        return None, PacketResult(index=index, vehicle_id=None, status="rejected", reason="invalid_vehicle_id")
    vehicle_id = raw_vid

    event_type = "PING"
    is_park_event = False
    allow_missing_coords = False
    if is_ping:
        raw_et = raw.get("event_type", "PING")
        if not isinstance(raw_et, str) or raw_et.strip().upper() not in VALID_PING_EVENT_TYPES:
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_event_type")
        event_type = raw_et.strip().upper()
        raw_ign = raw.get("ignition")
        if raw_ign is not None and not isinstance(raw_ign, bool):
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_ignition")
        is_park_event = event_type in ("REGION_EXIT", "PARK_LOCK") or raw_ign is False
        ignition = False if is_park_event else (True if raw_ign is None else bool(raw_ign))
        allow_missing_coords = True
    else:
        raw_ign = raw.get("ignition")
        if not isinstance(raw_ign, bool):
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_ignition")
        ignition = raw_ign

    raw_lat = raw.get("latitude")
    raw_lng = raw.get("longitude")
    lat: Optional[float] = None
    lng: Optional[float] = None

    if raw_lat is None or raw_lng is None:
        if not allow_missing_coords:
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_coordinates")
        if (raw_lat is None) != (raw_lng is None):
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_coordinates")
    else:
        if not _is_valid_number(raw_lat) or not _is_valid_number(raw_lng):
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_coordinates")
        lat = float(raw_lat)
        lng = float(raw_lng)
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_coordinates")
        if abs(lat) < 1e-9 and abs(lng) < 1e-9:
            return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="null_island_coordinates")

    raw_speed = raw.get("speed", 0.0 if is_ping else None)
    if not _is_valid_number(raw_speed):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_speed")
    speed = float(raw_speed)
    if not (0.0 <= speed <= MAX_SPEED_KMH):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_speed")
    if is_park_event:
        speed = 0.0

    raw_heading = raw.get("heading", 0.0)
    if raw_heading is None:
        raw_heading = 0.0
    if not _is_valid_number(raw_heading):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_heading")
    heading = float(raw_heading)
    if not (0.0 <= heading <= MAX_HEADING_DEG):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_heading")

    raw_accuracy = raw.get("accuracy", 5.0 if is_ping else None)
    if not _is_valid_number(raw_accuracy):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_accuracy")
    accuracy = float(raw_accuracy)
    if not (0.0 <= accuracy <= MAX_ACCURACY_M):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_accuracy")

    raw_mock = raw.get("is_mock", False)
    if not isinstance(raw_mock, bool):
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason="invalid_is_mock")
    is_mock = raw_mock

    device_time, ts_err = _parse_device_timestamp(raw.get("timestamp"), server_now)
    if ts_err or device_time is None:
        return None, PacketResult(index=index, vehicle_id=vehicle_id, status="rejected", reason=ts_err or "invalid_timestamp")

    return (
        NormalizedPacket(
            index=index,
            vehicle_id=vehicle_id,
            latitude=lat,
            longitude=lng,
            speed=speed,
            heading=heading,
            ignition=ignition,
            accuracy=accuracy,
            is_mock=is_mock,
            device_time=device_time,
            event_type=event_type,
            is_park_event=is_park_event,
            allow_missing_coords=allow_missing_coords,
        ),
        None,
    )


# --- Context Preloading (constant DB round-trips per batch) ---

def build_ingest_context(
    db: Session,
    packets: List[NormalizedPacket],
    server_now: datetime,
    *,
    organization_id: Optional[int] = None,
    allowed_vehicle_id: Optional[int] = None,
) -> IngestContext:
    primary_org = int(organization_id) if organization_id is not None else 1
    vehicle_ids = sorted(
        {
            p.vehicle_id
            for p in packets
            if allowed_vehicle_id is None or p.vehicle_id == allowed_vehicle_id
        }
    )
    if not vehicle_ids:
        settings = get_alert_settings_cached(db, primary_org)
        geofences = get_active_geofences_cached(db, primary_org)
        return IngestContext(
            settings=settings,
            geofences=geofences,
            vehicles={},
            geofence_states={},
            existing_history_keys=set(),
            alert_dedupe_cache={},
            last_speeding_event_at={},
            settings_by_org={primary_org: settings},
            geofences_by_org={primary_org: geofences},
            organization_id=organization_id,
            allowed_vehicle_id=allowed_vehicle_id,
        )

    # 1. Load active (non-soft-deleted) vehicles + live_location + driver in one query
    v_query = (
        db.query(Vehicle)
        .options(joinedload(Vehicle.live_location), joinedload(Vehicle.driver))
        .filter(Vehicle.id.in_(vehicle_ids), Vehicle.deleted_at.is_(None))
    )
    if organization_id is not None:
        v_query = v_query.filter(Vehicle.organization_id == organization_id)
    vehicles_list = v_query.all()
    vehicles = {v.id: v for v in vehicles_list}

    org_ids = sorted({int(v.organization_id) for v in vehicles_list}) or [primary_org]
    settings_by_org = {oid: get_alert_settings_cached(db, oid) for oid in org_ids}
    geofences_by_org = {oid: get_active_geofences_cached(db, oid) for oid in org_ids}
    settings = settings_by_org.get(primary_org) or settings_by_org[org_ids[0]]
    geofences = geofences_by_org.get(primary_org) or geofences_by_org[org_ids[0]]
    has_any_geofences = any(geofences_by_org.values())

    # 2. Load persistent geofence states ONLY when active geofences exist
    geofence_states: Dict[Tuple[int, int], VehicleGeofenceState] = {}
    if has_any_geofences and vehicles:
        states_list = (
            db.query(VehicleGeofenceState)
            .filter(VehicleGeofenceState.vehicle_id.in_(list(vehicles.keys())))
            .all()
        )
        geofence_states = {(s.vehicle_id, s.geofence_id): s for s in states_list}

    # 3. Load existing history timestamps in one range query over the batch window
    loaded_vids = list(vehicles.keys())
    existing_history_keys: Set[Tuple[int, datetime]] = set()
    min_dt = min(p.device_time for p in packets)
    max_dt = max(p.device_time for p in packets)
    if loaded_vids:
        existing_rows = (
            db.query(HistoryRoute.vehicle_id, HistoryRoute.recorded_at)
            .filter(
                HistoryRoute.vehicle_id.in_(loaded_vids),
                HistoryRoute.recorded_at >= min_dt,
                HistoryRoute.recorded_at <= max_dt,
            )
            .all()
        )
        existing_history_keys = {
            (vid, ensure_utc(rec_at))
            for vid, rec_at in existing_rows
            if rec_at is not None
        }

    # 4. Preload cooldown timestamps ONLY when batch actually contains mock or speeding candidates
    mock_vids = sorted({p.vehicle_id for p in packets if p.is_mock and p.vehicle_id in vehicles})
    speeding_vids = sorted(
        {
            p.vehicle_id
            for p in packets
            if not p.is_mock
            and not p.is_park_event
            and p.vehicle_id in vehicles
            and p.speed
            > float(
                vehicles[p.vehicle_id].speed_limit
                if vehicles[p.vehicle_id].speed_limit is not None
                else (
                    settings_by_org.get(vehicles[p.vehicle_id].organization_id, settings).default_speed_limit
                    or 110.0
                )
            )
        }
    )

    alert_dedupe_cache: Dict[str, datetime] = {}
    last_speeding_event_at: Dict[int, datetime] = {}

    if mock_vids:
        mock_floor = min(min_dt, server_now) - timedelta(seconds=MOCK_GPS_COOLDOWN_SECONDS)
        recent_mock = (
            db.query(Alert.vehicle_id, func.max(Alert.created_at))
            .filter(
                Alert.vehicle_id.in_(mock_vids),
                Alert.alert_type == "MOCK_GPS",
                Alert.created_at >= mock_floor,
            )
            .group_by(Alert.vehicle_id)
            .all()
        )
        for vid, max_created in recent_mock:
            if max_created is not None:
                alert_dedupe_cache[make_alert_dedupe_key(vid, "MOCK_GPS")] = ensure_utc(max_created)

    if speeding_vids:
        speed_floor = min(min_dt, server_now) - timedelta(seconds=SPEEDING_COOLDOWN_SECONDS)
        recent_speeding = (
            db.query(DrivingEvent.vehicle_id, func.max(DrivingEvent.created_at))
            .filter(
                DrivingEvent.vehicle_id.in_(speeding_vids),
                DrivingEvent.event_type == "SPEEDING",
                DrivingEvent.created_at >= speed_floor,
            )
            .group_by(DrivingEvent.vehicle_id)
            .all()
        )
        for vid, max_created in recent_speeding:
            if max_created is not None:
                last_speeding_event_at[vid] = ensure_utc(max_created)

    return IngestContext(
        settings=settings,
        geofences=geofences,
        vehicles=vehicles,
        geofence_states=geofence_states,
        existing_history_keys=existing_history_keys,
        alert_dedupe_cache=alert_dedupe_cache,
        last_speeding_event_at=last_speeding_event_at,
        settings_by_org=settings_by_org,
        geofences_by_org=geofences_by_org,
        organization_id=organization_id,
        allowed_vehicle_id=allowed_vehicle_id,
    )


# --- Internal Sub-Evaluators ---

def _in_cooldown(last_time: Optional[datetime], current_time: datetime, cooldown_seconds: float) -> bool:
    if last_time is None:
        return False
    delta = (ensure_utc(current_time) - ensure_utc(last_time)).total_seconds()
    return delta < cooldown_seconds


def _insert_history_idempotent(
    db: Session,
    ctx: IngestContext,
    *,
    vehicle_id: int,
    latitude: float,
    longitude: float,
    speed: float,
    heading: float,
    accuracy: float,
    ignition: bool,
    recorded_at: datetime,
    received_at: datetime,
) -> bool:
    """Inserts a HistoryRoute row using a savepoint so concurrent duplicate timestamps return False cleanly."""
    key = (vehicle_id, recorded_at)
    if key in ctx.existing_history_keys:
        return False

    try:
        with db.begin_nested():
            db.add(
                HistoryRoute(
                    vehicle_id=vehicle_id,
                    latitude=latitude,
                    longitude=longitude,
                    speed=speed,
                    heading=heading,
                    accuracy=accuracy,
                    ignition=ignition,
                    is_mock=False,
                    recorded_at=recorded_at,
                    received_at=received_at,
                )
            )
            db.flush()
    except IntegrityError:
        ctx.existing_history_keys.add(key)
        return False

    ctx.existing_history_keys.add(key)
    return True


def _evaluate_geofences_with_hysteresis(
    db: Session,
    ctx: IngestContext,
    vehicle: Vehicle,
    lat: float,
    lng: float,
    server_now: datetime,
) -> None:
    org_geofences = ctx.geofences_by_org.get(vehicle.organization_id, ctx.geofences)
    if not org_geofences:
        return

    point = Point(float(lng), float(lat))
    for gf in org_geofences:
        gf_id = gf["id"]
        gf_name = gf["name"]
        observed_inside = bool(gf["polygon"].contains(point))

        state_key = (vehicle.id, gf_id)
        state = ctx.geofence_states.get(state_key)
        if state is None:
            state = VehicleGeofenceState(
                vehicle_id=vehicle.id,
                geofence_id=gf_id,
                is_inside=False,
                pending_inside=None,
                pending_count=0,
                updated_at=server_now,
            )
            db.add(state)
            ctx.geofence_states[state_key] = state

        if observed_inside == bool(state.is_inside):
            # Matches confirmed state -> absorb/clear any boundary flicker candidate
            state.pending_inside = None
            state.pending_count = 0
            continue

        # Observed direction differs from confirmed state -> require >= 2 consecutive packets
        if state.pending_inside is not None and bool(state.pending_inside) == observed_inside:
            state.pending_count = int(state.pending_count or 0) + 1
        else:
            state.pending_inside = observed_inside
            state.pending_count = 1

        if state.pending_count >= GEOFENCE_HYSTERESIS_COUNT:
            state.is_inside = observed_inside
            state.pending_inside = None
            state.pending_count = 0
            state.updated_at = server_now

            if observed_inside:
                alert = create_alert_record(
                    db,
                    vehicle_id=vehicle.id,
                    geofence_id=gf_id,
                    plate=vehicle.plate,
                    alert_type="GEOFENCE_ENTER",
                    severity="INFO",
                    message=f"{vehicle.plate} aracı '{gf_name}' bölgesine giriş yaptı.",
                    organization_id=vehicle.organization_id,
                    created_at=server_now,
                )
                title = "Bölgeye Giriş (Geofence)"
            else:
                alert = create_alert_record(
                    db,
                    vehicle_id=vehicle.id,
                    geofence_id=gf_id,
                    plate=vehicle.plate,
                    alert_type="GEOFENCE_EXIT",
                    severity="WARNING",
                    message=f"{vehicle.plate} aracı '{gf_name}' bölgesinden çıkış yaptı.",
                    organization_id=vehicle.organization_id,
                    created_at=server_now,
                )
                title = "Bölgeden Çıkış (Geofence)"

            if alert is not None:
                ctx.pending_broadcasts.append(
                    build_alarm_broadcast(alert, title=title, geofence_name=gf_name)
                )


def _evaluate_driving_events_device_time(
    db: Session,
    ctx: IngestContext,
    *,
    vehicle: Vehicle,
    loc: LiveLocation,
    prev_speed: Optional[float],
    prev_device_time: Optional[datetime],
    new_speed: float,
    device_time: datetime,
    lat: float,
    lng: float,
    ignition: bool,
    is_park_event: bool,
    speed_limit: float,
    server_now: datetime,
) -> None:
    driver_name = vehicle.driver.full_name if vehicle.driver else None
    org_settings = ctx.settings_by_org.get(vehicle.organization_id, ctx.settings)

    # 1. SPEEDING (5-minute cooldown per vehicle on event + alert + email together, strictly device-time based)
    if not is_park_event and new_speed > speed_limit:
        last_sp = ctx.last_speeding_event_at.get(vehicle.id)
        if not _in_cooldown(last_sp, device_time, SPEEDING_COOLDOWN_SECONDS):
            ctx.last_speeding_event_at[vehicle.id] = device_time
            db.add(
                DrivingEvent(
                    organization_id=vehicle.organization_id,
                    vehicle_id=vehicle.id,
                    driver_name=driver_name,
                    event_type="SPEEDING",
                    speed_kmh=round(float(new_speed), 1),
                    lat=lat,
                    lng=lng,
                    created_at=device_time,
                )
            )
            maps_url = f"https://www.google.com/maps?q={lat},{lng}"
            ctx.pending_emails.append(
                (
                    f"[KRİTİK HIZ İHLALİ] {vehicle.plate} ({new_speed:.1f} km/s)",
                    (
                        f"Araç Plakası: {vehicle.plate}\n"
                        f"Sürücü: {driver_name or 'Atanmadı'}\n"
                        f"Hız: {new_speed:.1f} km/s (Limit: {speed_limit:.0f} km/s)\n"
                        f"Zaman (UTC): {to_utc_iso(device_time)}\n"
                        f"Konum: {maps_url}\n"
                    ),
                    org_settings.alert_email_to if org_settings else None,
                    vehicle.id,
                    "SPEEDING",
                )
            )
            alert = create_alert_record(
                db,
                vehicle_id=vehicle.id,
                plate=vehicle.plate,
                alert_type="SPEED_VIOLATION",
                severity="CRITICAL",
                message=(
                    f"{vehicle.plate} aracı hız limitini aştı! "
                    f"({new_speed:.1f} km/s > {speed_limit:.0f} km/s)"
                ),
                organization_id=vehicle.organization_id,
                created_at=server_now,
                dedupe_window_seconds=SPEEDING_COOLDOWN_SECONDS,
                dedupe_cache=ctx.alert_dedupe_cache,
                dedupe_check_db=False,  # device-time cooldown already governs SPEEDING + SPEED_VIOLATION
                dedupe_time=device_time,
            )
            if alert is not None:
                ctx.pending_broadcasts.append(
                    build_alarm_broadcast(alert, title="Hız Limiti İhlali")
                )

    # 2. HARSH_BRAKE / HARSH_ACCEL strictly from consecutive device timestamps
    if not is_park_event and prev_speed is not None and prev_device_time is not None:
        dt_sec = (ensure_utc(device_time) - ensure_utc(prev_device_time)).total_seconds()
        if 0.5 <= dt_sec <= 60.0:
            dv_per_sec = (float(new_speed) - float(prev_speed)) / dt_sec
            if dv_per_sec <= HARSH_BRAKE_THRESHOLD:
                db.add(
                    DrivingEvent(
                        organization_id=vehicle.organization_id,
                        vehicle_id=vehicle.id,
                        driver_name=driver_name,
                        event_type="HARSH_BRAKE",
                        speed_kmh=round(float(new_speed), 1),
                        lat=lat,
                        lng=lng,
                        created_at=device_time,
                    )
                )
            elif dv_per_sec >= HARSH_ACCEL_THRESHOLD:
                db.add(
                    DrivingEvent(
                        organization_id=vehicle.organization_id,
                        vehicle_id=vehicle.id,
                        driver_name=driver_name,
                        event_type="HARSH_ACCEL",
                        speed_kmh=round(float(new_speed), 1),
                        lat=lat,
                        lng=lng,
                        created_at=device_time,
                    )
                )

    # 3. IDLE_LONG: continuous ignition ON & speed < 3 km/h for >= 5 minutes -> emit once, reset on state change
    if not is_park_event and ignition and float(new_speed) < IDLE_SPEED_THRESHOLD_KMH:
        if loc.idle_started_at is None:
            loc.idle_started_at = device_time
            loc.idle_event_emitted = False
        else:
            idle_duration = (ensure_utc(device_time) - ensure_utc(loc.idle_started_at)).total_seconds()
            if idle_duration >= IDLE_LONG_MIN_SECONDS and not bool(loc.idle_event_emitted):
                db.add(
                    DrivingEvent(
                        organization_id=vehicle.organization_id,
                        vehicle_id=vehicle.id,
                        driver_name=driver_name,
                        event_type="IDLE_LONG",
                        speed_kmh=round(float(new_speed), 1),
                        lat=lat,
                        lng=lng,
                        created_at=device_time,
                    )
                )
                loc.idle_event_emitted = True
    else:
        loc.idle_started_at = None
        loc.idle_event_emitted = False


def _maybe_restore_signal(
    db: Session,
    ctx: IngestContext,
    vehicle: Vehicle,
    loc: Optional[LiveLocation],
    server_now: datetime,
) -> bool:
    """Clears LiveLocation.signal_lost_at and emits a single SIGNAL_RESTORED (INFO) alert when signal returns."""
    if loc is None or loc.signal_lost_at is None:
        return False
    loc.signal_lost_at = None
    alert = create_alert_record(
        db,
        vehicle_id=vehicle.id,
        plate=vehicle.plate,
        alert_type="SIGNAL_RESTORED",
        severity="INFO",
        message=f"{vehicle.plate} aracından GPS sinyali yeniden alındı.",
        organization_id=vehicle.organization_id,
        created_at=server_now,
        dedupe_window_seconds=SIGNAL_RESTORED_DEDUPE_SECONDS,
        dedupe_cache=ctx.alert_dedupe_cache,
    )
    if alert is not None:
        ctx.pending_broadcasts.append(
            build_alarm_broadcast(alert, title="Sinyal Geri Geldi (Heartbeat)")
        )
    return True


# --- Core Shared Processing Function ---

def process_location_update(
    db: Session,
    packet: NormalizedPacket,
    ctx: IngestContext,
    server_now: Optional[datetime] = None,
) -> PacketResult:
    """
    Shared core ingestion pipeline used by both /api/tracking/ping and /api/locations/batch.
    Handles idempotency, accuracy filter, mock GPS cooldown, stale packets, teleport rejection,
    drift anchoring, device-time driving events, persistent geofence hysteresis, atomic odometer
    accumulation, and unified vehicle status calculation.
    """
    now = server_now or utcnow()
    if ctx.allowed_vehicle_id is not None and packet.vehicle_id != ctx.allowed_vehicle_id:
        return PacketResult(
            index=packet.index,
            vehicle_id=packet.vehicle_id,
            status="rejected",
            reason="unauthorized_vehicle",
        )
    vehicle = ctx.vehicles.get(packet.vehicle_id)
    if vehicle is None:
        return PacketResult(
            index=packet.index,
            vehicle_id=packet.vehicle_id,
            status="rejected",
            reason="vehicle_not_found",
        )
    org_settings = ctx.settings_by_org.get(vehicle.organization_id, ctx.settings)

    current_loc = vehicle.live_location
    current_device_time = (
        ensure_utc(current_loc.device_time)
        if (current_loc and current_loc.device_time is not None)
        else (
            ensure_utc(current_loc.last_updated)
            if (current_loc and current_loc.last_updated is not None)
            else None
        )
    )

    # Resolve coordinates (ping park-lock fallback when device omits coords)
    used_fallback_coords = False
    lat = packet.latitude
    lng = packet.longitude
    if lat is None or lng is None:
        if packet.allow_missing_coords and current_loc and current_loc.latitude is not None and current_loc.longitude is not None:
            lat = float(current_loc.latitude)
            lng = float(current_loc.longitude)
            used_fallback_coords = True
        elif packet.is_park_event:
            if current_loc is not None:
                _advance_last_seen(current_loc, now)
                current_loc.idle_started_at = None
                current_loc.idle_event_emitted = False
            vehicle.status = compute_vehicle_status(
                ignition=False,
                speed=0.0,
                speed_limit=float(vehicle.speed_limit or 110.0),
                is_park_event=True,
            )
            return PacketResult(
                index=packet.index,
                vehicle_id=vehicle.id,
                status="accepted",
                resolved_lat=None,
                resolved_lng=None,
                ignition=False,
                vehicle_status=vehicle.status,
            )
        else:
            return PacketResult(
                index=packet.index,
                vehicle_id=vehicle.id,
                status="rejected",
                reason="missing_coordinates",
            )

    # 1. Idempotency: (vehicle_id, device_time) collision -> duplicate (no write, no alarm)
    history_key = (vehicle.id, packet.device_time)
    if history_key in ctx.existing_history_keys or (
        current_loc is not None
        and current_loc.device_time is not None
        and ensure_utc(current_loc.device_time) == packet.device_time
    ):
        if current_loc is not None:
            _advance_last_seen(current_loc, now)
        return PacketResult(
            index=packet.index,
            vehicle_id=vehicle.id,
            status="duplicate",
            reason="duplicate_timestamp",
            resolved_lat=current_loc.latitude if current_loc else lat,
            resolved_lng=current_loc.longitude if current_loc else lng,
            ignition=current_loc.ignition if current_loc else packet.ignition,
            vehicle_status=vehicle.status,
        )

    # 2. Low GPS accuracy (> 30m): do not write live/history, but advance last_seen_at (alive)
    if packet.accuracy > MAX_ACCEPTED_ACCURACY_M:
        if current_loc is not None:
            _advance_last_seen(current_loc, now)
            is_live_alive = current_device_time is None or packet.device_time >= current_device_time
            if is_live_alive and _maybe_restore_signal(db, ctx, vehicle, current_loc, now):
                default_limit = float(org_settings.default_speed_limit or 110.0)
                speed_limit = float(vehicle.speed_limit) if vehicle.speed_limit is not None else default_limit
                vehicle.status = compute_vehicle_status(
                    ignition=bool(current_loc.ignition),
                    speed=float(current_loc.speed or 0.0),
                    speed_limit=speed_limit,
                    is_mock=False,
                    is_park_event=False,
                )
        return PacketResult(
            index=packet.index,
            vehicle_id=vehicle.id,
            status="rejected",
            reason="low_accuracy",
            resolved_lat=current_loc.latitude if current_loc else None,
            resolved_lng=current_loc.longitude if current_loc else None,
            ignition=current_loc.ignition if current_loc else packet.ignition,
            vehicle_status=vehicle.status,
        )

    # 3. Mock GPS: never write to live_location, history_routes, or odometer; 5-min cooldown alert
    if packet.is_mock:
        if current_loc is not None:
            _advance_last_seen(current_loc, now)
        is_stale_mock = current_device_time is not None and packet.device_time < current_device_time
        if not is_stale_mock:
            vehicle.status = compute_vehicle_status(
                ignition=packet.ignition,
                speed=packet.speed,
                speed_limit=float(vehicle.speed_limit or 110.0),
                is_mock=True,
                is_park_event=packet.is_park_event,
            )
            alert = create_alert_record(
                db,
                vehicle_id=vehicle.id,
                plate=vehicle.plate,
                alert_type="MOCK_GPS",
                severity="CRITICAL",
                message=f"{vehicle.plate} aracında sahte konum (Fake GPS) tespit edildi — güvenlik ihlali!",
                organization_id=vehicle.organization_id,
                created_at=now,
                dedupe_window_seconds=MOCK_GPS_COOLDOWN_SECONDS,
                dedupe_cache=ctx.alert_dedupe_cache,
                dedupe_check_db=False,  # preloaded into ctx.alert_dedupe_cache at batch start
            )
            if alert is not None:
                ctx.pending_broadcasts.append(
                    build_alarm_broadcast(alert, title="Sahte Konum (Fake GPS) İhlali")
                )
        return PacketResult(
            index=packet.index,
            vehicle_id=vehicle.id,
            status="rejected",
            reason="mock_gps",
            resolved_lat=current_loc.latitude if current_loc else None,
            resolved_lng=current_loc.longitude if current_loc else None,
            ignition=current_loc.ignition if current_loc else packet.ignition,
            vehicle_status=vehicle.status,
        )

    # 4. Stale packet (older than LiveLocation.device_time): write history ONLY, never overwrite live state
    if current_device_time is not None and packet.device_time < current_device_time:
        if current_loc is not None:
            _advance_last_seen(current_loc, now)
        if not packet.is_park_event:
            inserted = _insert_history_idempotent(
                db,
                ctx,
                vehicle_id=vehicle.id,
                latitude=lat,
                longitude=lng,
                speed=packet.speed,
                heading=packet.heading,
                accuracy=packet.accuracy,
                ignition=packet.ignition,
                recorded_at=packet.device_time,
                received_at=now,
            )
            if not inserted:
                return PacketResult(
                    index=packet.index,
                    vehicle_id=vehicle.id,
                    status="duplicate",
                    reason="duplicate_timestamp",
                    resolved_lat=current_loc.latitude if current_loc else lat,
                    resolved_lng=current_loc.longitude if current_loc else lng,
                    ignition=current_loc.ignition if current_loc else packet.ignition,
                    vehicle_status=vehicle.status,
                )
        return PacketResult(
            index=packet.index,
            vehicle_id=vehicle.id,
            status="stale",
            reason="older_than_live_location",
            resolved_lat=current_loc.latitude if current_loc else lat,
            resolved_lng=current_loc.longitude if current_loc else lng,
            ignition=current_loc.ignition if current_loc else packet.ignition,
            vehicle_status=vehicle.status,
        )

    # 5. Teleport filter against previous accepted point (distance / dt > MAX_IMPLIED_SPEED_KMH)
    if (
        not used_fallback_coords
        and current_loc is not None
        and current_loc.latitude is not None
        and current_loc.longitude is not None
        and current_device_time is not None
    ):
        dt_sec = (packet.device_time - current_device_time).total_seconds()
        dist_km = haversine_km(float(current_loc.latitude), float(current_loc.longitude), lat, lng)
        if dist_km >= TELEPORT_MIN_DISTANCE_KM:
            implied_speed = float("inf") if dt_sec <= 0 else (dist_km / (dt_sec / 3600.0))
            if implied_speed > MAX_IMPLIED_SPEED_KMH:
                _advance_last_seen(current_loc, now)
                return PacketResult(
                    index=packet.index,
                    vehicle_id=vehicle.id,
                    status="rejected",
                    reason="teleport",
                    resolved_lat=current_loc.latitude,
                    resolved_lng=current_loc.longitude,
                    ignition=current_loc.ignition,
                    vehicle_status=vehicle.status,
                )

    # 6. Drift anchoring when stationary (prevents coordinate jitter without skipping IDLE_LONG)
    prev_lat = float(current_loc.latitude) if (current_loc and current_loc.latitude is not None) else None
    prev_lng = float(current_loc.longitude) if (current_loc and current_loc.longitude is not None) else None
    prev_speed = float(current_loc.speed) if (current_loc and current_loc.speed is not None) else None
    prev_device_time = (
        ensure_utc(current_loc.device_time)
        if (current_loc and current_loc.device_time is not None)
        else None
    )
    ignition_changed = current_loc is None or bool(current_loc.ignition) != bool(packet.ignition)

    is_stationary_drift = (
        current_loc is not None
        and prev_lat is not None
        and prev_lng is not None
        and packet.speed < DRIFT_SPEED_THRESHOLD_KMH
        and packet.ignition
        and not ignition_changed
        and abs(prev_lat - lat) < DRIFT_COORD_DELTA_DEG
        and abs(prev_lng - lng) < DRIFT_COORD_DELTA_DEG
    )
    effective_lat = prev_lat if is_stationary_drift else lat
    effective_lng = prev_lng if is_stationary_drift else lng

    # 7. Persist HistoryRoute FIRST via savepoint so concurrent duplicate races abort cleanly
    if not packet.is_park_event:
        inserted = _insert_history_idempotent(
            db,
            ctx,
            vehicle_id=vehicle.id,
            latitude=effective_lat,
            longitude=effective_lng,
            speed=packet.speed,
            heading=packet.heading,
            accuracy=packet.accuracy,
            ignition=packet.ignition,
            recorded_at=packet.device_time,
            received_at=now,
        )
        if not inserted:
            if current_loc is not None:
                _advance_last_seen(current_loc, now)
            return PacketResult(
                index=packet.index,
                vehicle_id=vehicle.id,
                status="duplicate",
                reason="duplicate_timestamp",
                resolved_lat=current_loc.latitude if current_loc else effective_lat,
                resolved_lng=current_loc.longitude if current_loc else effective_lng,
                ignition=current_loc.ignition if current_loc else packet.ignition,
                vehicle_status=vehicle.status,
            )

    # 8. Accumulate atomic odometer delta (only accepted, non-mock, non-stale, moving, ignition ON)
    if (
        not packet.is_park_event
        and packet.ignition
        and not is_stationary_drift
        and prev_lat is not None
        and prev_lng is not None
    ):
        delta_km = haversine_km(prev_lat, prev_lng, effective_lat, effective_lng)
        if ODOMETER_MIN_DELTA_KM <= delta_km <= ODOMETER_MAX_DELTA_KM:
            ctx.odometer_deltas[vehicle.id] = ctx.odometer_deltas.get(vehicle.id, 0.0) + delta_km

    # 9. Upsert LiveLocation
    if current_loc is not None:
        current_loc.latitude = effective_lat
        current_loc.longitude = effective_lng
        current_loc.speed = packet.speed
        current_loc.heading = packet.heading if not packet.is_park_event else (current_loc.heading or 0.0)
        current_loc.ignition = packet.ignition
        current_loc.accuracy = packet.accuracy
        current_loc.is_mock = False
        current_loc.device_time = packet.device_time
        _advance_last_seen(current_loc, now)
        if ignition_changed or current_loc.ignition_changed_at is None:
            current_loc.ignition_changed_at = packet.device_time
        current_loc.last_updated = now
        loc = current_loc
        _maybe_restore_signal(db, ctx, vehicle, loc, now)
    else:
        loc = LiveLocation(
            vehicle_id=vehicle.id,
            latitude=effective_lat,
            longitude=effective_lng,
            speed=packet.speed,
            heading=packet.heading,
            ignition=packet.ignition,
            accuracy=packet.accuracy,
            is_mock=False,
            device_time=packet.device_time,
            last_seen_at=now,
            ignition_changed_at=packet.device_time,
            idle_started_at=None,
            idle_event_emitted=False,
            last_updated=now,
        )
        db.add(loc)
        vehicle.live_location = loc

    default_limit = (
        float(org_settings.default_speed_limit)
        if (org_settings and org_settings.default_speed_limit)
        else 110.0
    )
    speed_limit = float(vehicle.speed_limit) if vehicle.speed_limit is not None else default_limit

    # 10. Driving events (strictly device-time based, cooldown on SPEEDING, persistent IDLE_LONG)
    _evaluate_driving_events_device_time(
        db,
        ctx,
        vehicle=vehicle,
        loc=loc,
        prev_speed=prev_speed,
        prev_device_time=prev_device_time,
        new_speed=packet.speed,
        device_time=packet.device_time,
        lat=effective_lat,
        lng=effective_lng,
        ignition=packet.ignition,
        is_park_event=packet.is_park_event,
        speed_limit=speed_limit,
        server_now=now,
    )

    # 11. Geofence state transitions with 2-packet hysteresis
    _evaluate_geofences_with_hysteresis(
        db,
        ctx,
        vehicle=vehicle,
        lat=effective_lat,
        lng=effective_lng,
        server_now=now,
    )

    # 12. Unified vehicle status
    vehicle.status = compute_vehicle_status(
        ignition=packet.ignition,
        speed=packet.speed,
        speed_limit=speed_limit,
        is_mock=False,
        is_park_event=packet.is_park_event,
    )

    return PacketResult(
        index=packet.index,
        vehicle_id=vehicle.id,
        status="accepted",
        reason=None,
        resolved_lat=effective_lat,
        resolved_lng=effective_lng,
        ignition=packet.ignition,
        vehicle_status=vehicle.status,
    )


def finalize_ingest(db: Session, ctx: IngestContext) -> None:
    """
    Flushes ORM state, applies atomic SQL odometer increments per vehicle,
    commits the transaction, and dispatches queued alert emails after commit.
    """
    db.flush()

    for vehicle_id, delta_km in ctx.odometer_deltas.items():
        if delta_km > 0.0:
            rounded_delta = round(delta_km, 3)
            db.execute(
                update(Vehicle)
                .where(Vehicle.id == vehicle_id)
                .values(
                    total_odometer_km=func.round(
                        func.coalesce(Vehicle.total_odometer_km, 0.0) + rounded_delta,
                        3,
                    )
                )
            )
            veh = ctx.vehicles.get(vehicle_id)
            if veh is not None:
                db.expire(veh, ["total_odometer_km"])

    db.commit()

    for subject, body, recipient_override, vid, atype in ctx.pending_emails:
        schedule_alert_email(
            subject=subject,
            body=body,
            recipient_override=recipient_override,
            vehicle_id=vid,
            alert_type=atype,
        )


def process_location_batch(
    db: Session,
    raw_updates: List[Any],
    server_now: Optional[datetime] = None,
    *,
    organization_id: Optional[int] = None,
    allowed_vehicle_id: Optional[int] = None,
) -> Tuple[dict, List[dict]]:
    """
    Validates each packet individually (so one malformed item never drops the batch),
    sorts valid packets by (vehicle_id, device_time), preloads DB state once, processes
    each via process_location_update, atomically updates odometers, and returns summary + broadcasts.
    """
    now = server_now or utcnow()
    if not raw_updates:
        return (
            {
                "status": "ok",
                "received": 0,
                "accepted": 0,
                "duplicate": 0,
                "stale": 0,
                "rejected": 0,
                "geofence_checks": 0,
                "alerts_created": 0,
                "results": [],
            },
            [],
        )

    valid_packets: List[NormalizedPacket] = []
    results_by_index: Dict[int, PacketResult] = {}

    for idx, raw in enumerate(raw_updates):
        pkt, err_res = validate_raw_packet(raw, index=idx, server_now=now, is_ping=False)
        if err_res is not None:
            results_by_index[idx] = err_res
        elif pkt is not None:
            valid_packets.append(pkt)

    # Sort valid packets chronologically per vehicle
    valid_packets.sort(key=lambda p: (p.vehicle_id, p.device_time, p.index))

    ctx = build_ingest_context(
        db,
        valid_packets,
        server_now=now,
        organization_id=organization_id,
        allowed_vehicle_id=allowed_vehicle_id,
    )
    for pkt in valid_packets:
        results_by_index[pkt.index] = process_location_update(db, pkt, ctx, server_now=now)

    finalize_ingest(db, ctx)

    ordered_results = [results_by_index[i] for i in range(len(raw_updates))]
    counts = {"accepted": 0, "duplicate": 0, "stale": 0, "rejected": 0}
    for r in ordered_results:
        counts[r.status] = counts.get(r.status, 0) + 1

    response_payload = {
        "status": "ok",
        "received": len(raw_updates),
        "accepted": counts["accepted"],
        "duplicate": counts["duplicate"],
        "stale": counts["stale"],
        "rejected": counts["rejected"],
        "geofence_checks": len(ctx.geofences),
        "alerts_created": len(ctx.pending_broadcasts),
        "results": [r.to_dict() for r in ordered_results],
    }
    return response_payload, ctx.pending_broadcasts
