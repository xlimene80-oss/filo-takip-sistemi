from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from db import Base, UTCDateTime, utcnow


class Organization(Base):
    __tablename__ = "organizations"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    slug = Column(String(80), unique=True, index=True, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(UTCDateTime(), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=1,
    )
    username = Column(String, unique=True, index=True, nullable=True)
    email = Column(String, unique=True, index=True, nullable=True)
    hashed_password = Column(String, nullable=False)
    full_name = Column(String, default="Kullanıcı")
    role = Column(String, default="viewer")  # admin, fleet_manager, viewer
    is_active = Column(Boolean, default=True)
    token_version = Column(Integer, nullable=False, default=1)
    created_at = Column(UTCDateTime(), default=utcnow)

    organization = relationship("Organization")


class Vehicle(Base):
    __tablename__ = "vehicles"
    __table_args__ = (
        UniqueConstraint("organization_id", "plate", name="uq_vehicles_org_plate"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=1,
    )
    plate = Column(String, index=True)
    brand = Column(String)
    model = Column(String)
    year = Column(Integer)
    status = Column(String, default="active")  # active, idle, offline, stopped, alarm
    speed_limit = Column(Float, default=110.0)
    signal_lost_threshold_minutes = Column(Integer, nullable=True)
    total_odometer_km = Column(Float, default=0.0)
    next_maintenance_km = Column(Float, nullable=True, default=15000.0)
    fuel_consumption_per_100km = Column(Float, default=8.5)
    inspection_date = Column(Date, nullable=True)  # Legacy alias for Muayene Bitiş Tarihi
    insurance_date = Column(Date, nullable=True)  # Legacy alias for Sigorta Bitiş Tarihi
    inspection_expiry_date = Column(Date, nullable=True)  # Muayene Bitiş Tarihi
    insurance_expiry_date = Column(Date, nullable=True)  # Sigorta/Kasko Bitiş Tarihi
    created_at = Column(UTCDateTime(), default=utcnow)
    deleted_at = Column(UTCDateTime(), nullable=True, index=True)

    driver = relationship("Driver", back_populates="vehicle", uselist=False)
    live_location = relationship(
        "LiveLocation",
        back_populates="vehicle",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    history_routes = relationship(
        "HistoryRoute",
        back_populates="vehicle",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    geofence_states = relationship(
        "VehicleGeofenceState",
        back_populates="vehicle",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    alerts = relationship("Alert", back_populates="vehicle")
    driving_events = relationship("DrivingEvent", back_populates="vehicle")
    device_keys = relationship(
        "DeviceApiKey",
        back_populates="vehicle",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    organization = relationship("Organization")


class DeviceApiKey(Base):
    __tablename__ = "device_api_keys"
    __table_args__ = (
        Index("ix_device_api_keys_vehicle_active", "vehicle_id", "is_active"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    vehicle_id = Column(
        Integer,
        ForeignKey("vehicles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    key_prefix = Column(String(16), nullable=False)
    key_hash = Column(String(128), unique=True, index=True, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    revoked_at = Column(UTCDateTime(), nullable=True)
    last_used_at = Column(UTCDateTime(), nullable=True)

    vehicle = relationship("Vehicle", back_populates="device_keys")
    organization = relationship("Organization")


class Driver(Base):
    __tablename__ = "drivers"
    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=1,
    )
    full_name = Column(String)
    phone = Column(String)
    license_no = Column(String)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True)

    vehicle = relationship("Vehicle", back_populates="driver")


class LiveLocation(Base):
    __tablename__ = "live_locations"
    __table_args__ = (
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_live_locations_latitude_range",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_live_locations_longitude_range",
        ),
        CheckConstraint(
            "speed IS NULL OR speed >= 0",
            name="ck_live_locations_speed_non_negative",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(
        Integer,
        ForeignKey("vehicles.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    latitude = Column(Float)
    longitude = Column(Float)
    speed = Column(Float)
    heading = Column(Float)
    ignition = Column(Boolean)
    is_mock = Column(Boolean, default=False)
    accuracy = Column(Float)
    device_time = Column(UTCDateTime(), nullable=True)
    last_seen_at = Column(UTCDateTime(), nullable=True)
    ignition_changed_at = Column(UTCDateTime(), nullable=True)
    idle_started_at = Column(UTCDateTime(), nullable=True)
    idle_event_emitted = Column(Boolean, nullable=False, default=False)
    signal_lost_at = Column(UTCDateTime(), nullable=True)
    last_updated = Column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    vehicle = relationship("Vehicle", back_populates="live_location")


class HistoryRoute(Base):
    __tablename__ = "history_routes"
    __table_args__ = (
        UniqueConstraint(
            "vehicle_id",
            "recorded_at",
            name="uq_history_routes_vehicle_recorded_at",
        ),
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_history_routes_latitude_range",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_history_routes_longitude_range",
        ),
        CheckConstraint(
            "speed IS NULL OR speed >= 0",
            name="ck_history_routes_speed_non_negative",
        ),
    )

    id = Column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        index=True,
        autoincrement=True,
    )
    vehicle_id = Column(
        Integer,
        ForeignKey("vehicles.id", ondelete="CASCADE"),
        nullable=False,
    )
    latitude = Column(Float)
    longitude = Column(Float)
    speed = Column(Float)
    heading = Column(Float, nullable=True)
    accuracy = Column(Float, nullable=True)
    ignition = Column(Boolean, nullable=True)
    is_mock = Column(Boolean, nullable=True, default=False)
    recorded_at = Column(UTCDateTime(), default=utcnow, nullable=False, index=True)
    received_at = Column(UTCDateTime(), default=utcnow, nullable=True)

    vehicle = relationship("Vehicle", back_populates="history_routes")


class Geofence(Base):
    __tablename__ = "geofences"
    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=1,
    )
    name = Column(String)
    coordinates = Column(Text)  # JSON encoded string of [[lat, lng], ...]
    is_active = Column(Boolean, default=True)
    created_at = Column(UTCDateTime(), default=utcnow)

    vehicle_states = relationship(
        "VehicleGeofenceState",
        back_populates="geofence",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class VehicleGeofenceState(Base):
    __tablename__ = "vehicle_geofence_state"

    vehicle_id = Column(
        Integer,
        ForeignKey("vehicles.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    geofence_id = Column(
        Integer,
        ForeignKey("geofences.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
        index=True,
    )
    is_inside = Column(Boolean, nullable=False, default=False)
    pending_inside = Column(Boolean, nullable=True)
    pending_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)

    vehicle = relationship("Vehicle", back_populates="geofence_states")
    geofence = relationship("Geofence", back_populates="vehicle_states")


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        Index(
            "ix_alerts_vehicle_type_created_at",
            "vehicle_id",
            "alert_type",
            "created_at",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=1,
    )
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True, index=True)
    geofence_id = Column(Integer, ForeignKey("geofences.id", ondelete="SET NULL"), nullable=True)
    plate = Column(String, index=True)
    alert_type = Column(String, index=True)  # GEOFENCE_ENTER, GEOFENCE_EXIT, MOCK_GPS, SIGNAL_LOST, SPEED_VIOLATION
    severity = Column(String, default="WARNING")  # CRITICAL, WARNING, INFO
    message = Column(Text)
    is_read = Column(Boolean, default=False, index=True)
    created_at = Column(UTCDateTime(), default=utcnow, index=True)

    vehicle = relationship("Vehicle", back_populates="alerts")
    reads = relationship(
        "AlertRead",
        back_populates="alert",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AlertRead(Base):
    __tablename__ = "alert_reads"

    alert_id = Column(
        Integer,
        ForeignKey("alerts.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
        index=True,
    )
    read_at = Column(UTCDateTime(), nullable=False, default=utcnow)

    alert = relationship("Alert", back_populates="reads")
    user = relationship("User")


class DrivingEvent(Base):
    __tablename__ = "driving_events"
    __table_args__ = (
        CheckConstraint(
            "lat IS NULL OR (lat >= -90 AND lat <= 90)",
            name="ck_driving_events_lat_range",
        ),
        CheckConstraint(
            "lng IS NULL OR (lng >= -180 AND lng <= 180)",
            name="ck_driving_events_lng_range",
        ),
        CheckConstraint(
            "speed_kmh IS NULL OR speed_kmh >= 0",
            name="ck_driving_events_speed_non_negative",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        default=1,
    )
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True, index=True)
    driver_name = Column(String, nullable=True)
    event_type = Column(String, index=True)  # SPEEDING | HARSH_BRAKE | HARSH_ACCEL | IDLE_LONG
    speed_kmh = Column(Float, default=0.0)
    lat = Column(Float, nullable=True)
    lng = Column(Float, nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, index=True)

    vehicle = relationship("Vehicle", back_populates="driving_events")


class AlertSettings(Base):
    __tablename__ = "alert_settings"
    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        default=1,
    )
    default_speed_limit = Column(Float, default=110.0)
    signal_lost_threshold_minutes = Column(Integer, nullable=False, default=5)
    signal_lost_ignition_off_minutes = Column(Integer, nullable=False, default=60)
    alert_email_to = Column(String, nullable=True)
    whatsapp_manager_phone = Column(String, nullable=True)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow)
