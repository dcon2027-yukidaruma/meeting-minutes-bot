import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

from .models import Meeting, utcnow


class Store:
    """Durable single-worker queue. Transactions also guard quotas and duplicate commands."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "minutes.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS meetings (
                id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL, due_at TEXT NOT NULL, body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                meeting_id TEXT NOT NULL, step TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY (meeting_id, step)
            );
            CREATE TABLE IF NOT EXISTS notices (
                meeting_id TEXT NOT NULL, kind TEXT NOT NULL, sent_at TEXT NOT NULL,
                PRIMARY KEY (meeting_id, kind)
            );
            CREATE TABLE IF NOT EXISTS llm_usage (
                month TEXT PRIMARY KEY, requests INTEGER NOT NULL
            );
        """)

    def close(self) -> None:
        self.db.close()

    def add(self, **values) -> Meeting:
        row = self.db.execute(
            "SELECT body FROM meetings WHERE request_id=?", (values["request_id"],)
        ).fetchone()
        if row:
            return Meeting.model_validate_json(row["body"])
        meeting = Meeting(id=uuid.uuid4().hex[:12], **values)
        self.save(meeting)
        return meeting

    def save(self, meeting: Meeting) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO meetings VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "status=excluded.status,due_at=excluded.due_at,body=excluded.body",
                (
                    meeting.id,
                    meeting.request_id,
                    meeting.status,
                    meeting.due_at.isoformat(),
                    meeting.model_dump_json(),
                ),
            )

    def get(self, meeting_id: str) -> Meeting:
        row = self.db.execute("SELECT body FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if not row:
            raise ValueError("会議IDが見つかりません")
        return Meeting.model_validate_json(row["body"])

    def active(self) -> list[Meeting]:
        rows = self.db.execute(
            "SELECT body FROM meetings WHERE status != 'cancelled' AND (status != 'approved' "
            "OR NOT EXISTS (SELECT 1 FROM notices "
            "WHERE meeting_id=meetings.id AND kind='approved')) "
            "ORDER BY due_at LIMIT 100"
        ).fetchall()
        return [Meeting.model_validate_json(row["body"]) for row in rows]

    def claim(self, meeting_id: str) -> Meeting | None:
        with self.db:
            changed = self.db.execute(
                "UPDATE meetings SET status='processing' WHERE id=? "
                "AND status IN ('scheduled','waiting','queued','preparing')",
                (meeting_id,),
            ).rowcount
            if not changed:
                return None
            meeting = self.get(meeting_id)
            meeting.status = "processing"
            self.save(meeting)
            return meeting

    def recover(self) -> None:
        for row in self.db.execute(
            "SELECT body FROM meetings WHERE status='processing'"
        ).fetchall():
            meeting = Meeting.model_validate_json(row["body"])
            meeting.status = "queued"
            self.save(meeting)

    def checkpoint(self, meeting_id: str, step: str, value=None):
        if value is None:
            row = self.db.execute(
                "SELECT body FROM checkpoints WHERE meeting_id=? AND step=?", (meeting_id, step)
            ).fetchone()
            return json.loads(row["body"]) if row else None
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO checkpoints VALUES (?,?,?)",
                (meeting_id, step, json.dumps(value, ensure_ascii=False)),
            )
        return value

    def clear_source(self, meeting_id: str) -> None:
        with self.db:
            self.db.execute(
                "DELETE FROM checkpoints WHERE meeting_id=? AND step IN "
                "('segments','sources','facts','minutes')",
                (meeting_id,),
            )

    def noticed(self, meeting_id: str, kind: str) -> bool:
        return (
            self.db.execute(
                "SELECT 1 FROM notices WHERE meeting_id=? AND kind=?", (meeting_id, kind)
            ).fetchone()
            is not None
        )

    def mark_notice(self, meeting_id: str, kind: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO notices VALUES (?,?,?)",
                (meeting_id, kind, utcnow().isoformat()),
            )

    def reserve_llm(self, limit: int, now: datetime | None = None) -> None:
        # Sakura resets by Japan calendar month. Reserve BEFORE sending, including retries.
        from zoneinfo import ZoneInfo

        month = (now or datetime.now(UTC)).astimezone(ZoneInfo("Asia/Tokyo")).strftime("%Y-%m")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO llm_usage VALUES (?,0)", (month,))
            changed = self.db.execute(
                "UPDATE llm_usage SET requests=requests+1 WHERE month=? AND requests<?",
                (month, limit),
            ).rowcount
            if not changed:
                raise ValueError("月間LLM呼び出し上限に達しました。無料枠を確認してください")
