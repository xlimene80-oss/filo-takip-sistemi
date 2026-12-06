from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from db import Base

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    role = Column(String)  # admin, fleet_manager, viewer
    created_at = Column(DateTime, default=datetime.utcnow)

class Vehicle(Base):
    __tablename__ = "vehicles"
    id = Column(Integer, primary_key=True, index=True)
    plate = Column(String, unique=True, index=True)
    brand = Column(String)
    model = Column(String)
    year = Column(Integer)
    status = Column(String, default="active")  # active, idle, offline, alarm
    created_at = Column(DateTime, default=datetime.utcnow)

    driver = relationship("Driver", back_populates="vehicle", uselist=False)
    live_location = relationship("LiveLocation", back_populates="vehicle", uselist=False)
    history_routes = relationship("HistoryRoute", back_populates="vehicle")

class Driver(Base):
    __tablename__ = "drivers"
    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String)
    phone = Column(String)
    license_no = Column(String)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), nullable=True)

    vehicle = relationship("Vehicle", back_populates="driver")

class LiveLocation(Base):
    __tablename__ = "live_locations"
    id = Column(Integer, primary_key=True, index=True)
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"), unique=True)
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
    vehicle_id = Column(Integer, ForeignKey("vehicles.id"))
    latitude = Column(Float)
    longitude = Column(Float)
    speed = Column(Float)
    recorded_at = Column(DateTime, default=datetime.utcnow)

    vehicle = relationship("Vehicle", back_populates="history_routes")

class Geofence(Base):
    __tablename__ = "geofences"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    coordinates = Column(Text)  # JSON encoded string of coordinates
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
