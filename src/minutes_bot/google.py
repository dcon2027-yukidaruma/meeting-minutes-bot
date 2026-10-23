import asyncio
import json
import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from .config import Settings
from .models import AwaitingSource, Meeting, Segment
from .store import Store

DRIVE = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
MEET = "https://meet.googleapis.com/v2"
SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/meetings.space.created",
    "https://www.googleapis.com/auth/meetings.space.readonly",
    "https://www.googleapis.com/auth/meetings.space.settings",
]


class GoogleError(Exception):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Google API HTTP {status}（権限・契約・API設定を確認）")


def drive_id(value: str) -> str:
    if re.fullmatch(r"[\w-]{10,}", value):
        return value
    url = urlparse(value)
    if url.scheme != "https" or url.hostname not in {"drive.google.com", "docs.google.com"}:
        raise ValueError("Google DriveのファイルURLまたはIDを指定してください")
    match = re.search(r"/(?:d|folders)/([\w-]+)", url.path)
    if not match:
        from urllib.parse import parse_qs

        found = parse_qs(url.query).get("id", [""])[0]
        return drive_id(found)
    return match[1]


def meet_code(value: str) -> str:
    if re.fullmatch(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", value):
        return value
    url = urlparse(value)
    if url.scheme != "https" or url.hostname != "meet.google.com":
        raise ValueError("正しいGoogle Meet URLを指定してください")
    return meet_code(url.path.strip("/"))


class Google:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        client: httpx.AsyncClient | None = None,
        credentials=None,
    ):
        self.settings = settings
        self.store = store
        self.client = client or httpx.AsyncClient(timeout=90, follow_redirects=False)
        self.credentials = credentials or Credentials.from_authorized_user_file(
            str(settings.google_token_file)
        )
        self.lock = asyncio.Lock()

    async def close(self):
        await self.client.aclose()

    async def headers(self) -> dict[str, str]:
        async with self.lock:
            if not self.credentials.valid:
                await asyncio.to_thread(self.credentials.refresh, Request())
            return {"Authorization": f"Bearer {self.credentials.token}"}

    async def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        for attempt in range(4):
            headers = {**await self.headers(), **kwargs.pop("headers", {})}
            response = await self.client.request(method, url, headers=headers, **kwargs)
            if response.is_success:
                return response
            if (
                method == "GET"
                and response.status_code in {429, 500, 502, 503, 504}
                and attempt < 3
            ):
                await asyncio.sleep(2**attempt)
                continue
            # Don't expose provider response bodies: these can contain user data.
            raise GoogleError(response.status_code)
        raise GoogleError(503)

    async def pages(self, url: str, key: str, **params) -> list[dict]:
        items = []
        while True:
            data = (await self.request("GET", url, params=params)).json()
            items.extend(data.get(key, []))
            token = data.get("nextPageToken")
            if not token:
                return items
            params["pageToken"] = token

    async def metadata(self, file_id: str) -> dict:
        return (
            await self.request(
                "GET",
                f"{DRIVE}/files/{file_id}",
                params={
                    "fields": "id,name,mimeType,size,webViewLink,parents",
                    "supportsAllDrives": "true",
                },
            )
        ).json()

    async def text(self, file_id: str) -> str:
        metadata = await self.metadata(file_id)
        if metadata["mimeType"] == "application/vnd.google-apps.document":
            return (
                await self.request(
                    "GET", f"{DRIVE}/files/{file_id}/export", params={"mimeType": "text/plain"}
                )
            ).text
        if metadata["mimeType"] not in {
            "text/plain",
            "text/markdown",
            "application/json",
            "application/octet-stream",
        }:
            raise ValueError("テキストまたはGoogleドキュメントを指定してください")
        if int(metadata.get("size", 0)) > 8 * 1024 * 1024:
            raise ValueError("文字起こしが8MBを超えています")
        return (
            await self.request(
                "GET",
                f"{DRIVE}/files/{file_id}",
                params={"alt": "media", "supportsAllDrives": "true"},
            )
        ).text

    async def _find(self, key: str) -> dict | None:
        # Keys are generated by this app, never interpolated from user input.
        if not re.fullmatch(r"[a-zA-Z0-9:_-]+", key):
            raise ValueError("Invalid artifact key")
        items = await self.pages(
            f"{DRIVE}/files",
            "files",
            q=(f"trashed=false and appProperties has {{ key='minutes_key' and value='{key}' }}"),
            fields="files(id,webViewLink),nextPageToken",
            supportsAllDrives="true",
            includeItemsFromAllDrives="true",
            pageSize=100,
        )
        return items[0] if items else None

    async def _reserved_id(self, key: str) -> str:
        reserved = self.store.checkpoint("drive_ids", key)
        if not reserved:
            data = (
                await self.request(
                    "GET", f"{DRIVE}/files/generateIds", params={"count": 1, "space": "drive"}
                )
            ).json()
            reserved = self.store.checkpoint("drive_ids", key, {"id": data["ids"][0]})
        return reserved["id"]

    async def folder(self, key: str, name: str, parent: str) -> str:
        found = await self._find(key)
        if found:
            return found["id"]
        file_id = await self._reserved_id(key)
        try:
            await self.request(
                "POST",
                f"{DRIVE}/files",
                params={"supportsAllDrives": "true"},
                json={
                    "id": file_id,
                    "name": name,
                    "parents": [parent],
                    "mimeType": "application/vnd.google-apps.folder",
                    "appProperties": {"minutes_key": key},
                },
            )
        except GoogleError as exc:
            if exc.status != 409:
                raise
        return file_id

    async def upload(
        self, key: str, name: str, parent: str, content: bytes, mime: str = "text/markdown"
    ) -> str:
        found = await self._find(key)
        file_id = found["id"] if found else await self._reserved_id(key)
        if not found:
            try:
                await self.request(
                    "POST",
                    f"{DRIVE}/files",
                    params={"supportsAllDrives": "true"},
                    json={
                        "id": file_id,
                        "name": name,
                        "parents": [parent],
                        "mimeType": mime,
                        "appProperties": {"minutes_key": key},
                    },
                )
            except GoogleError as exc:
                if exc.status != 409:
                    raise
        await self.request(
            "PATCH",
            f"{UPLOAD}/files/{file_id}",
            params={"uploadType": "media", "supportsAllDrives": "true"},
            headers={"Content-Type": mime},
            content=content,
        )
        return file_id

    async def copy(self, key: str, file_id: str, parent: str) -> str:
        found = await self._find(key)
        if found:
            return found["id"]
        data = (
            await self.request(
                "POST",
                f"{DRIVE}/files/{file_id}/copy",
                params={"supportsAllDrives": "true", "fields": "id"},
                json={"parents": [parent], "appProperties": {"minutes_key": key}},
            )
        ).json()
        return data["id"]

    async def download(self, file_id: str, path: Path) -> Path:
        metadata = await self.metadata(file_id)
        if not metadata["mimeType"].startswith(("audio/", "video/")):
            raise ValueError("音声・動画ファイルを指定してください")
        limit = self.settings.max_audio_mb * 1024 * 1024
        if int(metadata.get("size", 0)) > limit:
            raise ValueError("音声・動画が設定されたサイズ上限を超えています")
        temporary = path.with_suffix(".partial")
        try:
            async with self.client.stream(
                "GET",
                f"{DRIVE}/files/{file_id}",
                params={"alt": "media", "supportsAllDrives": "true"},
                headers=await self.headers(),
            ) as response:
                if not response.is_success:
                    raise GoogleError(response.status_code)
                size = 0
                with temporary.open("wb") as handle:
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise ValueError("音声・動画がサイズ上限を超えています")
                        handle.write(chunk)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    async def prepare_space(self, url: str = "", key: str = "") -> tuple[str, str, str]:
        data = self.store.checkpoint(key, "space") if key else None
        if not data:
            if url:
                data = (await self.request("GET", f"{MEET}/spaces/{meet_code(url)}")).json()
            else:
                data = (await self.request("POST", f"{MEET}/spaces", json={})).json()
            if key:
                self.store.checkpoint(key, "space", data)
        name = data["name"]
        configs = [("transcriptionConfig", "autoTranscriptionGeneration")]
        if self.settings.meet_auto_recording:
            configs.append(("recordingConfig", "autoRecordingGeneration"))
        warnings = []
        # Configure independently: lack of transcript entitlement must not block recording.
        for field, generation in configs:
            try:
                updated = (
                    await self.request(
                        "PATCH",
                        f"{MEET}/{name}",
                        params={"updateMask": f"config.artifactConfig.{field}"},
                        json={
                            "name": name,
                            "config": {"artifactConfig": {field: {generation: "ON"}}},
                        },
                    )
                ).json()
                actual = updated.get("config", {}).get("artifactConfig", {})
                if actual.get(field, {}).get(generation) != "ON":
                    warnings.append(f"{field}の自動設定を確認できません")
            except GoogleError as exc:
                if exc.status not in {400, 403}:
                    raise
                warnings.append(f"{field}を設定できません（契約・主催者権限を確認）")
        return name, data["meetingUri"], "／".join(warnings)

    async def conference(self, meeting: Meeting) -> dict:
        if meeting.conference_name:
            return (await self.request("GET", f"{MEET}/{meeting.conference_name}")).json()
        # Bound reused meeting URLs to this scheduled occurrence, never select an older conference.
        lower = (meeting.starts_at - timedelta(minutes=30)).isoformat()
        upper = (meeting.starts_at + timedelta(hours=12)).isoformat()
        records = await self.pages(
            f"{MEET}/conferenceRecords",
            "conferenceRecords",
            pageSize=100,
            filter=(
                f'space.name = "{meeting.meet_name}" AND '
                f'start_time >= "{lower}" AND start_time <= "{upper}"'
            ),
        )
        if len(records) > 1:
            raise ValueError(
                "同じ時間帯のMeet会議が複数あります。sourceで文字起こしを指定してください"
            )
        if not records:
            raise AwaitingSource("Meet開始待ち")
        return records[0]

    async def meet_segments(self, meeting: Meeting) -> tuple[list[Segment], dict]:
        conference = await self.conference(meeting)
        if not conference.get("endTime"):
            raise AwaitingSource("Meet終了待ち")
        name = conference["name"]
        try:
            transcripts = await self.pages(
                f"{MEET}/{name}/transcripts", "transcripts", pageSize=100
            )
        except GoogleError as exc:
            # Transcription entitlement must not block the independent recording fallback.
            if exc.status != 403:
                raise
            transcripts = []
        recordings = await self.pages(f"{MEET}/{name}/recordings", "recordings", pageSize=100)
        if not transcripts:
            ready_recordings = [r for r in recordings if r.get("state") == "FILE_GENERATED"]
            if ready_recordings and len(ready_recordings) == len(recordings):
                return [], {
                    "conference": name,
                    "transcripts": [],
                    "recordings": ready_recordings,
                    "participants": [],
                }
            raise AwaitingSource("Meet文字起こし・録画待ち。使えない契約ではsourceで音声を指定")
        if any(t.get("state") != "FILE_GENERATED" for t in transcripts):
            raise AwaitingSource("Meet文字起こし生成待ち")
        participants = await self.pages(f"{MEET}/{name}/participants", "participants", pageSize=100)
        speakers = {}
        for participant in participants:
            info = (
                participant.get("signedinUser")
                or participant.get("anonymousUser")
                or participant.get("phoneUser")
                or {}
            )
            speakers[participant["name"]] = info.get("displayName", "未確認")
        entries = []
        for transcript in transcripts:
            entries.extend(
                await self.pages(
                    f"{MEET}/{transcript['name']}/entries", "transcriptEntries", pageSize=100
                )
            )
        # Multiple stop/start sessions and pagination can return overlapping entries.
        unique = {entry["name"]: entry for entry in entries}
        ordered = sorted(unique.values(), key=lambda entry: entry["startTime"])
        segments = [
            Segment(
                id=f"s{i:05}",
                text=entry["text"],
                start=entry["startTime"],
                end=entry.get("endTime", ""),
                speaker=speakers.get(entry.get("participant", ""), "未確認"),
            )
            for i, entry in enumerate(ordered)
            if entry.get("text", "").strip()
        ]
        if not segments:
            raise AwaitingSource("Meet文字起こし本文がまだありません")
        if self.settings.meet_auto_recording and (
            not recordings or any(r.get("state") != "FILE_GENERATED" for r in recordings)
        ):
            raise AwaitingSource("Meet録画ファイル生成待ち（手動source入力で切り替え可能）")
        return segments, {
            "conference": name,
            "transcripts": transcripts,
            "recordings": recordings,
            "participants": list(speakers.values()),
        }

    async def capture_started(self, meeting: Meeting) -> bool:
        try:
            conference = await self.conference(meeting)
        except AwaitingSource:
            return False
        try:
            transcripts = await self.pages(
                f"{MEET}/{conference['name']}/transcripts", "transcripts", pageSize=100
            )
        except GoogleError as exc:
            if exc.status != 403:
                raise
            transcripts = []
        recordings = await self.pages(
            f"{MEET}/{conference['name']}/recordings", "recordings", pageSize=100
        )
        return bool(transcripts or recordings)


def text_segments(text: str) -> list[Segment]:
    """Keep raw text intact, including TODO-looking lines; never silently trim evidence."""
    parts = []
    for line in text.splitlines():
        if not line.strip():
            continue
        # Very long lines are split, not truncated, before token budgeting.
        parts.extend(line[i : i + 1500] for i in range(0, len(line), 1500))
    return [Segment(id=f"s{i:05}", text=part) for i, part in enumerate(parts)]


def transcript_json(segments: list[Segment]) -> bytes:
    return json.dumps([s.model_dump() for s in segments], ensure_ascii=False, indent=2).encode()
