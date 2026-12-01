"""Шифрование секретов в базе данных ключом, хранящимся вне базы."""
from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken

_PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    key = os.environ.get("APP_MASTER_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "APP_MASTER_KEY не задан: сгенерируйте Fernet-ключ и добавьте его "
            "в переменные окружения приложения"
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("APP_MASTER_KEY имеет неверный формат Fernet") from exc


def is_encrypted(value: str) -> bool:
    return value.startswith(_PREFIX)


def encrypt_secret(value: str) -> str:
    token = _fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt_secret(value: str) -> str:
    if not is_encrypted(value):
        raise ValueError("секрет не имеет маркера шифрования")
    try:
        token = value[len(_PREFIX):].encode("ascii")
        return _fernet().decrypt(token).decode("utf-8")
    except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("не удалось расшифровать секрет: неверный ключ или данные") from exc
