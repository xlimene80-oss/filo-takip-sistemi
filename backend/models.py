from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, Date, ForeignKey, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from db import Base


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=True)
    email = Column(String, unique=True, index=True, nullable=True)
    hashed_password = Column(String, nullable=False)
    full_name = Column(String, default="Kullanıcı")
    role = Column(String, default="viewer")  # admin, viewer
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Vehicle(Base):
    __tablename__ = "vehicles"
    id = Column(Integer, primary_key=True, index=True)
    plate = Column(String, unique=True, index=True)
    brand = Column(String)
    model = Column(String)
    year = Column(Integer)
    status = Column(String, default="active")  # active, idle, offline, stopped, alarm
    speed_limit = Column(Float, default=110.0)
    total_odometer_km = Column(Float, default=0.0)
    next_maintenance_km = Column(Float, nullable=True, default=15000.0)
    fuel_consumption_per_100km = Column(Float, default=8.5)
    inspection_date = Column(Date, nullable=True)  # Legacy alias for Muayene Bitiş Tarihi
    insurance_date = Column(Date, nullable=True)  # Legacy alias for Sigorta Bitiş Tarihi
    inspection_expiry_date = Column(Date, nullable=True)  # Muayene Bitiş Tarihi
    insurance_expiry_date = Column(Date, nullable=True)  # Sigorta/Kasko Bitiş Tarihi
    created_at = Column(DateTime, default=datetime.utcnow)

    driver = relationship("Driver", back_populates="vehicle", uselist=False)
    live_location = relationship("LiveLocation", back_populates="vehicle", uselist=False, cascade="all, delete-orphan")
    history_routes = relationship("HistoryRoute", back_populates="vehicle", cascade="all, delete-orphan")
    alerts = relationship("Alert", back_populates="vehicle")
    driving_events = relationship("DrivingEvent", back_populates="vehicle")


class Driver(Base):
    __tablename__ = "drivers"
    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String)
    phone = Column(String)
    license_no = Column(String)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True)

    vehicle = relationship("Vehicle", back_populates="driver")


class LiveLocation(Base):
    __tablename__ = "live_locations"
    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="CASCADE"), unique=True)
    latitude = Column(Float)
    longitude = Column(Float)
    speed = Column(Float)
    heading = Column(Float)
    ignition = Column(Boolean)
    is_mock = Column(Boolean, default=False)
    accuracy = Column(Float)
    last_updated = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vehicle = relationship("Vehicle", back_populates="live_location")


class HistoryRoute(Base):
    __tablename__ = "history_routes"
    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="CASCADE"), index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    speed = Column(Float)
    recorded_at = Column(DateTime, default=datetime.utcnow, index=True)

    vehicle = relationship("Vehicle", back_populates="history_routes")


class Geofence(Base):
    __tablename__ = "geofences"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    coordinates = Column(Text)  # JSON encoded string of [[lat, lng], ...]
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Alert(Base):
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True, index=True)
    plate = Column(String, index=True)
    alert_type = Column(String, index=True)  # GEOFENCE_ENTER, GEOFENCE_EXIT, MOCK_GPS, SIGNAL_LOST, SPEED_VIOLATION
    severity = Column(String, default="WARNING")  # CRITICAL, WARNING, INFO
    message = Column(Text)
    is_read = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    vehicle = relationship("Vehicle", back_populates="alerts")


class DrivingEvent(Base):
    __tablename__ = "driving_events"
    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id", ondelete="SET NULL"), nullable=True, index=True)
    driver_name = Column(String, nullable=True)
    event_type = Column(String, index=True)  # SPEEDING | HARSH_BRAKE | HARSH_ACCEL | IDLE_LONG
    speed_kmh = Column(Float, default=0.0)
    lat = Column(Float, nullable=True)
    lng = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    vehicle = relationship("Vehicle", back_populates="driving_events")


class AlertSettings(Base):
    __tablename__ = "alert_settings"
    id = Column(Integer, primary_key=True, index=True)
    default_speed_limit = Column(Float, default=110.0)
    alert_email_to = Column(String, nullable=True)
    whatsapp_manager_phone = Column(String, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
