"""
İlk yönetici (admin) kullanıcısını güvenli biçimde oluşturan komut satırı aracı.

Kullanım:
    ADMIN_EMAIL=admin@sirket.com ADMIN_PASSWORD='en-az-12-karakter-guclu-sifre' python create_admin.py

İsteğe bağlı ortam değişkeni:
    ADMIN_FULL_NAME="Sistem Yöneticisi"

Kurallar:
- Şifre en az 12 karakter olmalıdır.
- Aynı e-posta adresine sahip kullanıcı zaten varsa hiçbir değişiklik yapılmaz.
- Şifre hiçbir zaman loglanmaz veya ekrana yazdırılmaz.
"""

import os
import re
import sys
from pathlib import Path
from typing import Optional

from sqlalchemy import func

# Hem proje kökünden (python backend/create_admin.py) hem backend/ içinden çalışabilsin
_BACKEND_DIR = str(Path(__file__).resolve().parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from db import SessionLocal, run_migrations
from models import Organization, User
from security import hash_password

MIN_ADMIN_PASSWORD_LENGTH = 12
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def create_initial_admin(
    email: Optional[str] = None,
    password: Optional[str] = None,
    full_name: Optional[str] = None,
) -> str:
    """
    Ortam değişkenlerinden (veya argümanlardan) ilk admin kullanıcıyı oluşturur.

    Returns:
        "created" -> yeni admin oluşturuldu
        "exists"  -> kullanıcı zaten vardı, dokunulmadı
    Raises:
        ValueError -> e-posta veya şifre kurallara uymuyorsa
    """
    raw_email = email if email is not None else os.getenv("ADMIN_EMAIL", "")
    raw_password = password if password is not None else os.getenv("ADMIN_PASSWORD", "")
    raw_full_name = (
        full_name
        if full_name is not None
        else os.getenv("ADMIN_FULL_NAME", "Sistem Yöneticisi")
    )

    normalized_email = raw_email.strip().lower()
    if not normalized_email or len(normalized_email) > 255 or not _EMAIL_RE.match(normalized_email):
        raise ValueError("ADMIN_EMAIL geçerli bir e-posta adresi olmalıdır.")

    if not raw_password or len(raw_password) < MIN_ADMIN_PASSWORD_LENGTH:
        raise ValueError(
            f"ADMIN_PASSWORD en az {MIN_ADMIN_PASSWORD_LENGTH} karakter olmalıdır."
        )

    cleaned_full_name = raw_full_name.strip() or "Sistem Yöneticisi"

    run_migrations()
    db = SessionLocal()
    try:
        existing = (
            db.query(User)
            .filter(func.lower(User.email) == normalized_email)
            .first()
        )
        if existing:
            return "exists"

        org_slug = (os.getenv("ORGANIZATION_SLUG") or "default").strip().lower() or "default"
        org_name = (os.getenv("ORGANIZATION_NAME") or "Varsayılan Organizasyon").strip() or "Varsayılan Organizasyon"
        org = db.query(Organization).filter(Organization.slug == org_slug).first()
        if not org:
            org = Organization(name=org_name, slug=org_slug, is_active=True)
            db.add(org)
            db.flush()

        username_candidate: Optional[str] = normalized_email
        if db.query(User).filter(User.username == username_candidate).first():
            username_candidate = None

        admin_user = User(
            organization_id=org.id,
            username=username_candidate,
            email=normalized_email,
            full_name=cleaned_full_name,
            hashed_password=hash_password(raw_password),
            role="admin",
            is_active=True,
            token_version=1,
        )
        db.add(admin_user)
        db.commit()
        return "created"
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> int:
    try:
        result = create_initial_admin()
    except ValueError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1

    email = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
    if result == "exists":
        print(f"Bilgi: '{email}' kullanıcısı zaten mevcut; herhangi bir değişiklik yapılmadı.")
    else:
        print(f"Başarılı: '{email}' için admin kullanıcısı oluşturuldu.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
