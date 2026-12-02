"""Personal Pluggy application credentials; never fall back to another user."""
import hashlib
import uuid

import httpx
from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.services.crypto import decrypt, encrypt
from app.core.config import Settings, get_settings
from app.models.user import User, UserPluggyCredential
from app.models.bank_connection import BankConnection
from app.services.provider_settings import can_store_secrets, resolve_settings


def enabled() -> bool:
    settings = get_settings()
    return settings.pluggy_personal_credentials_enabled and not settings.managed_instance


def digest(client_id: str) -> str:
    return hashlib.sha256(client_id.encode()).hexdigest()


async def status(session: AsyncSession, user_id: uuid.UUID) -> dict:
    row = await session.get(UserPluggyCredential, user_id) if enabled() else None
    client_id = decrypt(row.client_id_encrypted) if row else None
    return {
        "enabled": enabled(),
        "configured": bool(row and client_id and digest(client_id) == row.client_id_digest and decrypt(row.client_secret_encrypted)),
        "can_store_secrets": can_store_secrets(),
    }


async def save(session: AsyncSession, user_id: uuid.UUID, values: object) -> dict:
    if not enabled():
        raise ValueError("Personal Pluggy credentials are disabled")
    if not isinstance(values, dict) or set(values) != {"client_id", "client_secret"}:
        raise ValueError("Provide both Pluggy credentials")
    if any(not isinstance(v, str) or not v.strip() or len(v) > 4096 for v in values.values()):
        raise ValueError("Invalid Pluggy credentials")
    if not can_store_secrets():
        raise ValueError("Configure a strong instance SECRET_KEY first")
    client_id, client_secret = values["client_id"].strip(), values["client_secret"].strip()
    # Validate before replacing a working pair. Do not log upstream response bodies.
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post("https://api.pluggy.ai/auth", json={"clientId": client_id, "clientSecret": client_secret})
            response.raise_for_status()
            token = response.json().get("apiKey")
            if not isinstance(token, str) or not token:
                raise ValueError("Missing token")
    except (httpx.HTTPError, ValueError, AttributeError):
        raise ValueError("Unable to authenticate with Pluggy using these credentials") from None
    # Serialize concurrent updates by the same account. The unique digest also
    # prevents two accounts on this instance sharing one Pluggy application.
    await session.get(User, user_id, with_for_update=True)
    row = await session.get(UserPluggyCredential, user_id, populate_existing=True)
    encrypted_id, encrypted_secret = encrypt(client_id), encrypt(client_secret)
    if not encrypted_id or not encrypted_secret:
        raise ValueError("Unable to encrypt credentials")
    if row is None:
        row = UserPluggyCredential(id=user_id)
        session.add(row)
    row.client_id_digest = digest(client_id)
    row.client_id_encrypted = encrypted_id
    row.client_secret_encrypted = encrypted_secret
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ValueError("This Pluggy application is already registered") from None
    return await status(session, user_id)


async def remove(session: AsyncSession, user_id: uuid.UUID) -> dict:
    if not enabled():
        raise ValueError("Personal Pluggy credentials are disabled")
    await session.get(User, user_id, with_for_update=True)
    row = await session.get(UserPluggyCredential, user_id, populate_existing=True)
    if row is not None:
        await session.delete(row)
    await session.commit()
    return await status(session, user_id)


async def resolve_bank_settings(session: AsyncSession | None, provider: str, user_id: uuid.UUID | None = None, *, connection: BankConnection | None = None) -> Settings:
    """New links use the caller's identity; existing links use their owner's.

    A bound connection never silently switches application identities, even
    when a user rotates to a different client ID or personal mode is disabled.
    Legacy links require explicit relinking when entering personal mode.
    """
    if session is None and provider == "pluggy" and enabled():
        from app.core.database import async_session_maker
        async with async_session_maker() as owned:
            return await resolve_bank_settings(owned, provider, user_id, connection=connection)
    settings = await resolve_settings(session)
    if provider != "pluggy":
        return settings
    if not enabled():
        if connection is not None and connection.pluggy_credential_digest is not None:
            raise ValueError("Personal Pluggy mode is required for this connection")
        return settings
    settings.pluggy_client_id = ""
    settings.pluggy_client_secret = SecretStr("")
    owner = connection.user_id if connection is not None else user_id
    if session is None or owner is None:
        return settings
    row = await session.get(UserPluggyCredential, owner, populate_existing=True)
    client_id = decrypt(row.client_id_encrypted) if row else None
    secret = decrypt(row.client_secret_encrypted) if row else None
    if connection is not None and (not client_id or digest(client_id) != connection.pluggy_credential_digest):
        raise ValueError("Pluggy connection is not bound to the current personal credentials; relink it")
    if row and client_id and secret and digest(client_id) == row.client_id_digest:
        settings.pluggy_client_id = client_id
        settings.pluggy_client_secret = SecretStr(secret)
    return settings
