# 意思決定記録

## ADR-001：自宅サーバーに通常処理とWhisper、外部にLLM

採用：Python 3.12、discord.py、httpx、SQLite、faster-whisper、さくらAI。

根拠：既存サーバーはWeb処理・Whisperを動かせるがLLMは動かせない。GPUクラウド・ワークフローSaaSを追加せず、必要なLLM呼び出しだけ無料枠へ出す。

影響：実機のASR速度・日本語認識精度は未測定。CPU版で開始し、GPU対応はサーバー構成が分かってから判断する。

## ADR-002：個人Google One契約ではMeet文字起こしを必須にしない

採用：Meet全文→Meet録画+Whisper→Drive明示入力の順に扱う。

根拠：個人One/AI契約の容量とWorkspaceの全文文字起こし権利は同一ではない。契約の追加購入を要求せず既存資源で運用する。

影響：録画も利用できなければ録音とDriveアップロードは人が行う。完全自動録音とは呼ばない。将来対応Workspaceへ変更しても同じパイプラインを使える。

## ADR-003：Gateway型Discord Bot、Slash command限定

採用：外向きGateway接続。guild/channel/role allowlist、DM不可、Message Content Intent不要。

根拠：自宅へのWebhook受信ポートを開かず、コマンドの入力型と権限を明確にできる。

影響：Discordアプリとtokenの作成・招待が別途必要。Botは他ユーザーへ勝手にDMしない。

## ADR-004：原文・根拠付き抽出と人による確認

採用：分割抽出→原文照合→全体統合→プログラムでMarkdown生成→下書き→approve記録。

根拠：長文を短く要約し続けると担当・期限・撤回を失い得る。引用を機械検証し、テンプレートの見出しはコードで保持する。

影響：LLM呼び出しは複数回になる。引用が正しくても意味の誤りは残るため、最終的な精度判断は人が行う。現状は特定テンプレートの7節に対応し、見出し変更時はコード変更が必要。

## ADR-005：GitHub Freeと自己所有runnerによるCD

採用：CIはホスト型Actions、CDは自宅の専用self-hosted runner。イメージはサーバーでローカルビルド。

根拠：組織はGitHub Freeのprivate repo。有料レジストリやprivate repoの有料環境保護機能を前提にしない。

影響：CIは組織の無料分数を消費する。CI成功済みmainだけをCDし、PRのコードを自宅runnerで直接実行しない。mainへ変更可能な人は本番コードも変更可能なため、組織の書込権限を適切に管理する。

## ADR-006：SecretsとOAuthはコードから分離

採用：さくらtokenはGitHub Actions Secret、Discord tokenとGoogle認証はサーバーの制限ファイル。

根拠：Git・Dockerビルド引数・ログに秘密情報を入れない。チャットのDriveコネクタ認証を抽出・再利用しない。

影響：サーバー接続情報だけでは運用開始できず、Bot設定と主催者OAuthも必要。トークン再発行時はSecretや設定を更新し再起動する。

## ADR-007：SQLiteとチェックポイントで再開

採用：単一worker、SQLite WAL、プロセス排他、ASR/LLMチェックポイント、Drive予約ID。

根拠：サーバー再起動や外部API障害時に最初から要約をやり直すと無料枠を消費し、Driveファイルも重複しやすい。

影響：水平分散や高い同時処理量は対象外。通知とDriveコピーの厳密な一回実行保証はしない。
