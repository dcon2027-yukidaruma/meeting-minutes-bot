# 意思決定記録

## ADR-001：自宅サーバーに通常処理とWhisper、外部にLLM

採用：Python 3.12、discord.py、httpx、SQLite、faster-whisper、さくらAI。

根拠：既存サーバーはWeb処理・Whisperを動かせるがLLMは動かせない。GPUクラウド・ワークフローSaaSを追加せず、必要なLLM呼び出しだけ無料枠へ出す。

影響：CPU版で開始する。本番の短い日本語合成音声での測定は検証記録を参照。実会議の雑音・話者分離を含む品質は別途確認する。

## ADR-002：個人Google One契約ではMeet文字起こしを必須にしない

採用：Meet全文→Meet録画+Whisper→Drive明示入力の順に扱う。

根拠：個人One/AI契約の容量とWorkspaceの全文文字起こし権利は同一ではない。契約の追加購入を要求せず既存資源で運用する。

影響：録画も利用できなければ録音とDriveアップロードは人が行う。完全自動録音とは呼ばない。将来対応Workspaceへ変更しても同じパイプラインを使える。

本番で専用Meetスペースの作成を試し、自動文字起こし・自動録画の設定がAPIから拒否されたため、`/minutes next` の初期modeを `audio` にする。Meetを利用できる契約では明示的に `mode:meet` を選ぶ。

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

## ADR-008：専用ドメインとTaskly認証付き管理画面

採用：`dcon-manage.iy0306.com` をCloudflare Tunnelで自宅のaiohttp管理画面へ接続する。説明・プライバシー・利用条件は公開し、会議一覧・会議登録・元資料指定にはTaskly OAuth Authorization Code + PKCE S256とアカウントallowlistを要求する。

根拠：利用者は既存Tasklyの認証基盤を使うことを希望した。Google OAuthの本番用公開URLも必要。既存サーバーで通常のWeb処理を動かし、外部受信ポート・追加SaaS・公開コードrepoを増やさずに構成する。

影響：Tasklyに専用public client `dcon2027-minutes` とHTTPS callbackを登録する。既存Taskly clientの認証情報を流用しない。識別は変更可能なメールより不変の`sub`を優先し、両allowlistが空なら全員拒否する。TasklyログインとDrive/Meet操作用Google OAuthは別の認可である。

セッション識別子はSecure/HttpOnly/SameSite=Lax Cookie、サーバーにはそのハッシュを保存する。Taskly tokenはFernetで暗号化し、秘密鍵はサーバーの専用portal.envだけに保存する。各保護リクエストでuserinfoとallowlistを再確認する。更新tokenのローテーションは単一portalプロセス内で直列化する。認証・callbackのURLやヘッダーをアクセスログへ出さない。

## ADR-009：BotとWebの権限・実行を分離

採用：botとportalは同じイメージとSQLite WALを使う別コンテナ。portalへDiscord token・Google token・Sakura tokenを渡さず、ジョブの予約と状態確認だけを行う。音声処理・LLM・通知は既存の単一Bot workerが担当する。

影響：Webは任意のTaskly利用者向けではない。人による議事録承認・再実行・中止はDiscordコマンドで行う。元資料更新はDBの元の値を条件にした更新で、処理中へ移った会議を上書きしない。Botが未招待なら管理画面で登録しても準備・処理は始まらない。

## ADR-010：Whisper用PyAVの互換性制限

採用：リリース済みfaster-whisper 1.2.1には `av>=18,<19` を組み合わせる。Whisper構成のDocker CIで、実際のWAVデコードとリサンプリングを実行する。

根拠：本番で合成した日本語音声を処理した際、PyAV 19.0.2が削除済みの `metadata_errors` 引数を拒否した。モデルのロードとimportだけでは検出できない。上流の[問題報告](https://github.com/SYSTRAN/faster-whisper/issues/1589)と[修正](https://github.com/SYSTRAN/faster-whisper/blob/master/faster_whisper/audio.py)を確認した。

影響：上流の修正を含むパッケージがリリースされたら実音声検証後に制限を見直す。未リリースのGit HEADや実行時monkey patchは使わない。

## ADR-011：Guilds IntentでDiscordロールを解決

採用：Guilds Intentだけを有効にし、guildのロール定義を受信する。Message ContentやServer Members等のPrivileged Intentは使わない。

根拠：実際のSlash command受入確認で、Intents.none()ではdiscord.pyのguildロールキャッシュが空のため、interactionのMember.rolesに@everyoneも現れず、許可メンバーを拒否した。guild・channel・roleの制限は維持したまま、SDKがロールIDを解決できるようにする。

影響：Bot参加guildのメタデータ・ロール変更を受信する。メッセージ本文の監視やメンバー一覧の取得は行わない。
