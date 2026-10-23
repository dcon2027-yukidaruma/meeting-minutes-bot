import re
from collections import defaultdict
from zoneinfo import ZoneInfo

from jinja2 import Environment, StrictUndefined

from .models import Fact, Meeting, QualityError, Segment

HEADINGS = [
    "基本情報",
    "現状確認",
    "決定事項",
    "保留・要検討事項",
    "役割分担・担当の更新",
    "次回までのTODO",
    "次回定例",
]


def clean(value: str) -> str:
    # Keep provider/user content from becoming executable markup, links or Discord mentions.
    return re.sub(r"([\\`*_{}\[\]<>#|!])", r"\\\1", value.replace("\n", " ").replace("\r", " "))


def render(meeting: Meeting, facts: list[Fact], segments: list[Segment], timezone: str) -> str:
    headings = re.findall(r"^## (.+?)\s*$", meeting.template, re.MULTILINE)
    if headings != HEADINGS:
        raise QualityError(
            "Driveテンプレートの見出しが変更されています。render.pyを更新してください"
        )
    by_kind = defaultdict(list)
    by_id = {segment.id: segment for segment in segments}
    for fact in facts:
        reference = ", ".join(f"{key} {by_id[key].start}" for key in fact.evidence_ids)
        line = f"- **{clean(fact.topic)}：** {clean(fact.content)}"
        line += f"（担当：{clean(fact.owner)}／期限：{clean(fact.due)}）"
        line += f"\n  - 根拠：{clean(reference)}「{clean(fact.evidence_quote)}」"
        by_kind[fact.kind].append(line)
    empty = "- 確認できる発言なし"
    body = {
        "基本情報": (
            f"- **日時：** {meeting.starts_at.astimezone(ZoneInfo(timezone)):%Y-%m-%d %H:%M %Z}\n"
            "- **参加者：** 未確認（録音端末名と個人名は同一とは限りません）\n"
            "- **欠席者：** 未確認\n"
            f"- **議題：** {clean(meeting.agenda)}"
        ),
        "現状確認": "\n".join(by_kind["status"]) or empty,
        "決定事項": "\n".join(by_kind["decision"]) or empty,
        "保留・要検討事項": "\n".join(by_kind["pending"] + by_kind["proposal"]) or empty,
        "役割分担・担当の更新": "\n".join(by_kind["assignment"]) or empty,
        "次回までのTODO": "\n".join(by_kind["todo"]) or empty,
        "次回定例": "\n".join(by_kind["next"]) or empty,
    }
    template = Environment(undefined=StrictUndefined, autoescape=False).from_string(
        "# DCON2027 定例議事録 — {{ date }}\n\n"
        "> AI生成の下書き・要確認。引用一致は意味の正しさを保証しません。\n\n"
        "{% for heading, content in sections.items() %}## {{ heading }}\n\n"
        "{{ content }}\n\n{% endfor %}"
        "---\n会議ID：{{ id }}／元資料：同フォルダの transcript.json・sources.json\n"
    )
    return template.render(
        date=meeting.starts_at.astimezone(ZoneInfo(timezone)).date(), sections=body, id=meeting.id
    )
