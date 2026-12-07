import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import warnings
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MIN_SECRET_LENGTH = 32
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_SECONDS = int(os.getenv("JWT_EXPIRE_SECONDS", str(60 * 60)))  # 1 hour default
JWT_REFRESH_EXPIRE_SECONDS = int(os.getenv("JWT_REFRESH_EXPIRE_SECONDS", str(60 * 60 * 24 * 7)))  # 7 days
PBKDF2_ITERATIONS = 600_000

LOGIN_MAX_ATTEMPTS = max(1, int(os.getenv("LOGIN_MAX_ATTEMPTS", "5")))
LOGIN_WINDOW_SECONDS = max(10, int(os.getenv("LOGIN_WINDOW_SECONDS", "900")))   # 15 min
LOGIN_LOCKOUT_SECONDS = max(10, int(os.getenv("LOGIN_LOCKOUT_SECONDS", "900")))  # 15 min


def get_app_env() -> str:
    """Returns normalized APP_ENV, defaulting fail-closed to 'production'."""
    raw = os.getenv("APP_ENV")
    if not raw or not raw.strip():
        return "production"
    return raw.strip().lower()


def is_development() -> bool:
    return get_app_env() == "development"


def is_production() -> bool:
    return not is_development()


def _load_required_secrets() -> tuple[str, str]:
    """
    Loads JWT_SECRET_KEY and DEVICE_API_KEY from environment variables.
    - In production (or any non-development APP_ENV): both must be set and >= 32 chars,
      otherwise raises RuntimeError to halt startup immediately.
    - In development: missing values emit a warning and fall back to ephemeral random secrets;
      short values (< 32 chars) emit a warning.
    """
    app_env = get_app_env()
    jwt_secret = (os.getenv("JWT_SECRET_KEY") or "").strip()
    device_key = (os.getenv("DEVICE_API_KEY") or "").strip()

    if app_env != "development":
        errors = []
        for var_name, value in (
            ("JWT_SECRET_KEY", jwt_secret),
            ("DEVICE_API_KEY", device_key),
        ):
            if not value:
                errors.append(
                    f"{var_name} ortam değişkeni eksik (APP_ENV={app_env})."
                )
            elif len(value) < MIN_SECRET_LENGTH:
                errors.append(
                    f"{var_name} en az {MIN_SECRET_LENGTH} karakter olmalıdır "
                    f"(mevcut uzunluk: {len(value)})."
                )
        if errors:
            raise RuntimeError(
                "Güvenlik yapılandırma hatası — uygulama başlatılamadı:\n- "
                + "\n- ".join(errors)
            )
        return jwt_secret, device_key

    # Development mode
    if not jwt_secret:
        jwt_secret = secrets.token_urlsafe(32)
        msg = (
            "UYARI: JWT_SECRET_KEY tanımlı değil (APP_ENV=development). "
            "Geçici rastgele anahtar üretildi; yeniden başlatmada tokenlar geçersiz olur."
        )
        logger.warning(msg)
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
    elif len(jwt_secret) < MIN_SECRET_LENGTH:
        msg = (
            f"UYARI: JWT_SECRET_KEY {MIN_SECRET_LENGTH} karakterden kısa "
            f"(mevcut: {len(jwt_secret)}). Production ortamında reddedilecektir."
        )
        logger.warning(msg)
        warnings.warn(msg, RuntimeWarning, stacklevel=2)

    if not device_key:
        device_key = secrets.token_urlsafe(32)
        msg = (
            "UYARI: DEVICE_API_KEY tanımlı değil (APP_ENV=development). "
            "Geçici rastgele cihaz API anahtarı üretildi."
        )
        logger.warning(msg)
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
    elif len(device_key) < MIN_SECRET_LENGTH:
        msg = (
            f"UYARI: DEVICE_API_KEY {MIN_SECRET_LENGTH} karakterden kısa "
            f"(mevcut: {len(device_key)}). Production ortamında reddedilecektir."
        )
        logger.warning(msg)
        warnings.warn(msg, RuntimeWarning, stacklevel=2)

    return jwt_secret, device_key


APP_ENV = get_app_env()
JWT_SECRET_KEY, DEVICE_API_KEY = _load_required_secrets()


def validate_security_config() -> None:
    """Re-validates active security secrets at startup."""
    if is_production():
        if not JWT_SECRET_KEY or len(JWT_SECRET_KEY) < MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"JWT_SECRET_KEY eksik veya {MIN_SECRET_LENGTH} karakterden kısa."
            )
        if not DEVICE_API_KEY or len(DEVICE_API_KEY) < MIN_SECRET_LENGTH:
            raise RuntimeError(
                f"DEVICE_API_KEY eksik veya {MIN_SECRET_LENGTH} karakterden kısa."
            )


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    parts = hashed_password.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = parts[2]
        expected_hex = parts[3]
    except ValueError:
        return False

    dk = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    )
    return hmac.compare_digest(dk.hex(), expected_hex)


def needs_password_rehash(hashed_password: str) -> bool:
    """Returns True if an existing PBKDF2 hash uses fewer iterations than PBKDF2_ITERATIONS."""
    if not hashed_password:
        return True
    parts = hashed_password.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return True
    try:
        return int(parts[1]) < PBKDF2_ITERATIONS
    except ValueError:
        return True


def _encode_jwt(payload: Dict[str, Any], expires_seconds: int) -> str:
    now = int(time.time())
    exp = now + expires_seconds
    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    full_payload = {**payload, "iat": now, "exp": exp}

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(full_payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    signature = hmac.new(
        JWT_SECRET_KEY.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def _decode_jwt(token: str) -> Optional[Dict[str, Any]]:
    if not token or token.count(".") != 2:
        return None
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(
            JWT_SECRET_KEY.encode("utf-8"),
            signing_input,
            hashlib.sha256,
        ).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None

        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        if header.get("alg") != JWT_ALGORITHM:
            return None

        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        exp = payload.get("exp")
        if exp is None or int(time.time()) > int(exp):
            return None
        return payload
    except Exception:
        return None


def create_access_token(data: Dict[str, Any], expires_seconds: Optional[int] = None) -> str:
    ttl = expires_seconds if expires_seconds is not None else JWT_EXPIRE_SECONDS
    return _encode_jwt({"typ": "access", **data}, ttl)


def create_refresh_token(data: Dict[str, Any], expires_seconds: Optional[int] = None) -> str:
    ttl = expires_seconds if expires_seconds is not None else JWT_REFRESH_EXPIRE_SECONDS
    return _encode_jwt({**data, "typ": "refresh"}, ttl)


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    payload = _decode_jwt(token)
    if not payload:
        return None
    if payload.get("typ") == "refresh":
        return None
    return payload


def decode_refresh_token(token: str) -> Optional[Dict[str, Any]]:
    payload = _decode_jwt(token)
    if not payload or payload.get("typ") != "refresh":
        return None
    return payload


def hash_device_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()


def generate_device_api_key() -> Tuple[str, str, str]:
    """Generates a per-vehicle device API key. Returns (raw_key, key_prefix, sha256_hex)."""
    raw_key = f"flk_{secrets.token_urlsafe(32)}"
    return raw_key, raw_key[:12], hash_device_api_key(raw_key)


def is_legacy_shared_device_key_allowed() -> bool:
    raw = (os.getenv("ALLOW_LEGACY_SHARED_DEVICE_KEY") or "0").strip().lower()
    return raw in {"1", "true", "yes"}


def verify_device_api_key(api_key: Optional[str]) -> bool:
    if not api_key:
        return False
    return hmac.compare_digest(api_key.strip(), DEVICE_API_KEY)


class LoginRateLimiter:
    """In-memory IP + email login rate limiter and temporary lockout."""

    def __init__(
        self,
        max_attempts: int = LOGIN_MAX_ATTEMPTS,
        window_seconds: int = LOGIN_WINDOW_SECONDS,
        lockout_seconds: int = LOGIN_LOCKOUT_SECONDS,
    ):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._lock = threading.Lock()
        self._attempts: Dict[Tuple[str, str], List[float]] = {}
        self._locked_until: Dict[Tuple[str, str], float] = {}

    def _key(self, client_ip: str, email: str) -> Tuple[str, str]:
        return ((client_ip or "unknown").strip(), (email or "").strip().lower())

    def check_locked(self, client_ip: str, email: str) -> Optional[int]:
        key = self._key(client_ip, email)
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key)
            if until is None:
                return None
            remaining = until - now
            if remaining <= 0:
                self._locked_until.pop(key, None)
                self._attempts.pop(key, None)
                return None
            return max(1, int(remaining + 0.999))

    def record_failure(self, client_ip: str, email: str) -> Optional[int]:
        key = self._key(client_ip, email)
        now = time.monotonic()
        with self._lock:
            # Opportunistic cleanup to keep memory bounded
            if len(self._attempts) > 5000:
                cutoff = now - self.window_seconds
                for k in [k for k, ts_list in self._attempts.items() if not ts_list or ts_list[-1] < cutoff]:
                    self._attempts.pop(k, None)
                    self._locked_until.pop(k, None)

            cutoff = now - self.window_seconds
            recent = [t for t in self._attempts.get(key, []) if t >= cutoff]
            recent.append(now)
            self._attempts[key] = recent
            if len(recent) >= self.max_attempts:
                self._locked_until[key] = now + self.lockout_seconds
                return self.lockout_seconds
            return None

    def record_success(self, client_ip: str, email: str) -> None:
        key = self._key(client_ip, email)
        with self._lock:
            self._attempts.pop(key, None)
            self._locked_until.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()
            self._locked_until.clear()


login_rate_limiter = LoginRateLimiter()
