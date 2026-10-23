import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from zoneinfo import ZoneInfo

import httpx

from .config import Settings
from .google import Google, GoogleError, text_segments, transcript_json
from .llm import Summarizer
from .models import AwaitingSource, Fact, Meeting, QualityError, Segment, utcnow
from .render import render
from .store import Store
from .whisper import Transcriber

logger = logging.getLogger(__name__)


class Service:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        google: Google,
        llm: Summarizer,
        notify: Callable[[Meeting, str], Awaitable[None]],
        transcriber: Transcriber | None = None,
    ):
        self.settings, self.store, self.google, self.llm = settings, store, google, llm
        self.notify = notify
        self.transcriber = transcriber or Transcriber(settings)

    async def notice(self, meeting: Meeting, key: str, text: str):
        if not self.store.noticed(meeting.id, key):
            try:
                await self.notify(meeting, f"会議 `{meeting.id}`：{text}")
            except Exception as exc:
                logger.warning("Notification pending for %s: %s", meeting.id, type(exc).__name__)
                return
            self.store.mark_notice(meeting.id, key)

    async def prepare(self, meeting: Meeting):
        if meeting.agenda_source_id:
            snapshot = self.store.checkpoint(meeting.id, "agenda_source")
            if snapshot is None:
                snapshot = {"text": await self.google.text(meeting.agenda_source_id)}
                self.store.checkpoint(meeting.id, "agenda_source", snapshot)
            meeting.agenda = snapshot["text"]
        if not meeting.template:
            meeting.template = await self.google.text(self.settings.drive_template_id)
            self.store.save(meeting)
        if not meeting.folder_id:
            date = meeting.starts_at.astimezone(ZoneInfo(self.settings.timezone)).date()
            meeting.folder_id = await self.google.folder(
                f"meeting:{meeting.id}", f"{date}_{meeting.id}", self.settings.drive_folder_id
            )
            self.store.save(meeting)
        if meeting.source_mode == "meet" and not meeting.meet_name:
            meeting.meet_name, meeting.meet_url, meeting.warning = await self.google.prepare_space(
                meeting.meet_url, key=meeting.id
            )
            self.store.save(meeting)
        agenda = (
            f"# {meeting.title}\n\n日時：{meeting.starts_at.isoformat()}\n\n"
            f"{meeting.agenda}\n\nMeet：{meeting.meet_url or '利用なし'}\n\n"
            "※このファイルはアジェンダです。実際の決定事項ではありません。\n"
        )
        if not meeting.agenda_file_id:
            meeting.agenda_file_id = await self.google.upload(
                f"agenda:{meeting.id}", "agenda.md", meeting.folder_id, agenda.encode()
            )
        await self.google.upload(
            f"template:{meeting.id}",
            "template-snapshot.md",
            meeting.folder_id,
            meeting.template.encode(),
        )
        meeting.status = "scheduled"
        meeting.due_at = meeting.starts_at
        self.store.save(meeting)

    async def transcribe_files(self, meeting: Meeting, file_ids: list[str]) -> list[Segment]:
        result = []
        recording_folder = await self.google.folder(
            f"recordings:{meeting.id}", meeting.id, self.settings.drive_recordings_folder_id
        )
        for index, file_id in enumerate(file_ids):
            await self.google.copy(f"original:{meeting.id}:{file_id}", file_id, recording_folder)
            cached = self.store.checkpoint(meeting.id, f"asr:{file_id}")
            if cached is None:
                path = self.settings.data_dir / f"{meeting.id}-{index}.media"
                try:
                    await self.google.download(file_id, path)
                    segments = await asyncio.to_thread(self.transcriber.transcribe, path)
                    cached = [segment.model_dump() for segment in segments]
                    self.store.checkpoint(meeting.id, f"asr:{file_id}", cached)
                finally:
                    path.unlink(missing_ok=True)
            for item in cached:
                segment = Segment.model_validate(item)
                segment.id = f"r{index}-{segment.id}"
                # ASR times are offsets within this recording, not within the whole conference.
                segment.start = f"録音{index + 1}:{segment.start}"
                segment.end = f"録音{index + 1}:{segment.end}"
                result.append(segment)
        return result

    async def collect(self, meeting: Meeting) -> tuple[list[Segment], dict]:
        saved = self.store.checkpoint(meeting.id, "segments")
        if saved is not None:
            return [Segment.model_validate(item) for item in saved], self.store.checkpoint(
                meeting.id, "sources"
            ) or {}
        if meeting.source_file_id:
            metadata = await self.google.metadata(meeting.source_file_id)
            if metadata["mimeType"].startswith(("audio/", "video/")):
                segments = await self.transcribe_files(meeting, [meeting.source_file_id])
                sources = {"type": "whisper", "files": [meeting.source_file_id]}
            else:
                text = await self.google.text(meeting.source_file_id)
                segments = text_segments(text)
                sources = {"type": "manual_transcript", "files": [meeting.source_file_id]}
                # Archive the exact input in addition to the original reference.
                await self.google.upload(
                    f"raw:{meeting.id}",
                    "source-transcript.txt",
                    meeting.folder_id,
                    text.encode(),
                    "text/plain",
                )
        elif meeting.source_mode == "meet":
            segments, sources = await self.google.meet_segments(meeting)
            meeting.conference_name = sources["conference"]
            self.store.save(meeting)
            recordings = [
                record["driveDestination"]["file"]
                for record in sources.get("recordings", [])
                if record.get("state") == "FILE_GENERATED"
            ]
            if not segments:
                segments = await self.transcribe_files(meeting, recordings)
                sources["type"] = "meet_recording_whisper"
            elif recordings:
                folder = await self.google.folder(
                    f"recordings:{meeting.id}", meeting.id, self.settings.drive_recordings_folder_id
                )
                for file_id in recordings:
                    await self.google.copy(f"original:{meeting.id}:{file_id}", file_id, folder)
                sources["type"] = "meet_transcript"
            else:
                sources["type"] = "meet_transcript"
                sources["warning"] = "元音声・録画なし。Meet文字起こしのみ保存"
        else:
            raise AwaitingSource("sourceコマンドでDriveの音声または文字起こしを指定してください")
        if not segments:
            raise QualityError("入力に発言がありません")
        # Persist source metadata first; the checkpoint must never point to incomplete sources.
        self.store.checkpoint(meeting.id, "sources", sources)
        self.store.checkpoint(meeting.id, "segments", [s.model_dump() for s in segments])
        return segments, sources

    async def process(self, meeting: Meeting):
        segments, sources = await self.collect(meeting)
        await self.google.upload(
            f"transcript:{meeting.id}",
            "transcript.json",
            meeting.folder_id,
            transcript_json(segments),
            "application/json",
        )
        await self.google.upload(
            f"sources:{meeting.id}",
            "sources.json",
            meeting.folder_id,
            json.dumps(sources, ensure_ascii=False, indent=2).encode(),
            "application/json",
        )
        saved = self.store.checkpoint(meeting.id, "facts")
        if saved is None:
            facts = await self.llm.summarize(meeting.id, segments, meeting.agenda)
            saved = [f.model_dump() for f in facts]
            self.store.checkpoint(meeting.id, "facts", saved)
        facts = [Fact.model_validate(item) for item in saved]
        markdown = render(meeting, facts, segments, self.settings.timezone)
        await self.google.upload(
            f"facts:{meeting.id}",
            "facts.json",
            meeting.folder_id,
            json.dumps(saved, ensure_ascii=False, indent=2).encode(),
            "application/json",
        )
        meeting.result_file_id = await self.google.upload(
            f"minutes:{meeting.id}", "議事録.md", meeting.folder_id, markdown.encode()
        )
        meeting.status = "draft"
        meeting.error = ""
        self.store.save(meeting)

    async def reminders(self, meeting: Meeting):
        now = utcnow()
        if meeting.status not in {"scheduled", "waiting", "queued"}:
            return
        if meeting.starts_at - timedelta(minutes=5) <= now < meeting.starts_at:
            await self.notice(
                meeting,
                "remind",
                f"開始5分前です。マイク・録音・Meet主催者の参加を確認。 {meeting.meet_url}",
            )
        if not meeting.capture_ack and now >= meeting.starts_at + timedelta(minutes=2):
            if meeting.source_mode == "meet":
                try:
                    if await self.google.capture_started(meeting):
                        meeting.capture_ack = True
                        self.store.save(meeting)
                        return
                except (GoogleError, httpx.TransportError):
                    pass
            if not meeting.source_file_id:
                await self.notice(
                    meeting,
                    "missing_capture",
                    "録音・文字起こし開始を確認できません。"
                    "主催者が録音を開始し、/minutes readyで確認を報告してください。",
                )

    async def tick(self):
        for meeting in self.store.active():
            try:
                if meeting.status == "approved":
                    await self.notice(
                        meeting,
                        "approved",
                        "議事録が人による確認済みになりました。"
                        f" https://drive.google.com/file/d/{meeting.result_file_id}/view",
                    )
                    continue
                if meeting.status == "draft":
                    await self.notice(
                        meeting,
                        "draft",
                        "議事録の下書きを保存しました。"
                        f" https://drive.google.com/file/d/{meeting.result_file_id}/view"
                        " 内容確認後 /minutes approve を実行してください。",
                    )
                    continue
                if meeting.status == "failed":
                    try:
                        await self.notice(meeting, f"failed:{meeting.attempts}", meeting.error)
                    except Exception:
                        logger.warning("Failure notification pending for %s", meeting.id)
                    continue
                await self.reminders(meeting)
                if meeting.status == "preparing":
                    await self.prepare(meeting)
                if meeting.status == "scheduled":
                    await self.notice(
                        meeting,
                        "prepared",
                        "次回会議を登録しました。"
                        f" https://drive.google.com/drive/folders/{meeting.folder_id}"
                        f" {meeting.meet_url} {meeting.warning}",
                    )
                if meeting.due_at > utcnow():
                    continue
                claimed = self.store.claim(meeting.id)
                if not claimed:
                    continue
                try:
                    await self.process(claimed)
                except AwaitingSource as exc:
                    claimed.status = "waiting"
                    claimed.error = str(exc)
                    claimed.due_at = utcnow() + timedelta(seconds=self.settings.poll_seconds)
                    if utcnow() > claimed.starts_at + timedelta(hours=24):
                        claimed.status = "failed"
                        claimed.error = (
                            "24時間以内に元資料を取得できませんでした。sourceまたはretryを使用"
                        )
                    self.store.save(claimed)
            except Exception as exc:
                # No provider exception text or traceback in operational logs (may include secrets).
                current = self.store.get(meeting.id)
                if current.status == "draft":
                    logger.warning("Notification pending: %s", type(exc).__name__)
                    continue
                current.attempts += 1
                transient = isinstance(exc, (httpx.TransportError, GoogleError)) and (
                    not isinstance(exc, GoogleError) or exc.status in {429, 500, 502, 503, 504}
                )
                current.status = "queued" if transient and current.attempts < 4 else "failed"
                # Preparation retries must finish provisioning before touching source collection.
                if current.status == "queued" and not current.agenda_file_id:
                    current.status = "preparing"
                current.due_at = utcnow() + timedelta(seconds=min(60 * 2**current.attempts, 600))
                if isinstance(exc, (QualityError, ValueError, GoogleError)):
                    current.error = str(exc)[:300]
                else:
                    current.error = (
                        f"処理失敗（{type(exc).__name__}）。認証・設定を確認してretryしてください"
                    )
                self.store.save(current)
                logger.warning("Meeting %s: %s", current.id, type(exc).__name__)
