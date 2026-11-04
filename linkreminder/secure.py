"""Encryption for OAuth access/refresh tokens at rest (Fernet: AES-128-CBC + HMAC-SHA256).

The key comes from TOKEN_ENCRYPTION_KEY. If that is unset, a key is generated once into
data/token_key so the app still works locally; in production set the variable so the key
doesn't live next to the database.
"""
from cryptography.fernet import Fernet, InvalidToken

from . import config

_fernet = None


def _get():
    global _fernet
    if _fernet:
        return _fernet
    key = config.env("TOKEN_ENCRYPTION_KEY")
    if not key:
        path = config.DATA_DIR / "token_key"
        if not path.exists():
            path.write_text(Fernet.generate_key().decode())
        key = path.read_text().strip()
    _fernet = Fernet(key.encode())
    return _fernet


def encrypt(value):
    return _get().encrypt(value.encode()).decode() if value else None


def decrypt(value):
    if not value:
        return None
    try:
        return _get().decrypt(value.encode()).decode()
    except InvalidToken:
        raise RuntimeError("Stored token can't be decrypted (TOKEN_ENCRYPTION_KEY changed?). Reconnect the account.")
