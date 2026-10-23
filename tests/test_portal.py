import asyncio
import secrets
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from cryptography.fernet import Fernet

from minutes_bot.models import utcnow
from minutes_bot.portal import SESSION_COOKIE, STATE_COOKIE, Portal, PortalSettings, digest

ORIGIN = "https://dcon-manage.iy0306.com"
ISSUER = "https://taskly-auth-api.iy0306.com"
USER = {"sub": "42", "email": "owner@example.test", "name": "運用担当"}
TOKENS = {
    "access_token": "private-access-token",
    "refresh_token": "private-refresh-token",
    "token_type": "Bearer",
    "expires_in": 900,
    "scope": "taskly:login",
}


@pytest_asyncio.fixture
async def portal(tmp_path):
    settings = PortalSettings(
        _env_file=None,
        data_dir=tmp_path,
        portal_session_key=Fernet.generate_key().decode(),
        taskly_allowed_user_ids="42",
        portal_public_dir=Path(__file__).parents[1] / "docs/oauth-site",
    )
    result = Portal(settings)
    client = TestClient(TestServer(result.app))
    await client.start_server()
    yield result, client
    await client.close()


async def request(client, method, path, *, cookie="", **kwargs):
    headers = {"Host": urlparse(ORIGIN).netloc}
    if cookie:
        headers["Cookie"] = cookie
    headers.update(kwargs.pop("headers", {}))
    return await client.request(method, path, headers=headers, allow_redirects=False, **kwargs)


def session(portal, expires_in=900):
    value = secrets.token_urlsafe(32)
    payload = {
        "tokens": TOKENS,
        "user": USER,
        "token_expires": time.time() + expires_in,
        "csrf": "valid-csrf",
    }
    portal.save_session(digest(value), payload, time.time() + 3600)
    return f"{SESSION_COOKIE}={value}"


def mock_auth(respx_mock):
    respx_mock.get(ISSUER + "/oauth/userinfo").mock(return_value=httpx.Response(200, json=USER))
    respx_mock.post(ISSUER + "/oauth/token").mock(return_value=httpx.Response(200, json=TOKENS))
    respx_mock.post(ISSUER + "/oauth/revoke").mock(return_value=httpx.Response(200))


async def begin(client):
    response = await request(client, "GET", "/auth/start")
    assert response.status == 302
    query = parse_qs(urlparse(response.headers["Location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [ORIGIN + "/auth/callback"]
    state = query["state"][0]
    return state, f"{STATE_COOKIE}={state}"


async def test_public_page_and_private_data_boundary(portal, respx_mock):
    app, client = portal
    response = await request(client, "GET", "/")
    assert response.status == 200
    assert "Taskly" in await response.text()
    response = await request(client, "GET", "/dashboard")
    assert response.status == 302
    assert response.headers["Location"] == "/auth/start"
    assert response.headers["Cache-Control"] == "no-store"
    assert not respx_mock.calls
    response = await request(client, "GET", "/dashboard", headers={"Host": "attacker.test"})
    assert response.status == 400


async def test_oauth_state_cookie_issuer_and_replay_are_checked(portal, respx_mock):
    app, client = portal
    mock_auth(respx_mock)
    state, cookie = await begin(client)
    callback = f"/auth/callback?state={state}&code=one-time-code&iss={ISSUER}"
    for wrong in ("", f"{STATE_COOKIE}=wrong"):
        response = await request(client, "GET", callback, cookie=wrong)
        assert response.status == 400
    response = await request(
        client, "GET", callback.replace(ISSUER, "https://evil.test"), cookie=cookie
    )
    assert response.status == 400
    assert not respx_mock.calls
    response = await request(client, "GET", callback, cookie=cookie)
    assert response.status == 302
    assert response.headers["Location"] == "/dashboard"
    auth_cookie = response.cookies[SESSION_COOKIE]
    assert auth_cookie["secure"] and auth_cookie["httponly"]
    assert auth_cookie["samesite"] == "Lax" and auth_cookie["path"] == "/"
    row = app.db.execute("SELECT * FROM portal_sessions").fetchone()
    assert TOKENS["access_token"].encode() not in row["payload"]
    assert TOKENS["refresh_token"].encode() not in row["payload"]
    assert auth_cookie.value not in row["hash"]
    token_call = next(x for x in respx_mock.calls if x.request.url.path == "/oauth/token")
    assert b"code_verifier=" in token_call.request.content
    response = await request(client, "GET", callback, cookie=cookie)
    assert response.status == 400


async def test_unlisted_identity_is_denied_and_provider_token_revoked(portal, respx_mock):
    app, client = portal
    mock_auth(respx_mock)
    app.settings.taskly_allowed_user_ids = ""
    state, cookie = await begin(client)
    response = await request(
        client, "GET", f"/auth/callback?state={state}&code=code&iss={ISSUER}", cookie=cookie
    )
    assert response.status == 403
    assert "42" in await response.text()
    assert not app.db.execute("SELECT * FROM portal_sessions").fetchall()
    assert respx_mock.calls[-1].request.url.path == "/oauth/revoke"


async def test_csrf_and_foreign_origin_cannot_enqueue_a_meeting(portal, respx_mock):
    app, client = portal
    mock_auth(respx_mock)
    cookie = session(app)
    form = {
        "csrf": "valid-csrf",
        "title": "会議",
        "agenda": "議題",
        "mode": "audio",
        "starts_at": (utcnow() + timedelta(days=1)).isoformat(),
        "request_id": "a" * 32,
    }
    response = await request(
        client,
        "POST",
        "/meetings",
        cookie=cookie,
        data=form,
        headers={"Origin": "https://evil.test"},
    )
    assert response.status == 403
    response = await request(
        client,
        "POST",
        "/meetings",
        cookie=cookie,
        data={**form, "csrf": "誤り"},
        headers={"Origin": ORIGIN},
    )
    assert response.status == 403
    assert not app.store.active()
    for _ in range(2):
        response = await request(
            client, "POST", "/meetings", cookie=cookie, data=form, headers={"Origin": ORIGIN}
        )
        assert response.status == 303
    meetings = app.store.active()
    assert len(meetings) == 1
    assert meetings[0].created_via == "web" and meetings[0].created_by == 42


async def test_parallel_requests_refresh_rotating_token_once_and_escape_html(portal, respx_mock):
    app, client = portal
    mock_auth(respx_mock)
    cookie = session(app, expires_in=-1)
    app.store.add(
        request_id="m",
        title='<script>alert("x")</script>',
        agenda="議題",
        starts_at=utcnow(),
        source_mode="audio",
        channel_id=123,
        created_by=42,
    )
    responses = await asyncio.gather(
        *[request(client, "GET", "/dashboard", cookie=cookie) for _ in range(2)]
    )
    assert all(x.status == 200 for x in responses)
    body = await responses[0].text()
    assert '<script>alert("x")</script>' not in body and "&lt;script&gt;" in body
    assert len([x for x in respx_mock.calls if x.request.url.path == "/oauth/token"]) == 1


async def test_revoked_account_loses_local_session(portal, respx_mock):
    app, client = portal
    cookie = session(app)
    respx_mock.get(ISSUER + "/oauth/userinfo").mock(return_value=httpx.Response(401))
    response = await request(client, "GET", "/dashboard", cookie=cookie)
    assert response.status == 302 and response.headers["Location"] == "/auth/start"
    assert not app.db.execute("SELECT * FROM portal_sessions").fetchall()


async def test_source_cannot_overwrite_a_processing_job(portal, respx_mock):
    app, client = portal
    mock_auth(respx_mock)
    cookie = session(app)
    meeting = app.store.add(
        request_id="m",
        title="会議",
        agenda="議題",
        starts_at=utcnow(),
        source_mode="audio",
        channel_id=123,
        created_by=42,
    )
    meeting.folder_id, meeting.agenda_file_id = "folder-id", "agenda-id"
    meeting.status = "processing"
    app.store.save(meeting)
    response = await request(
        client,
        "POST",
        f"/meetings/{meeting.id}/source",
        cookie=cookie,
        headers={"Origin": ORIGIN},
        data={"csrf": "valid-csrf", "file_url": "abcdefghijklmnop"},
    )
    assert response.status == 400
    assert app.store.get(meeting.id).status == "processing"
    assert not app.store.get(meeting.id).source_file_id
