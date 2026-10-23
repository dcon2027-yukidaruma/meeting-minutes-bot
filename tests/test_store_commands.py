from datetime import UTC, datetime

import pytest

from minutes_bot.bot import MinutesCommands, authorized, parse_start
from minutes_bot.config import Settings
from minutes_bot.models import utcnow
from minutes_bot.store import Store


def test_duplicate_request_and_restart_recovery(store, meeting, tmp_path):
    duplicate = store.add(
        request_id=meeting.request_id,
        title="違う名前",
        starts_at=utcnow(),
        agenda="ignored",
        source_mode="text",
        channel_id=456,
        created_by=1,
    )
    assert duplicate.id == meeting.id
    assert duplicate.title == "定例"
    assert store.claim(meeting.id) is not None
    assert store.claim(meeting.id) is None
    reopened = Store(tmp_path)
    reopened.recover()
    assert reopened.get(meeting.id).status == "queued"
    reopened.close()


def test_checkpoints_survive_restart(store, meeting, tmp_path):
    store.checkpoint(meeting.id, "segments", [{"id": "s1", "text": "根拠"}])
    reopened = Store(tmp_path)
    assert reopened.checkpoint(meeting.id, "segments")[0]["text"] == "根拠"
    reopened.close()


def test_atomic_monthly_limit_including_jst_reset(store):
    october = datetime(2026, 10, 31, 14, 59, tzinfo=UTC)
    november = datetime(2026, 10, 31, 15, 0, tzinfo=UTC)
    store.reserve_llm(1, october)
    with pytest.raises(ValueError, match="月間"):
        store.reserve_llm(1, october)
    store.reserve_llm(1, november)


@pytest.mark.parametrize(
    "guild,channel,roles,admin,expected",
    [
        (123, 456, {789}, False, True),
        (123, 456, set(), True, True),
        (123, 456, set(), False, False),
        (None, 456, {789}, True, False),
        (999, 456, {789}, True, False),
        (123, 999, {789}, True, False),
    ],
)
def test_commands_fail_closed(settings, guild, channel, roles, admin, expected):
    assert authorized(settings, guild, channel, roles, admin) is expected


def test_empty_allowlist_denies_administrator(settings):
    settings.discord_allowed_role_ids = ""
    assert not authorized(settings, 123, 456, set(), True)


def test_japan_date_and_explicit_offset_agree():
    assert parse_start("2026-10-28 18:00", "Asia/Tokyo") == parse_start(
        "2026-10-28T09:00:00+00:00", "Asia/Tokyo"
    )


def test_no_live_tokens_in_settings_repr():
    settings = Settings(
        _env_file=None, sakura_api_key="hidden-sakura", discord_token="hidden-discord"
    )
    assert "hidden-sakura" not in repr(settings)
    assert "hidden-discord" not in repr(settings)


def test_slash_command_definitions_can_be_constructed():
    commands = MinutesCommands(None)
    assert {c.name for c in commands.commands} == {
        "next",
        "list",
        "status",
        "source",
        "ready",
        "run",
        "retry",
        "approve",
        "cancel",
    }
