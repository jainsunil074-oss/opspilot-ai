"""Symmetric encryption for integration secrets at rest (Fernet / AES-128-CBC + HMAC-SHA256)."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


class SecretCipher:
    def __init__(self, key_material: str) -> None:
        if not key_material:
            raise ValueError("Encryption key material is required")
        key = base64.urlsafe_b64encode(hashlib.sha256(key_material.encode()).digest())
        self._fernet = Fernet(key)

    def encrypt(self, data: dict[str, Any]) -> bytes:
        return self._fernet.encrypt(json.dumps(data).encode())

    def decrypt(self, token: bytes | None) -> dict[str, Any]:
        if not token:
            return {}
        try:
            return dict(json.loads(self._fernet.decrypt(token)))
        except InvalidToken as exc:
            raise ValueError(
                "Stored integration secrets cannot be decrypted (key changed?)"
            ) from exc


def mask(secret: str | None) -> str | None:
    if not secret:
        return None
    return f"••••{secret[-4:]}" if len(secret) >= 16 else "••••"
