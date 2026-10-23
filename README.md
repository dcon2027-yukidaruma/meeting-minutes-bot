# DCON2027 ゆきだるま 議事録Bot

Discordで次回会議を登録し、Google Meetの文字起こし／録画、またはDriveの音声から、日本語議事録の下書きを作成します。Whisperは自宅サーバー、要約はさくらのAI Engine、保存先は既存の `DCON2027_☃️ / 01_議事録` です。

**現状：Discord Botと[管理画面](https://dcon-manage.iy0306.com)は本番稼働中。Google Driveへ接続し、Tasklyの固定ユーザーIDで管理画面の利用を制限しています。** 全体のCI/CDは `DEPLOY_ENABLED=true` で有効です。実施済みの検証とMeetの制限は [検証記録](docs/validation.md) を参照してください。

## 使い方

```text
/minutes next title:定例 starts_at:2026-10-28 18:00 agenda:開発進捗・提出物 mode:meet
/minutes status meeting_id:<通知されたID>
/minutes ready meeting_id:<ID>
```

`next` で会議フォルダ・アジェンダ・Meetリンクを準備し、開始前に通知します。会議終了後に資料を待ち、取得できたら文字起こし・抽出・照合・統合を実行し、下書きのリンクを通知します。

**個人のGoogle One／Google AI契約では、Meetの全文文字起こしは利用できる前提にしません。** Meetに録画があればWhisperへ自動で回します。録画も使えない場合は既存PC／スマホで録音し、Driveに保存して指定してください。

```text
/minutes next title:対面定例 starts_at:2026-10-28 18:00 agenda:開発進捗 mode:audio
/minutes source meeting_id:<ID> file_url:<Driveの音声ファイルURL>
/minutes approve meeting_id:<ID>
```

音声をアップロードしただけでどの会議かを推測して取り込むことはしません。`source` で対応を明示します。対面会議で1台のPCからMeetへ参加すると、参加者名は端末のアカウント名であり個人の話者識別にはなりません。

## 構成

```mermaid
flowchart LR
  D[Discord /minutes next] --> Q[(SQLite 永続キュー)]
  Q --> A[Driveアジェンダ・Meet準備]
  Q --> P[定期ポーリング]
  P --> T[Meet全文文字起こし]
  P --> R[Meet録画]
  U[Drive音声 /minutes source] --> W[自宅Whisper]
  R --> W
  T --> L[さくらAI 抽出・照合・統合]
  W --> L
  L --> F[既存テンプレートでMarkdown生成]
  F --> G[Driveへ原文・根拠・議事録保存]
  G --> N[Discord完了通知・人による確認]
```

## ドキュメント

- [仕様・状態遷移](docs/specification.md)
- [Discordコマンド](docs/commands.md)
- [セットアップと必要な認証情報](docs/setup.md)
- [CI/CD・バックアップ・障害復旧](docs/operations.md)
- [Meetの対応契約と制約・調査元](docs/meet.md)
- [意思決定記録](docs/decisions.md)
- [検証記録](docs/validation.md)

## 開発

Python 3.12 と uv 0.11.3 を使用します。Whisper不要のテストではGPU・Discord・Google・さくらの認証は不要です。

```bash
uv sync --frozen --python 3.12
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
# 音声処理も動かすサーバーでは
uv sync --frozen --extra whisper --python 3.12
```

本番はDocker Composeで実行します。設定手順は [setup.md](docs/setup.md) を参照してください。公開HTTPポート・有料レジストリ・GPUクラウドは使用しません。
