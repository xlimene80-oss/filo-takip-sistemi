"""
HistoryRoute saklama politikası (arşivleme ve toplu silme) aracı.

Varsayılan olarak TAMAMEN KAPALIDIR (yalnızca --dry-run raporu üretir, tek bir satır silmez).
Otomatik zamanlanmış görev olarak çalışmaz; yalnızca açık onay verildiğinde:
    HISTORY_RETENTION_ENABLED=1 python backend/retention.py --days 90 --archive-dir ./archives --execute

Kullanım (güvenli önizleme / dry-run):
    python backend/retention.py --days 90
"""

import argparse
from datetime import timedelta
import gzip
import json
import os
from pathlib import Path
import sys
from typing import Optional

from sqlalchemy import delete, func

_BACKEND_DIR = str(Path(__file__).resolve().parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from db import SessionLocal, to_utc_iso, utcnow
from models import HistoryRoute

DEFAULT_RETENTION_DAYS = max(1, int(os.getenv("HISTORY_RETENTION_DAYS", "90")))
DEFAULT_BATCH_SIZE = 5000


def is_retention_enabled() -> bool:
    return (os.getenv("HISTORY_RETENTION_ENABLED") or "0").strip().lower() in {"1", "true", "yes"}


def run_history_retention(
    *,
    days: int = DEFAULT_RETENTION_DAYS,
    archive_dir: Optional[str] = None,
    execute: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    session_factory=None,
) -> dict:
    """
    Identifies (and optionally archives + batch-deletes) HistoryRoute rows older than `days`.
    Refuses to delete unless BOTH execute=True AND HISTORY_RETENTION_ENABLED=1.
    """
    if days < 1:
        raise ValueError("days en az 1 olmalıdır.")

    if execute and not is_retention_enabled():
        raise RuntimeError(
            "Saklama politikası silme işlemi kapalı (HISTORY_RETENTION_ENABLED=1 tanımlı değil). "
            "Önce --dry-run çıktısını inceleyip onayladıktan sonra HISTORY_RETENTION_ENABLED=1 ile çalıştırın."
        )

    cutoff = utcnow() - timedelta(days=days)
    make_session = session_factory or SessionLocal
    db = make_session()
    try:
        eligible_count = (
            db.query(func.count(HistoryRoute.id))
            .filter(HistoryRoute.recorded_at < cutoff)
            .scalar()
            or 0
        )

        result = {
            "mode": "execute" if execute else "dry_run",
            "retention_days": days,
            "cutoff_utc": to_utc_iso(cutoff),
            "eligible_rows": int(eligible_count),
            "archived_rows": 0,
            "archive_file": None,
            "deleted_rows": 0,
        }

        if not execute or eligible_count == 0:
            return result

        archive_path: Optional[Path] = None
        if archive_dir:
            out_dir = Path(archive_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
            archive_path = out_dir / f"history_routes_before_{cutoff.strftime('%Y%m%d')}_{stamp}.jsonl.gz"
            result["archive_file"] = str(archive_path)

        archived_total = 0
        deleted_total = 0
        gz_file = gzip.open(archive_path, "wt", encoding="utf-8") if archive_path else None
        try:
            while True:
                batch_rows = (
                    db.query(
                        HistoryRoute.id,
                        HistoryRoute.vehicle_id,
                        HistoryRoute.latitude,
                        HistoryRoute.longitude,
                        HistoryRoute.speed,
                        HistoryRoute.heading,
                        HistoryRoute.accuracy,
                        HistoryRoute.ignition,
                        HistoryRoute.is_mock,
                        HistoryRoute.recorded_at,
                        HistoryRoute.received_at,
                    )
                    .filter(HistoryRoute.recorded_at < cutoff)
                    .order_by(HistoryRoute.id.asc())
                    .limit(batch_size)
                    .all()
                )
                if not batch_rows:
                    break

                if gz_file is not None:
                    for r in batch_rows:
                        gz_file.write(
                            json.dumps(
                                {
                                    "id": r[0],
                                    "vehicle_id": r[1],
                                    "latitude": r[2],
                                    "longitude": r[3],
                                    "speed": r[4],
                                    "heading": r[5],
                                    "accuracy": r[6],
                                    "ignition": r[7],
                                    "is_mock": r[8],
                                    "recorded_at": to_utc_iso(r[9]),
                                    "received_at": to_utc_iso(r[10]),
                                }
                            )
                            + "\n"
                        )
                    archived_total += len(batch_rows)

                ids = [r[0] for r in batch_rows]
                del_res = db.execute(delete(HistoryRoute).where(HistoryRoute.id.in_(ids)))
                db.commit()
                deleted_total += int(del_res.rowcount or 0)
        finally:
            if gz_file is not None:
                gz_file.close()

        result["archived_rows"] = archived_total
        result["deleted_rows"] = deleted_total
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="HistoryRoute retention & archive tool (dry-run by default)")
    parser.add_argument("--days", type=int, default=DEFAULT_RETENTION_DAYS, help="Retention window in days (default: 90)")
    parser.add_argument("--archive-dir", type=str, default=None, help="Directory to write .jsonl.gz archive before deleting")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="Rows deleted per batch (default: 5000)")
    parser.add_argument("--execute", action="store_true", help="Actually delete rows (requires HISTORY_RETENTION_ENABLED=1)")
    args = parser.parse_args()

    try:
        summary = run_history_retention(
            days=args.days,
            archive_dir=args.archive_dir,
            execute=args.execute,
            batch_size=args.batch_size,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
