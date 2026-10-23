from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from minutes_bot.models import AwaitingSource, Fact, QualityError, Segment, utcnow
from minutes_bot.render import render
from minutes_bot.service import Service


def facts():
    return [
        Fact(
            kind="decision",
            topic="日程",
            content="リリースを来週へ延期する",
            evidence_ids=["s00000"],
            evidence_quote="来週へ延期します",
        )
    ]


async def test_end_to_end_transcript_archived_draft_and_notice_once(
    settings, store, meeting, google_mock, notify
):
    meeting.source_file_id = "source-transcript-file"
    store.save(meeting)
    google_mock.metadata.return_value = {"mimeType": "text/plain"}
    google_mock.text.return_value = "来週へ延期します"
    llm = AsyncMock()
    llm.summarize.return_value = facts()
    service = Service(settings, store, google_mock, llm, notify)
    await service.tick()
    assert store.get(meeting.id).status == "draft"
    uploaded = [call.args[1] for call in google_mock.upload.await_args_list]
    assert {
        "source-transcript.txt",
        "transcript.json",
        "sources.json",
        "facts.json",
        "議事録.md",
    } <= set(uploaded)
    await service.tick()
    await service.tick()
    messages = [call.args[1] for call in notify.await_args_list]
    assert sum("下書きを保存" in message for message in messages) == 1
    llm.summarize.assert_awaited_once()


async def test_failed_upload_resumes_without_paying_for_llm_again(
    settings, store, meeting, google_mock, notify
):
    meeting.source_file_id = "source-transcript-file"
    store.save(meeting)
    google_mock.metadata.return_value = {"mimeType": "text/plain"}
    google_mock.text.return_value = "来週へ延期します"
    llm = AsyncMock()
    llm.summarize.return_value = facts()
    original = google_mock.upload.side_effect
    failed = False

    def upload(key, *args, **kwargs):
        nonlocal failed
        if key.startswith("minutes:") and not failed:
            failed = True
            raise httpx.ConnectError("not logged")
        return original(key, *args, **kwargs)

    google_mock.upload.side_effect = upload
    service = Service(settings, store, google_mock, llm, notify)
    await service.tick()
    assert store.get(meeting.id).status == "queued"
    pending = store.get(meeting.id)
    pending.due_at = utcnow()
    store.save(pending)
    await service.tick()
    assert store.get(meeting.id).status == "draft"
    llm.summarize.assert_awaited_once()


async def test_not_ready_does_not_consume_llm(settings, store, meeting, google_mock, notify):
    meeting.source_mode = "meet"
    store.save(meeting)
    google_mock.meet_segments.side_effect = AwaitingSource("not yet")
    llm = AsyncMock()
    await Service(settings, store, google_mock, llm, notify).tick()
    assert store.get(meeting.id).status == "waiting"
    llm.summarize.assert_not_called()


async def test_timeout_requires_manual_input(settings, store, meeting, google_mock, notify):
    meeting.starts_at = utcnow() - timedelta(hours=25)
    meeting.source_mode = "audio"
    store.save(meeting)
    llm = AsyncMock()
    await Service(settings, store, google_mock, llm, notify).tick()
    assert store.get(meeting.id).status == "failed"
    llm.summarize.assert_not_called()


async def test_quality_failure_never_publishes_minutes(
    settings, store, meeting, google_mock, notify
):
    meeting.source_file_id = "source-transcript-file"
    store.save(meeting)
    google_mock.metadata.return_value = {"mimeType": "text/plain"}
    google_mock.text.return_value = "来週へ延期します"
    llm = AsyncMock()
    llm.summarize.side_effect = QualityError("引用不一致")
    await Service(settings, store, google_mock, llm, notify).tick()
    assert store.get(meeting.id).status == "failed"
    assert not any(c.args[1] == "議事録.md" for c in google_mock.upload.await_args_list)


async def test_meet_recording_falls_back_to_local_whisper(
    settings, store, meeting, google_mock, notify, tmp_path
):
    meeting.source_mode = "meet"
    store.save(meeting)
    google_mock.meet_segments.return_value = (
        [],
        {
            "conference": "conferenceRecords/c1",
            "transcripts": [],
            "recordings": [
                {"state": "FILE_GENERATED", "driveDestination": {"file": "recording-id"}}
            ],
        },
    )
    transcriber = Mock()
    transcriber.transcribe.return_value = [
        Segment(id="s00000", text="来週へ延期します", start="0s")
    ]
    llm = AsyncMock()
    llm.summarize.return_value = [facts()[0].model_copy(update={"evidence_ids": ["r0-s00000"]})]
    service = Service(settings, store, google_mock, llm, notify, transcriber)
    await service.tick()
    assert store.get(meeting.id).status == "draft"
    transcriber.transcribe.assert_called_once()
    google_mock.copy.assert_awaited_once()
    assert store.checkpoint(meeting.id, "sources")["type"] == "meet_recording_whisper"


async def test_notice_failure_keeps_schedule_and_is_retried(
    settings, store, meeting, google_mock, notify
):
    meeting.status = "scheduled"
    meeting.starts_at = utcnow() + timedelta(hours=1)
    meeting.due_at = meeting.starts_at
    store.save(meeting)
    notify.side_effect = RuntimeError("Discord down")
    service = Service(settings, store, google_mock, AsyncMock(), notify)
    await service.tick()
    assert store.get(meeting.id).status == "scheduled"
    assert not store.noticed(meeting.id, "prepared")
    notify.side_effect = None
    await service.tick()
    assert store.noticed(meeting.id, "prepared")


async def test_approved_notification_is_durable(settings, store, meeting, google_mock, notify):
    meeting.status = "approved"
    meeting.result_file_id = "result"
    store.save(meeting)
    service = Service(settings, store, google_mock, AsyncMock(), notify)
    await service.tick()
    assert store.noticed(meeting.id, "approved")
    assert not store.active()


def test_renderer_keeps_template_sections_and_escapes_injected_markup(meeting):
    fact = facts()[0].model_copy(update={"content": "<script>alert(1)</script> @everyone"})
    result = render(
        meeting,
        [fact],
        [Segment(id="s00000", text="来週へ延期します", start="00:32")],
        "Asia/Tokyo",
    )
    assert "## 次回までのTODO" in result
    assert "00:32" in result
    assert "\\<script\\>" in result
    assert "担当：未確認" in result


def test_changed_template_fails_explicitly(meeting):
    meeting.template = "## 新しい見出し"
    with pytest.raises(QualityError, match="テンプレート"):
        render(meeting, facts(), [], "Asia/Tokyo")
