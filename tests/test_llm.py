import json

import httpx
import pytest

from minutes_bot.llm import Summarizer, validate_evidence
from minutes_bot.models import Fact, QualityError, Segment


def decision(**updates):
    return Fact(
        kind="decision",
        topic="日程",
        content="リリースを延期",
        owner="未確認",
        due="未確認",
        evidence_ids=["s1"],
        evidence_quote="来週へ延期します",
        **updates,
    )


def test_hallucinated_quote_or_id_is_rejected():
    segments = [Segment(id="s1", text="来週へ延期します")]
    validate_evidence([decision()], segments)
    with pytest.raises(QualityError, match="引用"):
        validate_evidence(
            [decision().model_copy(update={"evidence_quote": "本日公開します"})], segments
        )
    with pytest.raises(QualityError, match="発言ID"):
        validate_evidence(
            [decision().model_copy(update={"evidence_ids": ["not-present"]})], segments
        )


async def test_llm_calls_are_checkpointed_and_require_complete_json(settings, store):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {"facts": [decision().model_dump()]}, ensure_ascii=False
                            )
                        },
                    }
                ]
            },
        )

    llm = Summarizer(settings, store, httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    segments = [Segment(id="s1", text="来週へ延期します")]
    first = await llm.ask("m1", "extract", {"text": "same"}, segments)
    second = await llm.ask("m1", "extract", {"text": "same"}, segments)
    assert first == second
    assert len(calls) == 1
    assert calls[0]["model"] == "gpt-oss-120b"
    await llm.close()


@pytest.mark.parametrize("reason,content", [("length", '{"facts":[]}'), ("stop", "not JSON")])
async def test_incomplete_or_invalid_output_cannot_be_published(settings, store, reason, content):
    llm = Summarizer(
        settings,
        store,
        httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={"choices": [{"finish_reason": reason, "message": {"content": content}}]},
                )
            )
        ),
    )
    with pytest.raises(QualityError):
        await llm.ask("m1", "extract", {}, [Segment(id="s1", text="原文")])
    await llm.close()


def test_token_chunking_preserves_all_segments(settings, store):
    llm = Summarizer(settings, store)
    segments = [Segment(id=f"s{i}", text="議題に関する発言です。" * 60) for i in range(30)]
    groups = llm.chunks(segments, "会議の議題")
    assert len(groups) > 1
    assert [s.id for group in groups for s in group] == [s.id for s in segments]


async def test_validation_pass_and_global_reconciliation_are_both_run(settings, store):
    tasks = []

    def handle(request):
        payload = json.loads(json.loads(request.content)["messages"][1]["content"])
        tasks.append(payload["task"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {"facts": [decision().model_dump()]}, ensure_ascii=False
                            )
                        },
                    }
                ]
            },
        )

    llm = Summarizer(settings, store, httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert await llm.summarize("m1", [Segment(id="s1", text="来週へ延期します")], "議題")
    assert [task.split(":")[0] for task in tasks] == ["extract", "audit", "reconcile"]
    await llm.close()
