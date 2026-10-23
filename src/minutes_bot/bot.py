import asyncio
import contextlib
import fcntl
import logging
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

import discord
from discord import app_commands

from .config import Settings
from .google import Google, drive_id, meet_code
from .llm import Summarizer
from .models import utcnow
from .service import Service
from .store import Store

logger = logging.getLogger(__name__)


def parse_start(value: str, timezone: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("日時は 2026-10-28 18:00 の形式で指定してください") from None
    if result.tzinfo is None:
        result = result.replace(tzinfo=ZoneInfo(timezone))
    return result.astimezone(UTC)


def authorized(
    settings: Settings,
    guild_id: int | None,
    channel_id: int | None,
    roles: set[int],
    administrator: bool,
) -> bool:
    return (
        guild_id == settings.discord_guild_id
        and channel_id == settings.discord_channel_id
        and bool(settings.role_ids)
        and (administrator or bool(roles & settings.role_ids))
    )


class MinutesClient(discord.Client):
    def __init__(self, settings: Settings):
        intents = discord.Intents.none()
        # Member.roles resolves IDs through the guild role cache, including @everyone.
        intents.guilds = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.settings = settings
        self.store = Store(settings.data_dir)
        self.google = Google(settings, self.store)
        self.llm = Summarizer(settings, self.store)
        self.service = Service(settings, self.store, self.google, self.llm, self.notify)
        self.tree = app_commands.CommandTree(self)
        self.workers: list[asyncio.Task] = []
        self.tree.add_command(MinutesCommands(self))
        self.tree.on_error = self.command_error

    async def setup_hook(self):
        self.store.recover()
        guild = discord.Object(id=self.settings.discord_guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        self.workers = [asyncio.create_task(self.worker()), asyncio.create_task(self.heartbeat())]

    async def command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        original = getattr(error, "original", error)
        if isinstance(original, ValueError):
            message = str(original)[:300]
        elif isinstance(error, app_commands.CheckFailure):
            message = "このサーバー・チャンネル・ロールでは実行できません"
        else:
            message = f"コマンド処理に失敗しました（{type(original).__name__}）"
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
        logger.warning("Command failed: %s", type(original).__name__)

    async def notify(self, meeting, text: str):
        channel = self.get_channel(meeting.channel_id) or await self.fetch_channel(
            meeting.channel_id
        )
        await channel.send(text[:1950], allowed_mentions=discord.AllowedMentions.none())

    async def worker(self):
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await self.service.tick()
            except Exception as exc:
                logger.error("Worker tick failed: %s", type(exc).__name__)
            await asyncio.sleep(self.settings.poll_seconds)

    async def heartbeat(self):
        await self.wait_until_ready()
        path = self.settings.data_dir / "heartbeat"
        while not self.is_closed():
            if self.is_ready() and self.workers and not self.workers[0].done():
                path.touch()
            await asyncio.sleep(30)

    async def close(self):
        for task in self.workers:
            task.cancel()
        for task in self.workers:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.google.close()
        await self.llm.close()
        self.store.close()
        await super().close()


class MinutesCommands(app_commands.Group):
    def __init__(self, client: MinutesClient):
        super().__init__(
            name="minutes", description="DCON2027 会議・議事録の自動化", guild_only=True
        )
        self.client = client

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        member = interaction.user
        if not isinstance(member, discord.Member):
            raise app_commands.CheckFailure()
        if not authorized(
            self.client.settings,
            interaction.guild_id,
            interaction.channel_id,
            {role.id for role in member.roles},
            member.guild_permissions.administrator,
        ):
            raise app_commands.CheckFailure()
        return True

    def editable(self, meeting_id: str):
        meeting = self.client.store.get(meeting_id)
        if meeting.status in {"preparing", "processing", "draft", "approved", "cancelled"}:
            raise ValueError(f"現在の状態では変更できません：{meeting.status}")
        return meeting

    @app_commands.command(
        name="next", description="次回会議とアジェンダを登録し、議事録自動作成を予約"
    )
    @app_commands.describe(
        title="会議名",
        starts_at="例: 2026-10-28 18:00（日本時間）",
        agenda="議題（決定事項としては扱いません）",
        mode="Meet自動取得／音声／文字起こし",
        meet_url="既存のMeet URL。空欄なら新規作成",
        agenda_url="既存アジェンダのDrive URL",
    )
    async def next_meeting(
        self,
        interaction: discord.Interaction,
        title: str,
        starts_at: str,
        agenda: str,
        mode: Literal["meet", "audio", "text"] = "audio",
        meet_url: str = "",
        agenda_url: str = "",
    ):
        if not 1 <= len(title) <= 150 or not 1 <= len(agenda) <= 6000:
            raise ValueError("会議名は150文字以内、議題は6000文字以内にしてください")
        start = parse_start(starts_at, self.client.settings.timezone)
        if not utcnow() - timedelta(minutes=5) <= start <= utcnow() + timedelta(days=90):
            raise ValueError("開始日時は現在から90日以内で指定してください")
        if meet_url:
            meet_code(meet_url)
        agenda_id = drive_id(agenda_url) if agenda_url else ""
        meeting = self.client.store.add(
            request_id=str(interaction.id),
            title=title,
            starts_at=start,
            agenda=agenda,
            agenda_source_id=agenda_id,
            source_mode=mode,
            meet_url=meet_url,
            channel_id=interaction.channel_id,
            created_by=interaction.user.id,
        )
        await interaction.response.send_message(
            f"会議 `{meeting.id}` を受け付けました。準備が完了したらこのチャンネルへ通知します。",
            ephemeral=True,
        )

    @app_commands.command(name="status", description="会議の処理状態と保存先を確認")
    async def status(self, interaction: discord.Interaction, meeting_id: str):
        meeting = self.client.store.get(meeting_id)
        text = (
            f"`{meeting.id}`：**{meeting.status}**\n"
            f"開始：{meeting.starts_at.astimezone(ZoneInfo(self.client.settings.timezone))}\n"
            f"{meeting.warning}\n{meeting.error}\n"
        )
        if meeting.folder_id:
            text += f"https://drive.google.com/drive/folders/{meeting.folder_id}"
        await interaction.response.send_message(text[:1900], ephemeral=True)

    @app_commands.command(name="list", description="予約・処理中・確認待ちの会議IDを表示")
    async def list_meetings(self, interaction: discord.Interaction):
        meetings = self.client.store.active()
        text = "\n".join(
            f"`{m.id}` {m.starts_at:%m/%d %H:%M} UTC {m.status}" for m in meetings[:25]
        )
        await interaction.response.send_message(
            text or "登録されている会議はありません", ephemeral=True
        )

    @app_commands.command(
        name="source", description="Drive上の音声・動画・文字起こしを指定して処理"
    )
    async def source(self, interaction: discord.Interaction, meeting_id: str, file_url: str):
        file_id = drive_id(file_url)
        meeting = self.editable(meeting_id)
        if not meeting.folder_id or not meeting.agenda_file_id:
            raise ValueError("会議の準備完了後にsourceを実行してください")
        meeting.source_file_id = file_id
        meeting.status, meeting.error, meeting.attempts = "queued", "", 0
        meeting.due_at = utcnow()
        self.client.store.clear_source(meeting.id)
        self.client.store.save(meeting)
        await interaction.response.send_message(
            "元資料を受け付けました。処理完了時に通知します。", ephemeral=True
        )

    @app_commands.command(
        name="ready", description="主催者が録音・文字起こし開始を確認したことを記録"
    )
    async def ready(self, interaction: discord.Interaction, meeting_id: str):
        meeting = self.editable(meeting_id)
        meeting.capture_ack = True
        self.client.store.save(meeting)
        await interaction.response.send_message(
            "開始確認を記録しました。録音ファイルも確認してください。", ephemeral=True
        )

    @app_commands.command(
        name="run", description="元資料の到着を今すぐ再確認（会議自体は終了しません）"
    )
    async def run_now(self, interaction: discord.Interaction, meeting_id: str):
        meeting = self.editable(meeting_id)
        if not meeting.agenda_file_id:
            raise ValueError("会議の準備完了を待ってください")
        meeting.status, meeting.due_at = "queued", utcnow()
        self.client.store.save(meeting)
        await interaction.response.send_message("再確認を予約しました。", ephemeral=True)

    @app_commands.command(name="retry", description="失敗した処理を保存済みの段階から再開")
    async def retry(self, interaction: discord.Interaction, meeting_id: str):
        meeting = self.editable(meeting_id)
        if meeting.status != "failed":
            raise ValueError("retryはfailed状態の会議にだけ使えます")
        meeting.status = "queued" if meeting.agenda_file_id else "preparing"
        meeting.attempts, meeting.error, meeting.due_at = 0, "", utcnow()
        self.client.store.save(meeting)
        await interaction.response.send_message("保存済みの段階から再開します。", ephemeral=True)

    @app_commands.command(name="approve", description="下書きの内容を人が確認したことを記録")
    async def approve(self, interaction: discord.Interaction, meeting_id: str):
        meeting = self.client.store.get(meeting_id)
        if meeting.status != "draft":
            raise ValueError("確認待ち（draft）の議事録だけ承認できます")
        # A separate approval receipt preserves human edits and original AI provenance.
        await interaction.response.defer(ephemeral=True)
        await self.client.google.upload(
            f"approval:{meeting.id}",
            "approval.txt",
            meeting.folder_id,
            f"会議ID: {meeting.id}\n確認者Discord ID: {interaction.user.id}\n"
            f"確認日時: {utcnow().isoformat()}\n"
            "人による確認済み。本文の正確性は確認者が判断。\n".encode(),
            "text/plain",
        )
        meeting.status = "approved"
        self.client.store.save(meeting)
        await interaction.followup.send("確認済みとして記録しました。", ephemeral=True)

    @app_commands.command(
        name="cancel", description="未処理の会議予約を停止（Driveファイルは保持）"
    )
    async def cancel(self, interaction: discord.Interaction, meeting_id: str):
        meeting = self.editable(meeting_id)
        meeting.status = "cancelled"
        self.client.store.save(meeting)
        await interaction.response.send_message("会議予約を停止しました。", ephemeral=True)


def main():
    settings = Settings()
    settings.validate_runtime()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Discord request routes can contain bot or interaction tokens at verbose levels.
    logging.getLogger("discord.http").setLevel(logging.WARNING)
    with (settings.data_dir / "worker.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("別のBotプロセスが同じデータ領域を使用しています") from None
        client = MinutesClient(settings)
        client.run(settings.discord_token.get_secret_value(), log_handler=None)


if __name__ == "__main__":
    main()
