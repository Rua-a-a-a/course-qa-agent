"""Password hashing and short-lived signed bearer tokens for the course QA demo."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from app.database import get_db_path

_PASSWORD_ITERATIONS = 310_000
_TOKEN_TTL_SECONDS = 12 * 60 * 60


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _secret_path() -> Path:
    return get_db_path().parent / ".course_qa_secret"


def _load_secret() -> bytes:
    configured = os.environ.get("COURSE_QA_SECRET_KEY", "").strip()
    if configured:
        if len(configured) < 32:
            raise RuntimeError("COURSE_QA_SECRET_KEY 至少需要 32 个字符。")
        return configured.encode("utf-8")

    path = _secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        secret = path.read_bytes()
        if len(secret) < 32:
            raise RuntimeError("本地认证密钥文件无效，请检查 data/.course_qa_secret。")
        return secret
    secret = secrets.token_bytes(48)
    with os.fdopen(fd, "wb") as stream:
        stream.write(secret)
        stream.flush()
        os.fsync(stream.fileno())
    return secret


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        raise ValueError("密码长度必须为 8—128 个字符。")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${_PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds_text, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        rounds = int(rounds_text)
        if not 100_000 <= rounds <= 2_000_000:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, AttributeError):
        return False


def create_access_token(user_id: int, token_version: int = 0) -> tuple[str, int]:
    now = int(time.time())
    payload = {"sub": int(user_id), "ver": int(token_version), "iat": now, "exp": now + _TOKEN_TTL_SECONDS}
    encoded = _b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = _b64encode(hmac.new(_load_secret(), encoded.encode("ascii"), hashlib.sha256).digest())
    return f"{encoded}.{signature}", _TOKEN_TTL_SECONDS


def decode_access_token(token: str) -> dict[str, Any] | None:
    try:
        encoded, signature = token.split(".", 1)
        expected = hmac.new(_load_secret(), encoded.encode("ascii"), hashlib.sha256).digest()
        supplied = _b64decode(signature)
        if not hmac.compare_digest(expected, supplied):
            return None
        payload = json.loads(_b64decode(encoded).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        user_id = payload.get("sub")
        expires_at = payload.get("exp")
        if type(user_id) is not int or user_id <= 0 or type(expires_at) is not int:
            return None
        if expires_at <= int(time.time()):
            return None
        return payload
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError, OSError, RuntimeError):
        return None
