"""Workspace personas: who the agents log in as. Secrets are sealed and never returned."""
import base64
import binascii
import hashlib
import json
import os
import re
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, field_validator, model_validator

from .common import require_secret

SECRET_FIELDS = ("password", "totp_secret", "session_token")
AVATARS = ("teal", "violet", "amber", "rose", "sky", "lime", "orange", "slate")
LIMIT = 50


def _fernet():
    key = require_secret(os.environ.get("PERSONA_SECRET"), "PERSONA_SECRET")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))


def check_key():
    """Raise at start-up when PERSONA_SECRET is missing or short."""
    _fernet()


def seal(secrets: dict) -> bytes:
    return _fernet().encrypt(json.dumps({k: v for k, v in secrets.items() if v}).encode())


def unseal(blob: bytes) -> dict:
    return json.loads(_fernet().decrypt(bytes(blob)))


def clean_totp(value: str) -> str:
    """Upper-case base32 without spaces or padding; raises ValueError when it is not base32."""
    text = re.sub(r"[\s-]", "", value).upper().rstrip("=")
    if len(text) < 16:
        raise ValueError("A TOTP secret is at least 16 base32 characters")
    try:
        base64.b32decode(text + "=" * (-len(text) % 8))
    except (binascii.Error, ValueError):
        raise ValueError("The TOTP secret must be base32 (letters A–Z and digits 2–7)")
    return text


class PersonaIn(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    role: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=1000)
    avatar: Literal[AVATARS] = "teal"
    login_url: str | None = Field(default=None, max_length=500, pattern=r"^https?://")
    # Inside an environment the sign-in page is one of its targets plus a path; the API composes login_url from them.
    environment_id: str | None = Field(default=None, max_length=80)
    login_target: str | None = Field(default=None, max_length=500)
    login_path: str | None = Field(default=None, max_length=400)
    username: str = Field(min_length=1, max_length=200)
    login_method: Literal["password", "password_totp", "email_link", "session"] = "password"
    password: str | None = Field(default=None, max_length=500)
    totp_secret: str | None = Field(default=None, max_length=200)
    session_token: str | None = Field(default=None, max_length=8000)
    # A test inbox for sign-in links and codes; email_link personas get the workspace default when this is empty.
    inbox_provider: Literal["mailtm", "testmail", "mailosaur", "webhook"] | None = None

    @field_validator("password", "session_token")
    @classmethod
    def long_enough(cls, value):
        if value is not None and value != "" and len(value) < 4:
            raise ValueError("Secrets shorter than 4 characters cannot be kept out of logs and reports")
        return value or None

    @field_validator("totp_secret")
    @classmethod
    def base32(cls, value):
        return clean_totp(value) if value else None

    def secrets(self) -> dict:
        return {k: getattr(self, k) for k in SECRET_FIELDS if getattr(self, k)}

    @model_validator(mode="after")
    def secrets_for_method(self):
        self.username = self.username.strip()
        return self


def required_for(method: str) -> tuple[str, ...]:
    return {"password": ("password",), "password_totp": ("password", "totp_secret"), "session": ("session_token",)}.get(method, ())


def public_persona(row: dict, saved: list[str]) -> dict:
    return {k: row[k] for k in ("id", "name", "role", "description", "avatar", "login_url", "username", "login_method", "updated")} | {
        "secrets_saved": [k for k in SECRET_FIELDS if k in saved],
        "inbox_provider": row.get("inbox_provider"), "inbox_address": row.get("inbox_address")}


class PersonaSecret(BaseModel):
    """One persona as the Worker receives it for a single assessment (secrets included, sealed at rest)."""
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    role: str = Field(max_length=60)
    description: str = Field(default="", max_length=1000)
    login_url: str = Field(max_length=500, pattern=r"^https?://")
    username: str = Field(max_length=200)
    login_method: Literal["password", "password_totp", "email_link", "session"]
    password: str | None = Field(default=None, max_length=500)
    totp_secret: str | None = Field(default=None, max_length=200)
    session_token: str | None = Field(default=None, max_length=8000)
    inbox: dict | None = None
