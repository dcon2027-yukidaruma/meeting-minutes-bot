import httpx
import pytest

from minutes_bot.google import Google, GoogleError, drive_id, meet_code, text_segments
from minutes_bot.models import AwaitingSource


class Credentials:
    valid = True
    token = "test-token"


def client_for(settings, store, handler):
    return Google(
        settings,
        store,
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        credentials=Credentials(),
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:80/a",
        "https://evil.test/d/123456789012",
        "https://drive.google.com.evil.test/d/123456789012",
    ],
)
def test_source_urls_do_not_allow_arbitrary_network_targets(url):
    with pytest.raises(ValueError):
        drive_id(url)


def test_drive_and_meet_url_validation():
    assert drive_id("https://docs.google.com/document/d/123456789012/edit") == "123456789012"
    assert drive_id("https://drive.google.com/open?id=123456789012") == "123456789012"
    assert meet_code("https://meet.google.com/abc-defg-hij?authuser=0") == "abc-defg-hij"
    with pytest.raises(ValueError):
        meet_code("https://evil.test/abc-defg-hij")


def test_long_text_has_no_silent_truncation():
    text = "あ" * 10000
    assert "".join(s.text for s in text_segments(text)) == text


async def test_meet_paginates_every_transcript_and_keeps_speakers(settings, store, meeting):
    meeting.meet_name = "spaces/abc"
    seen_pages = []

    def handle(request):
        path = request.url.path
        if path.endswith("/conferenceRecords"):
            assert 'space.name = "spaces/abc"' in request.url.params["filter"]
            assert "start_time <=" in request.url.params["filter"]
            return httpx.Response(
                200,
                json={
                    "conferenceRecords": [
                        {"name": "conferenceRecords/c1", "endTime": "2026-10-23T10:00:00Z"}
                    ]
                },
            )
        if path.endswith("/transcripts"):
            return httpx.Response(
                200,
                json={
                    "transcripts": [
                        {"name": "conferenceRecords/c1/transcripts/t1", "state": "FILE_GENERATED"},
                        {"name": "conferenceRecords/c1/transcripts/t2", "state": "FILE_GENERATED"},
                    ]
                },
            )
        if path.endswith("/recordings"):
            return httpx.Response(200, json={})
        if path.endswith("/participants"):
            return httpx.Response(
                200,
                json={
                    "participants": [{"name": "p1", "signedinUser": {"displayName": "会議室PC"}}]
                },
            )
        if path.endswith("/entries"):
            page = request.url.params.get("pageToken", "first")
            seen_pages.append((path, page))
            number = 2 if page == "page2" else (3 if "/t2/" in path else 1)
            body = {
                "transcriptEntries": [
                    {
                        "name": f"entry{number}",
                        "participant": "p1",
                        "text": f"発言{number}",
                        "startTime": f"2026-10-23T09:0{number}:00Z",
                    }
                ]
            }
            if "/t1/" in path and page == "first":
                body["nextPageToken"] = "page2"
            return httpx.Response(200, json=body)
        raise AssertionError(path)

    google = client_for(settings, store, handle)
    segments, sources = await google.meet_segments(meeting)
    assert [s.text for s in segments] == ["発言1", "発言2", "発言3"]
    assert all(s.speaker == "会議室PC" for s in segments)
    assert len(seen_pages) == 3
    assert len(sources["transcripts"]) == 2
    await google.close()


@pytest.mark.parametrize("transcript_status", [200, 403])
async def test_recording_fallback_without_transcript_entitlement(
    settings, store, meeting, transcript_status
):
    meeting.conference_name = "conferenceRecords/c1"

    def handle(request):
        path = request.url.path
        if path.endswith("/c1"):
            return httpx.Response(200, json={"name": "conferenceRecords/c1", "endTime": "ended"})
        if path.endswith("/transcripts"):
            return httpx.Response(transcript_status, json={})
        if path.endswith("/recordings"):
            return httpx.Response(
                200,
                json={
                    "recordings": [
                        {"state": "FILE_GENERATED", "driveDestination": {"file": "recording-file"}}
                    ]
                },
            )
        raise AssertionError(path)

    google = client_for(settings, store, handle)
    segments, sources = await google.meet_segments(meeting)
    assert not segments
    assert sources["recordings"][0]["driveDestination"]["file"] == "recording-file"
    await google.close()


async def test_no_processing_until_conference_ends(settings, store, meeting):
    google = client_for(
        settings,
        store,
        lambda _: httpx.Response(
            200, json={"conferenceRecords": [{"name": "conferenceRecords/live"}]}
        ),
    )
    with pytest.raises(AwaitingSource, match="終了待ち"):
        await google.meet_segments(meeting)
    await google.close()


async def test_recording_still_configured_when_transcription_is_forbidden(settings, store):
    settings.meet_auto_recording = True
    patched = []

    def handle(request):
        if request.method == "POST":
            return httpx.Response(
                200, json={"name": "spaces/a", "meetingUri": "https://meet.test/a"}
            )
        mask = request.url.params["updateMask"]
        patched.append(mask)
        if mask.endswith("transcriptionConfig"):
            return httpx.Response(403, json={"error": {"message": "sensitive internal data"}})
        return httpx.Response(
            200,
            json={
                "config": {"artifactConfig": {"recordingConfig": {"autoRecordingGeneration": "ON"}}}
            },
        )

    google = client_for(settings, store, handle)
    _, _, warning = await google.prepare_space(key="m1")
    assert len(patched) == 2
    assert "transcriptionConfig" in warning
    assert "sensitive" not in warning
    await google.close()


async def test_retries_dont_duplicate_drive_file_and_do_replace_partial_media(settings, store):
    created = []
    uploaded = []

    def handle(request):
        if request.url.path.endswith("/generateIds"):
            return httpx.Response(200, json={"ids": ["preallocated-id"]})
        if request.method == "GET":
            return httpx.Response(200, json={"files": []})
        if request.method == "POST":
            created.append(request.content)
            return httpx.Response(200 if len(created) == 1 else 409, json={})
        uploaded.append(request.content)
        assert request.headers["Content-Type"] == "text/markdown"
        return httpx.Response(200, json={"id": "preallocated-id"})

    google = client_for(settings, store, handle)
    first = await google.upload("minutes:m1", "議事録.md", "parent", b"first")
    second = await google.upload("minutes:m1", "議事録.md", "parent", b"second")
    assert first == second == "preallocated-id"
    assert uploaded == [b"first", b"second"]
    await google.close()


async def test_error_messages_do_not_include_provider_payload(settings, store):
    google = client_for(
        settings, store, lambda _: httpx.Response(403, text="secret-original-content")
    )
    with pytest.raises(GoogleError) as error:
        await google.metadata("id")
    assert "secret-original-content" not in str(error.value)
    await google.close()
