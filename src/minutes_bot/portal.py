"""Small server-rendered portal. Taskly tokens stay encrypted on the server."""

import argparse
import asyncio
import base64
import contextlib
import fcntl
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import httpx
from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .bot import parse_start
from .google import drive_id, meet_code
from .models import Meeting, utcnow
from .store import Store

log = logging.getLogger(__name__)
SESSION_COOKIE = "__Host-minutes-session"
STATE_COOKIE = "__Host-minutes-state"
PUBLIC_FILES = {
    "/": "index.html",
    "/privacy.html": "privacy.html",
    "/terms.html": "terms.html",
    "/style.css": "style.css",
}


class PortalSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    portal_origin: str = "https://dcon-manage.iy0306.com"
    portal_session_key: SecretStr = SecretStr("")
    portal_public_dir: Path = Path("/app/public")
    taskly_issuer: str = "https://taskly-auth-api.iy0306.com"
    taskly_client_id: str = "dcon2027-minutes"
    taskly_allowed_user_ids: str = ""
    taskly_allowed_emails: str = ""
    data_dir: Path = Path("data")
    discord_channel_id: int = 1420574086966546486
    timezone: str = "Asia/Tokyo"

    def validate_runtime(self):
        origin = urlparse(self.portal_origin)
        issuer = urlparse(self.taskly_issuer)
        for value in (origin, issuer):
            if (
                value.scheme != "https"
                or not value.hostname
                or value.username
                or value.password
                or value.path
                or value.query
                or value.fragment
            ):
                raise ValueError("Portal origin and Taskly issuer must be HTTPS origins")
        Fernet(self.portal_session_key.get_secret_value().encode())
        ZoneInfo(self.timezone)

    def allowed(self, user: dict) -> bool:
        ids = {x.strip() for x in self.taskly_allowed_user_ids.split(",") if x.strip()}
        emails = {x.strip().casefold() for x in self.taskly_allowed_emails.split(",") if x.strip()}
        return user["sub"] in ids or user["email"].casefold() in emails


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def page(message: str, status=200) -> web.Response:
    from html import escape

    return web.Response(
        text=f'<!doctype html><html lang="ja"><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Yukidaruma Minutes</title><link rel="stylesheet" href="/style.css">'
        f"<main><h1>Yukidaruma Minutes</h1><p>{escape(message)}</p>"
        f'<a href="/">トップへ</a></main></html>',
        content_type="text/html",
        status=status,
    )


class Portal:
    def __init__(self, settings: PortalSettings, client: httpx.AsyncClient | None = None):
        settings.validate_runtime()
        self.settings = settings
        self.store = Store(settings.data_dir)
        self.db = self.store.db
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS portal_states (
                hash TEXT PRIMARY KEY, verifier TEXT NOT NULL, expires REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS portal_sessions (
                hash TEXT PRIMARY KEY, payload BLOB NOT NULL, expires REAL NOT NULL
            );
        """)
        self.cipher = Fernet(settings.portal_session_key.get_secret_value().encode())
        self.client = client or httpx.AsyncClient(timeout=15, follow_redirects=False)
        self.auth_lock = asyncio.Lock()
        self.templates = Environment(
            loader=FileSystemLoader(Path(__file__).parent / "web"),
            autoescape=select_autoescape(["html"]),
        )
        self.app = web.Application(middlewares=[self.guard], client_max_size=32 * 1024)
        self.app.add_routes(
            [web.get(path, self.public) for path in PUBLIC_FILES]
            + [
                web.get("/healthz", self.health),
                web.get("/auth/start", self.start),
                web.get("/auth/callback", self.callback),
                web.post("/auth/logout", self.logout),
                web.get("/dashboard", self.dashboard),
                web.post("/meetings", self.create),
                web.post("/meetings/{meeting_id}/source", self.source),
            ]
        )
        self.app.on_cleanup.append(self.close)

    @web.middleware
    async def guard(self, request, handler):
        if (
            request.path != "/healthz"
            and request.host.casefold() != urlparse(self.settings.portal_origin).netloc.casefold()
        ):
            response = page("無効なホスト名です。", 400)
        else:
            try:
                response = await handler(request)
            except web.HTTPException as exc:
                response = exc
            except (
                httpx.HTTPError,
                InvalidToken,
                KeyError,
                TypeError,
                json.JSONDecodeError,
            ) as exc:
                log.warning("Portal dependency failed: %s", type(exc).__name__)
                response = page(
                    "認証サービスとの接続に失敗しました。再度ログインしてください。", 503
                )
            except ValueError as exc:
                response = page(str(exc), 400)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'none'; style-src 'self'; "
                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        if isinstance(response, web.HTTPException):
            raise response
        return response

    async def public(self, request):
        path = self.settings.portal_public_dir / PUBLIC_FILES[request.path]
        return web.Response(
            body=path.read_bytes(),
            content_type="text/css" if path.suffix == ".css" else "text/html",
        )

    async def health(self, request):
        return web.json_response({"status": "ok"})

    def cookie(self, response, name, value, age):
        response.set_cookie(
            name, value, max_age=age, path="/", secure=True, httponly=True, samesite="Lax"
        )

    async def start(self, request):
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        now = time.time()
        with self.db:
            self.db.execute("DELETE FROM portal_states WHERE expires<?", (now,))
            self.db.execute("DELETE FROM portal_sessions WHERE expires<?", (now,))
            if self.db.execute("SELECT COUNT(*) FROM portal_states").fetchone()[0] >= 1000:
                raise web.HTTPTooManyRequests(text="しばらく待ってから再度ログインしてください。")
            self.db.execute(
                "INSERT INTO portal_states VALUES (?,?,?)", (digest(state), verifier, now + 600)
            )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.settings.taskly_client_id,
                "redirect_uri": self.settings.portal_origin + "/auth/callback",
                "scope": "taskly:login",
                "state": state,
                "code_challenge": base64.urlsafe_b64encode(
                    hashlib.sha256(verifier.encode()).digest()
                )
                .decode()
                .rstrip("="),
                "code_challenge_method": "S256",
            }
        )
        response = web.HTTPFound(self.settings.taskly_issuer + "/oauth/authorize?" + query)
        self.cookie(response, STATE_COOKIE, state, 600)
        return response

    async def token(self, **data) -> dict:
        response = await self.client.post(
            self.settings.taskly_issuer + "/oauth/token",
            data={"client_id": self.settings.taskly_client_id, **data},
        )
        response.raise_for_status()
        value = response.json()
        if (
            value.get("token_type", "").casefold() != "bearer"
            or value.get("scope") != "taskly:login"
            or not isinstance(value.get("access_token"), str)
            or not isinstance(value.get("refresh_token"), str)
            or not 0 < int(value.get("expires_in", 0)) <= 3600
        ):
            raise ValueError("認証サービスからの応答を確認できません。")
        return value

    async def userinfo(self, access_token: str) -> dict:
        response = await self.client.get(
            self.settings.taskly_issuer + "/oauth/userinfo",
            headers={"Authorization": "Bearer " + access_token},
        )
        response.raise_for_status()
        user = response.json()
        if (
            not isinstance(user.get("sub"), str)
            or not re.fullmatch(r"[0-9]{1,20}", user["sub"])
            or not isinstance(user.get("email"), str)
            or not 0 < len(user["email"]) <= 254
        ):
            raise ValueError("Tasklyアカウントを確認できません。")
        return {"sub": user["sub"], "email": user["email"], "name": str(user.get("name", ""))[:200]}

    async def revoke(self, refresh_token):
        try:
            response = await self.client.post(
                self.settings.taskly_issuer + "/oauth/revoke",
                data={"client_id": self.settings.taskly_client_id, "token": refresh_token},
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            log.warning("Taskly token revocation failed: %s", type(exc).__name__)

    def save_session(self, key: str, payload: dict, expires: float):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO portal_sessions VALUES (?,?,?)",
                (key, self.cipher.encrypt(json.dumps(payload).encode()), expires),
            )

    async def callback(self, request):
        state = request.query.get("state", "")
        cookie = request.cookies.get(STATE_COOKIE, "")
        if (
            not state
            or not cookie
            or not hmac.compare_digest(state, cookie)
            or request.query.get("iss") != self.settings.taskly_issuer
        ):
            raise web.HTTPBadRequest(text="認証の照合に失敗しました。ログインし直してください。")
        with self.db:
            row = self.db.execute(
                "DELETE FROM portal_states WHERE hash=? AND expires>? RETURNING verifier",
                (digest(state), time.time()),
            ).fetchone()
        code = request.query.get("code", "")
        if not row or not code or len(code) > 2048 or "error" in request.query:
            raise web.HTTPBadRequest(text="認証が中断されたか期限が切れました。")
        tokens = await self.token(
            grant_type="authorization_code",
            code=code,
            code_verifier=row["verifier"],
            redirect_uri=self.settings.portal_origin + "/auth/callback",
        )
        user = await self.userinfo(tokens["access_token"])
        if not self.settings.allowed(user):
            await self.revoke(tokens["refresh_token"])
            response = page(
                f"Tasklyの認証に成功しましたが、管理画面の利用許可がありません。"
                f"運用担当者へTasklyユーザーID {user['sub']} を伝えてください。",
                403,
            )
        else:
            session = secrets.token_urlsafe(32)
            payload = {
                "tokens": tokens,
                "token_expires": time.time() + int(tokens["expires_in"]),
                "user": user,
                "csrf": secrets.token_urlsafe(32),
            }
            self.save_session(digest(session), payload, time.time() + 8 * 3600)
            response = web.HTTPFound("/dashboard")
            self.cookie(response, SESSION_COOKIE, session, 8 * 3600)
        self.cookie(response, STATE_COOKIE, "", 0)
        return response

    async def authenticated(self, request) -> tuple[str, dict]:
        key = digest(request.cookies.get(SESSION_COOKIE, ""))
        async with self.auth_lock:
            row = self.db.execute(
                "SELECT payload,expires FROM portal_sessions WHERE hash=? AND expires>?",
                (key, time.time()),
            ).fetchone()
            if not row:
                raise web.HTTPFound("/auth/start")
            try:
                payload = json.loads(self.cipher.decrypt(row["payload"]))
                if payload["token_expires"] < time.time() + 30:
                    tokens = await self.token(
                        grant_type="refresh_token", refresh_token=payload["tokens"]["refresh_token"]
                    )
                    payload.update(
                        tokens=tokens, token_expires=time.time() + int(tokens["expires_in"])
                    )
                    self.save_session(key, payload, row["expires"])
                user = await self.userinfo(payload["tokens"]["access_token"])
            except (InvalidToken, httpx.HTTPStatusError) as exc:
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in {
                    400,
                    401,
                }:
                    raise
                with self.db:
                    self.db.execute("DELETE FROM portal_sessions WHERE hash=?", (key,))
                response = web.HTTPFound("/auth/start")
                self.cookie(response, SESSION_COOKIE, "", 0)
                raise response from None
            if user["sub"] != payload["user"]["sub"] or not self.settings.allowed(user):
                with self.db:
                    self.db.execute("DELETE FROM portal_sessions WHERE hash=?", (key,))
                await self.revoke(payload["tokens"]["refresh_token"])
                raise web.HTTPForbidden(text="管理画面の利用許可がありません。")
            payload["user"] = user
            return key, payload

    async def submitted(self, request):
        if request.headers.get("Origin") != self.settings.portal_origin:
            raise web.HTTPForbidden(text="送信元を確認できません。")
        key, session = await self.authenticated(request)
        form = await request.post()
        if not hmac.compare_digest(str(form.get("csrf", "")).encode(), session["csrf"].encode()):
            raise web.HTTPForbidden(text="画面を再読み込みして送信してください。")
        return key, session, form

    async def dashboard(self, request):
        _, session = await self.authenticated(request)
        rows = self.db.execute(
            "SELECT body FROM meetings ORDER BY due_at DESC LIMIT 100"
        ).fetchall()
        meetings = [Meeting.model_validate_json(row["body"]) for row in rows]
        text = self.templates.get_template("dashboard.html").render(
            meetings=meetings,
            user=session["user"],
            csrf=session["csrf"],
            request_id=secrets.token_hex(16),
            timezone=ZoneInfo(self.settings.timezone),
        )
        return web.Response(text=text, content_type="text/html")

    async def create(self, request):
        _, session, form = await self.submitted(request)
        title, agenda = str(form.get("title", "")).strip(), str(form.get("agenda", "")).strip()
        if not 1 <= len(title) <= 150 or not 1 <= len(agenda) <= 6000:
            raise ValueError("会議名は150文字以内、議題は6000文字以内で入力してください。")
        start = parse_start(str(form.get("starts_at", "")), self.settings.timezone)
        if not utcnow() - timedelta(minutes=5) <= start <= utcnow() + timedelta(days=90):
            raise ValueError("開始日時は現在から90日以内で指定してください。")
        mode, meet_url = str(form.get("mode", "audio")), str(form.get("meet_url", "")).strip()
        request_id = str(form.get("request_id", ""))
        if mode not in {"audio", "text", "meet"} or not re.fullmatch(r"[0-9a-f]{32}", request_id):
            raise ValueError("フォームの入力内容を確認してください。")
        if meet_url:
            meet_code(meet_url)
        self.store.add(
            request_id="web:" + session["user"]["sub"] + ":" + request_id,
            title=title,
            starts_at=start,
            agenda=agenda,
            source_mode=mode,
            meet_url=meet_url,
            channel_id=self.settings.discord_channel_id,
            created_by=int(session["user"]["sub"]),
            created_via="web",
        )
        return web.HTTPSeeOther("/dashboard")

    async def source(self, request):
        _, _, form = await self.submitted(request)
        file_id = drive_id(str(form.get("file_url", "")))
        row = self.db.execute(
            "SELECT body FROM meetings WHERE id=?", (request.match_info["meeting_id"],)
        ).fetchone()
        if not row:
            raise web.HTTPNotFound(text="会議が見つかりません。")
        meeting = Meeting.model_validate_json(row["body"])
        if meeting.status not in {"scheduled", "waiting", "failed", "queued"} or not (
            meeting.folder_id and meeting.agenda_file_id
        ):
            raise ValueError("準備完了後、処理中でない会議に元資料を指定してください。")
        meeting.source_file_id = file_id
        meeting.status, meeting.error, meeting.attempts = "queued", "", 0
        meeting.due_at = utcnow()
        with self.db:
            changed = self.db.execute(
                "UPDATE meetings SET status=?,due_at=?,body=? WHERE id=? AND body=?",
                (
                    meeting.status,
                    meeting.due_at.isoformat(),
                    meeting.model_dump_json(),
                    meeting.id,
                    row["body"],
                ),
            ).rowcount
            if not changed:
                raise web.HTTPConflict(text="会議の状態が変わりました。再読み込みしてください。")
            # Keep source checkpoints and the queue update in the same transaction.
            self.db.execute(
                "DELETE FROM checkpoints WHERE meeting_id=? AND step IN "
                "('segments','sources','facts','minutes')",
                (meeting.id,),
            )
        return web.HTTPSeeOther("/dashboard")

    async def logout(self, request):
        key, session, _ = await self.submitted(request)
        with self.db:
            self.db.execute("DELETE FROM portal_sessions WHERE hash=?", (key,))
        await self.revoke(session["tokens"]["refresh_token"])
        response = web.HTTPSeeOther("/")
        self.cookie(response, SESSION_COOKIE, "", 0)
        return response

    async def close(self, app):
        await self.client.aclose()
        self.store.close()


def main():
    parser = argparse.ArgumentParser(description="Taskly認証付き議事録管理画面")
    parser.add_argument("--health", action="store_true")
    args = parser.parse_args()
    if args.health:
        try:
            with urlopen("http://127.0.0.1:8080/healthz", timeout=4) as response:
                raise SystemExit(0 if response.status == 200 else 1)
        except OSError:
            raise SystemExit(1) from None
    settings = PortalSettings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO)
    with (settings.data_dir / "portal.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Never log callback URLs, codes, request headers, or identity data.
        with contextlib.suppress(KeyboardInterrupt):
            web.run_app(Portal(settings).app, host="0.0.0.0", port=8080, access_log=None)


if __name__ == "__main__":
    main()
