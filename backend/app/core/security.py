from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from typing import Any

from cryptography.fernet import Fernet
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


def generate_uuidv7() -> str:
    """Genera un UUIDv7 ordenable por tiempo (RFC 9562), compatible con PG 18 y SQLite."""
    timestamp_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand_a = int.from_bytes(os.urandom(2), "big") & 0x0FFF
    rand_b = int.from_bytes(os.urandom(8), "big") & 0x3FFFFFFFFFFFFFFF
    value = (timestamp_ms << 80) | (0x7 << 76) | (rand_a << 64) | (0x2 << 62) | rand_b
    return str(uuid.UUID(int=value))


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt_b64, dk_b64 = stored_hash.split("$", 2)
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def canonical_args_sha256(tool_name: str, action_name: str, arguments: dict[str, Any]) -> str:
    """Hash determinista de (tool, action, args) para aprobaciones de uso único."""
    payload = json.dumps(
        {"tool": tool_name, "action": action_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SecretVault:
    """Cifrado simétrico de credenciales externas en reposo."""

    def __init__(self, master_key: str) -> None:
        self._fernet = Fernet(self._normalize_key(master_key))

    @staticmethod
    def _normalize_key(master_key: str) -> bytes:
        raw = master_key.encode("utf-8")
        try:
            Fernet(raw)
            return raw
        except Exception:
            digest = hashlib.sha256(raw).digest()
            return base64.urlsafe_b64encode(digest)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")


_SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{10,})\b"),
    re.compile(r"\b(ghp_[A-Za-z0-9]{10,})\b"),
    re.compile(r"\b(github_pat_[A-Za-z0-9_]{10,})\b"),
]
_SENSITIVE_KEY_WORDS = ("secret", "token", "password", "api_key", "apikey", "authorization")


def redact_text(text: str, extra_secrets: list[str] | None = None) -> str:
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    for secret in extra_secrets or []:
        if secret and len(secret) >= 6:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def redact_structure(data: Any, extra_secrets: list[str] | None = None) -> Any:
    if isinstance(data, str):
        return redact_text(data, extra_secrets)
    if isinstance(data, list):
        return [redact_structure(item, extra_secrets) for item in data]
    if isinstance(data, dict):
        result: dict[str, Any] = {}
        for k, v in data.items():
            if any(word in str(k).lower() for word in _SENSITIVE_KEY_WORDS):
                result[k] = "[REDACTED]"
            else:
                result[k] = redact_structure(v, extra_secrets)
        return result
    return data


class SessionManager:
    """Firma y verifica cookies de sesión HttpOnly para el usuario owner."""

    def __init__(self, secret: str, max_age_seconds: int) -> None:
        self._serializer = URLSafeTimedSerializer(secret_key=secret, salt="mb-ade-session-v1")
        self._max_age = max_age_seconds

    def create_token(self, user_id: str, email: str) -> str:
        return self._serializer.dumps({"sub": user_id, "email": email})

    def verify_token(self, token: str) -> dict[str, str] | None:
        try:
            data = self._serializer.loads(token, max_age=self._max_age)
            if isinstance(data, dict) and "sub" in data and "email" in data:
                return {"sub": str(data["sub"]), "email": str(data["email"])}
            return None
        except (BadSignature, SignatureExpired):
            return None
