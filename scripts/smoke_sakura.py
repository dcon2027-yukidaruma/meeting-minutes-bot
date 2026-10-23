"""Optional live check with synthetic data only; never loads meeting or Drive content."""

import asyncio
import getpass
import tempfile
from pathlib import Path

from minutes_bot.config import Settings
from minutes_bot.llm import Summarizer
from minutes_bot.models import Segment
from minutes_bot.store import Store


async def run():
    token = getpass.getpass("Sakura API token (hidden): ")
    with tempfile.TemporaryDirectory() as directory:
        settings = Settings(_env_file=None, data_dir=Path(directory), sakura_api_key=token)
        store = Store(settings.data_dir)
        llm = Summarizer(settings, store)
        try:
            facts = await llm.summarize(
                "synthetic-smoke",
                [
                    Segment(id="s00001", text="これは疎通用の架空会議です。"),
                    Segment(
                        id="s00002", text="決定です。テスト用資料を次回の会議までに作成します。"
                    ),
                    Segment(id="s00003", text="担当者は未定です。具体的な期限日も未定です。"),
                ],
                "疎通検証用の架空アジェンダ",
            )
            calls = store.db.execute("SELECT SUM(requests) FROM llm_usage").fetchone()[0]
            print(f"Live Sakura smoke OK: {len(facts)} facts, {calls} requests; quotes validated")
        finally:
            await llm.close()
            store.close()


if __name__ == "__main__":
    asyncio.run(run())
