from datetime import datetime, timedelta
from typing import Dict, Optional

from sqlalchemy.orm import Session

from db import ensure_utc, to_utc_iso, utcnow
from models import Alert


def serialize_alert(a: Alert, is_read: Optional[bool] = None) -> dict:
    return {
        "id": a.id,
        "vehicle_id": a.vehicle_id,
        "plate": a.plate,
        "alert_type": a.alert_type,
        "severity": a.severity,
        "message": a.message,
        "is_read": bool(a.is_read) if is_read is None else bool(is_read),
        "created_at": to_utc_iso(a.created_at) if a.created_at else None,
    }


def make_alert_dedupe_key(
    vehicle_id: Optional[int],
    alert_type: str,
    geofence_id: Optional[int] = None,
) -> str:
    if geofence_id is not None:
        return f"{vehicle_id}:{alert_type}:{geofence_id}"
    return f"{vehicle_id}:{alert_type}"


def create_alert_record(
    db: Session,
    vehicle_id: Optional[int],
    plate: str,
    alert_type: str,
    severity: str,
    message: str,
    geofence_id: Optional[int] = None,
    *,
    organization_id: int = 1,
    created_at: Optional[datetime] = None,
    dedupe_window_seconds: Optional[float] = None,
    dedupe_key: Optional[str] = None,
    dedupe_cache: Optional[Dict[str, datetime]] = None,
    dedupe_check_db: bool = True,
    dedupe_time: Optional[datetime] = None,
) -> Optional[Alert]:
    """
    Creates an Alert row with optional generic deduplication by (vehicle_id, alert_type[, geofence_id])
    within `dedupe_window_seconds`.

    Returns:
        Alert instance if created, or None if suppressed by an existing alert in the dedupe window.
    """
    now = ensure_utc(created_at) if created_at is not None else utcnow()
    ref_time = ensure_utc(dedupe_time) if dedupe_time is not None else now

    if dedupe_window_seconds is not None and dedupe_window_seconds > 0:
        key = dedupe_key or make_alert_dedupe_key(vehicle_id, alert_type, geofence_id)
        if dedupe_cache is not None:
            cached_at = dedupe_cache.get(key)
            if cached_at is not None and (ref_time - ensure_utc(cached_at)).total_seconds() < dedupe_window_seconds:
                return None

        if dedupe_check_db and vehicle_id is not None:
            cutoff = ref_time - timedelta(seconds=dedupe_window_seconds)
            q = db.query(Alert.created_at).filter(
                Alert.organization_id == organization_id,
                Alert.vehicle_id == vehicle_id,
                Alert.alert_type == alert_type,
                Alert.created_at >= cutoff,
            )
            if geofence_id is not None:
                q = q.filter(Alert.geofence_id == geofence_id)
            existing = q.order_by(Alert.created_at.desc()).first()
            if existing is not None:
                if dedupe_cache is not None and existing[0] is not None:
                    dedupe_cache[key] = ensure_utc(existing[0])
                return None

        if dedupe_cache is not None:
            dedupe_cache[key] = ref_time

    alert = Alert(
        organization_id=organization_id,
        vehicle_id=vehicle_id,
        geofence_id=geofence_id,
        plate=plate,
        alert_type=alert_type,
        severity=severity,
        message=message,
        is_read=False,
        created_at=now,
    )
    db.add(alert)
    db.flush()
    return alert


def build_alarm_broadcast(
    alert: Alert,
    *,
    title: str,
    geofence_name: Optional[str] = None,
) -> dict:
    payload = {
        "type": "ALARM",
        "level": alert.severity,
        "alert_type": alert.alert_type,
        "title": title,
        "vehicle_id": alert.vehicle_id,
        "plate": alert.plate,
        "message": alert.message,
        "alert": serialize_alert(alert, is_read=False),
        "_organization_id": alert.organization_id,
    }
    if geofence_name is not None:
        payload["geofence_name"] = geofence_name
    return payload
