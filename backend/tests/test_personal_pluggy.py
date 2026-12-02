"""Isolation for independent Meu Pluggy applications."""
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import get_settings
from app.core.access_token_scopes import required_scope
from app.models.user import UserPluggyCredential
from app.services import personal_pluggy
from app.providers.pluggy import PluggyProvider

URL = "/api/connections/personal-pluggy"


@pytest.fixture
def personal_mode(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "pluggy_personal_credentials_enabled", True)
    monkeypatch.setattr(settings, "managed_instance", False)
    monkeypatch.setattr(settings, "pluggy_client_id", "global-id")
    monkeypatch.setattr(settings, "pluggy_client_secret", SecretStr("global-secret"))
    return settings


def _auth_response():
    return httpx.Response(200, json={"apiKey": "synthetic-token"}, request=httpx.Request("POST", "https://api.pluggy.ai/auth"))


async def test_independent_credentials_and_no_global_fallback(client, auth_headers, admin_auth_headers, test_user, test_superuser, session, personal_mode):
    assert (await client.get(URL, headers=auth_headers)).json()["configured"] is False
    assert not (await personal_pluggy.resolve_bank_settings(session, "pluggy", test_user.id)).pluggy_client_id
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_auth_response())):
        a = await client.put(URL, headers=auth_headers, json={"client_id": "alice-id", "client_secret": "alice-secret"})
        b = await client.put(URL, headers=admin_auth_headers, json={"client_id": "bob-id", "client_secret": "bob-secret"})
        duplicate = await client.put(URL, headers=admin_auth_headers, json={"client_id": "alice-id", "client_secret": "alice-secret"})
    assert a.status_code == b.status_code == 200
    assert duplicate.status_code == 400
    assert "alice-secret" not in a.text and "alice-id" not in a.text
    row = await session.get(UserPluggyCredential, test_user.id)
    assert row and "alice-secret" not in row.client_secret_encrypted
    first = await personal_pluggy.resolve_bank_settings(session, "pluggy", test_user.id)
    second = await personal_pluggy.resolve_bank_settings(session, "pluggy", test_superuser.id)
    assert first.pluggy_client_id == "alice-id"
    assert second.pluggy_client_id == "bob-id"
    assert first.pluggy_client_secret.get_secret_value() == "alice-secret"
    assert second.pluggy_client_secret.get_secret_value() == "bob-secret"
    assert (await client.delete(URL, headers=auth_headers)).json()["configured"] is False
    assert not (await personal_pluggy.resolve_bank_settings(session, "pluggy", test_user.id)).pluggy_client_id
    assert (await personal_pluggy.resolve_bank_settings(session, "pluggy", test_superuser.id)).pluggy_client_id == "bob-id"


async def test_sync_uses_owner_and_never_switches_identity(session, test_connection, test_superuser, personal_mode):
    owner = test_connection.user_id
    test_connection.provider = "pluggy"
    test_connection.pluggy_credential_digest = personal_pluggy.digest("owner-id")
    await session.commit()
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_auth_response())):
        await personal_pluggy.save(session, owner, {"client_id": "owner-id", "client_secret": "owner-secret"})
        await personal_pluggy.save(session, test_superuser.id, {"client_id": "other-id", "client_secret": "other-secret"})
        settings = await personal_pluggy.resolve_bank_settings(session, "pluggy", test_superuser.id, connection=test_connection)
        assert settings.pluggy_client_id == "owner-id"
        await personal_pluggy.save(session, owner, {"client_id": "new-id", "client_secret": "new-secret"})
        with pytest.raises(ValueError, match="not bound"):
            await personal_pluggy.resolve_bank_settings(session, "pluggy", connection=test_connection)
    personal_mode.pluggy_personal_credentials_enabled = False
    with pytest.raises(ValueError, match="Personal Pluggy mode"):
        await personal_pluggy.resolve_bank_settings(session, "pluggy", connection=test_connection)


async def test_invalid_pair_does_not_replace_saved_credentials(session, test_user, personal_mode):
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_auth_response())):
        await personal_pluggy.save(session, test_user.id, {"client_id": "valid", "client_secret": "secret"})
    refused = httpx.Response(401, json={"message": "do not echo this"}, request=httpx.Request("POST", "https://api.pluggy.ai/auth"))
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=refused)):
        with pytest.raises(ValueError, match="Unable to authenticate"):
            await personal_pluggy.save(session, test_user.id, {"client_id": "invalid", "client_secret": "wrong"})
    assert (await personal_pluggy.resolve_bank_settings(session, "pluggy", test_user.id)).pluggy_client_id == "valid"


async def test_no_api_token_access_and_legacy_mode(client, auth_headers, personal_mode):
    assert required_scope("PUT", URL) is None
    assert required_scope("GET", URL) is None
    assert (await client.get(URL)).status_code == 401
    personal_mode.pluggy_personal_credentials_enabled = False
    assert (await client.get(URL, headers=auth_headers)).status_code == 404


async def test_connect_token_uses_documented_options(personal_mode):
    provider = PluggyProvider(settings=personal_mode)
    response = httpx.Response(200, json={"accessToken": "widget-token"}, request=httpx.Request("POST", "https://api.pluggy.ai/connect_token"))
    with patch.object(provider, "_headers", new=AsyncMock(return_value={})), patch("httpx.AsyncClient.post", new=AsyncMock(return_value=response)) as post:
        await provider.create_connect_token("owner", item_id="item")
    assert post.await_args.kwargs["json"] == {"options": {"clientUserId": "owner"}, "itemId": "item"}


async def test_callback_refuses_foreign_item_before_reading_accounts(personal_mode):
    provider = PluggyProvider(settings=personal_mode)
    response = httpx.Response(200, json={"clientUserId": "another-user"}, request=httpx.Request("GET", "https://api.pluggy.ai/items/item"))
    with patch.object(provider, "_headers", new=AsyncMock(return_value={})), patch("httpx.AsyncClient.get", new=AsyncMock(return_value=response)) as get:
        with pytest.raises(ValueError, match="does not belong"):
            await provider.handle_oauth_callback("item", expected_user_id="owner")
    assert get.await_count == 1


async def test_foreign_workspace_member_cannot_replace_personal_connection(session, test_connection, test_superuser, personal_mode):
    from app.services.connection_service import handle_oauth_callback

    test_connection.provider = "pluggy"
    test_connection.pluggy_credential_digest = personal_pluggy.digest("owner-id")
    await session.commit()
    with pytest.raises(ValueError, match="Only the connection owner"):
        await handle_oauth_callback(session, test_connection.workspace_id, test_superuser.id, test_connection.external_id, provider_name="pluggy", reconnect_connection_id=test_connection.id)


async def test_legacy_connection_fails_closed_in_personal_mode(session, test_connection, personal_mode):
    test_connection.provider = "pluggy"
    await session.commit()
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_auth_response())):
        await personal_pluggy.save(session, test_connection.user_id, {"client_id": "owner-id", "client_secret": "owner-secret"})
    with pytest.raises(ValueError, match="not bound"):
        await personal_pluggy.resolve_bank_settings(session, "pluggy", connection=test_connection)


async def test_auth_cache_does_not_cross_personal_identities(monkeypatch, personal_mode):
    monkeypatch.setattr(PluggyProvider, "_auth_cache", None)
    a = personal_mode.model_copy(deep=True)
    b = personal_mode.model_copy(deep=True)
    a.pluggy_client_id, a.pluggy_client_secret = "a-id", SecretStr("a-secret")
    b.pluggy_client_id, b.pluggy_client_secret = "b-id", SecretStr("b-secret")
    async def authenticate(_url, *, json):
        return httpx.Response(200, json={"apiKey": json["clientId"] + "-token"}, request=httpx.Request("POST", "https://api.pluggy.ai/auth"))
    with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=authenticate)) as post:
        assert await PluggyProvider(settings=a)._ensure_api_key() == "a-id-token"
        assert await PluggyProvider(settings=a)._ensure_api_key() == "a-id-token"
        assert await PluggyProvider(settings=b)._ensure_api_key() == "b-id-token"
        assert await PluggyProvider(settings=a)._ensure_api_key() == "a-id-token"
        assert post.await_count == 3
    assert PluggyProvider._auth_cache is not None
    assert "a-secret" not in repr(PluggyProvider._auth_cache)
