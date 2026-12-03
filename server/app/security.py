"""Tiện ích bảo mật: băm Argon2id, mã hóa AES-256-GCM, chữ ký HMAC chính sách và JWT cho Agent."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Iterable, Optional, Tuple, Union
from urllib.parse import urlparse

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from jose import JWTError, jwt
from sqlalchemy.types import String, TypeDecorator

from . import config

_hasher = PasswordHasher()  # Argon2id, tham số mặc định của argon2-cffi (RFC 9106 low-memory)
_aes = AESGCM(config.DATA_KEY)
_ENC_PREFIX = "enc:v1:"
JWT_ALGORITHM = "HS256"


# ---------- Argon2id ----------
def hash_secret(value: str) -> str:
    return _hasher.hash(value)


def verify_secret(stored: Optional[str], value: str) -> Tuple[bool, bool]:
    """Trả về (hợp lệ, cần băm lại). Hỗ trợ đọc mã SHA-256 cũ để nâng cấp dần sang Argon2id."""
    if not stored or not value:
        return False, False
    if stored.startswith("$argon2"):
        try:
            _hasher.verify(stored, value)
            return True, _hasher.check_needs_rehash(stored)
        except (VerificationError, InvalidHashError):
            return False, False
    legacy = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return hmac.compare_digest(stored, legacy), True


# ---------- AES-256-GCM cho trường nhạy cảm ----------
def encrypt_text(value: Optional[str]) -> Optional[str]:
    if value is None or value.startswith(_ENC_PREFIX):
        return value
    nonce = os.urandom(12)
    sealed = _aes.encrypt(nonce, value.encode("utf-8"), None)
    return _ENC_PREFIX + base64.b64encode(nonce + sealed).decode()


def decrypt_text(value: Optional[str]) -> Optional[str]:
    if value is None or not value.startswith(_ENC_PREFIX):
        return value  # Dữ liệu cũ chưa mã hóa, sẽ được mã hóa lại ở lần ghi kế tiếp
    raw = base64.b64decode(value[len(_ENC_PREFIX):])
    return _aes.decrypt(raw[:12], raw[12:], None).decode("utf-8")


class EncryptedString(TypeDecorator):
    """Cột chuỗi được mã hóa AES-GCM trong SQLite, giải mã trong suốt khi đọc."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt_text(value)

    def process_result_value(self, value, dialect):
        return decrypt_text(value)


# ---------- Token ngẫu nhiên ----------
def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_equals(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a, b)


# ---------- Chữ ký toàn vẹn chính sách (F4-2) ----------
def canonical_json(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def sign_payload(key: str, payload: dict) -> str:
    return hmac.new(key.encode("utf-8"), canonical_json(payload), hashlib.sha256).hexdigest()


# ---------- JWT cho Agent (access 15 phút + refresh 30 ngày) ----------
def _encode(device_id: str, kind: str, lifetime: timedelta) -> Tuple[str, str, datetime]:
    jti = uuid.uuid4().hex
    expires = datetime.utcnow() + lifetime
    token = jwt.encode({"sub": device_id, "type": kind, "jti": jti, "exp": expires}, config.JWT_SECRET, algorithm=JWT_ALGORITHM)
    return token, jti, expires


def create_token_pair(device_id: str) -> dict:
    access, access_jti, _ = _encode(device_id, "access", timedelta(minutes=config.ACCESS_TOKEN_MINUTES))
    refresh, refresh_jti, refresh_exp = _encode(device_id, "refresh", timedelta(days=config.REFRESH_TOKEN_DAYS))
    return {
        "access_token": access,
        "refresh_token": refresh,
        "access_jti": access_jti,
        "refresh_jti": refresh_jti,
        "refresh_expires": refresh_exp,
        "token_type": "bearer",
        "expires_in": config.ACCESS_TOKEN_MINUTES * 60,
    }


def decode_token(token: str, kind: str) -> Optional[dict]:
    try:
        claims = jwt.decode(token, config.JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError:
        return None
    if claims.get("type") != kind or not claims.get("sub") or not claims.get("jti"):
        return None
    return claims


# ---------- Chuẩn hóa tên miền cấp 2 (SLD) & bảo vệ riêng tư sự kiện ----------
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_MULTI_PART_TLDS = {
    "co.uk", "org.uk", "ac.uk", "gov.uk",
    "com.vn", "edu.vn", "gov.vn", "net.vn", "org.vn", "info.vn",
    "com.au", "net.au", "org.au",
    "co.jp", "ne.jp", "or.jp",
    "com.sg", "com.tw", "com.hk", "com.cn", "com.br",
}


def normalize_second_level_domain(raw_value: Optional[str]) -> Optional[str]:
    """Chuẩn hóa URL/tên miền về Second-Level Domain hợp lệ (ví dụ: https://www.a.b.com.vn/x -> b.com.vn)."""
    value = (raw_value or "").strip().lower()
    if not value:
        return None
    if "://" in value:
        host = urlparse(value).hostname or ""
    else:
        host = value.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0]
    host = host.strip().strip(".")
    if not host or len(host) > 253 or ".." in host:
        return None
    parts = host.split(".")
    if len(parts) < 2:
        return None
    if not all(_DOMAIN_LABEL_RE.match(label) for label in parts):
        return None
    if parts[-1].isdigit():
        return None
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_PART_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def normalize_domain_list(raw_value: Union[None, str, Iterable[str]]) -> str:
    """Chuẩn hóa danh sách tên miền phân tách bằng dấu phẩy/dòng mới thành chuỗi SLD phân tách dấu phẩy."""
    if raw_value is None:
        return ""
    if isinstance(raw_value, str):
        tokens = re.split(r"[\s,;]+", raw_value.strip())
    else:
        tokens = [str(item) for item in raw_value]
    normalized = []
    seen = set()
    for token in tokens:
        token = token.strip()
        if not token:
            continue
        sld = normalize_second_level_domain(token)
        if not sld:
            raise ValueError(f"Tên miền không hợp lệ: {token}")
        if sld not in seen:
            seen.add(sld)
            normalized.append(sld)
    return ",".join(normalized)


def sanitize_event_subject(event_type: str, subject: str) -> str:
    """Chỉ giữ Second-Level Domain cho các sự kiện truy vấn/chặn web (không lưu full URL/path)."""
    clean = (subject or "").strip()
    if event_type in ("domain_query", "blocked_domain"):
        sld = normalize_second_level_domain(clean)
        if sld:
            return sld
        host = clean.lower()
        if "://" in host:
            host = urlparse(host).hostname or host
        host = host.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].split(":", 1)[0].strip(".")
        return (host or "unknown")[:255]
    return clean[:255]
