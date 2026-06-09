import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .settings import Settings, get_settings


bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str


def _decode_hs256(token: str, secret: str) -> dict:
    try:
        encoded_header, encoded_payload, encoded_signature = token.split(".")
        signing_input = f"{encoded_header}.{encoded_payload}".encode()
        expected = hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
        actual = base64.urlsafe_b64decode(encoded_signature + "=" * (-len(encoded_signature) % 4))
        if not hmac.compare_digest(actual, expected):
            raise ValueError("signature mismatch")
        header = json.loads(
            base64.urlsafe_b64decode(encoded_header + "=" * (-len(encoded_header) % 4))
        )
        payload = json.loads(
            base64.urlsafe_b64decode(encoded_payload + "=" * (-len(encoded_payload) % 4))
        )
        if header.get("alg") != "HS256":
            raise ValueError("unsupported algorithm")
        if "exp" in payload and float(payload["exp"]) < time.time():
            raise ValueError("token expired")
        return payload
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=401, detail="Invalid bearer token") from exc


def current_principal(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    settings: Settings = Depends(get_settings),
) -> Principal:
    if settings.demo_mode:
        return Principal(subject="demo-user", role="analyst")
    if credentials is None:
        raise HTTPException(status_code=401, detail="Bearer token required")
    if settings.jwt_algorithm != "HS256":
        raise HTTPException(status_code=500, detail="Unsupported JWT configuration")
    payload = _decode_hs256(credentials.credentials, settings.jwt_secret)
    subject = payload.get("sub")
    role = payload.get("role", "viewer")
    if not subject:
        raise HTTPException(status_code=401, detail="Token subject missing")
    return Principal(subject=str(subject), role=str(role))
