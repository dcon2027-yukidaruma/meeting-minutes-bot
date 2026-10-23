from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from minutes_bot.config import Settings
from minutes_bot.models import utcnow
from minutes_bot.render import HEADINGS
from minutes_bot.store import Store


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        discord_guild_id=123,
        discord_channel_id=456,
        discord_allowed_role_ids="789",
        sakura_api_key="not-a-real-key",
        llm_input_tokens=8000,
    )


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path)
    yield result
    result.close()


@pytest.fixture
def meeting(store):
    result = store.add(
        request_id="request-1",
        title="定例",
        starts_at=utcnow() - timedelta(minutes=5),
        agenda="リリース日程",
        source_mode="text",
        channel_id=456,
        created_by=1,
    )
    result.status = "queued"
    result.folder_id = "folder-1234567890"
    result.agenda_file_id = "agenda-1234567890"
    result.template = "# 議事録\n\n" + "\n\n".join(f"## {h}\n\n- " for h in HEADINGS)
    store.save(result)
    return result


@pytest.fixture
def google_mock():
    result = AsyncMock()
    result.upload.side_effect = lambda key, *args, **kwargs: f"file-{key}"
    result.folder.return_value = "folder-new"
    return result


@pytest.fixture
def notify():
    return AsyncMock()
