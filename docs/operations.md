# 運用・CI/CD

## CI

mainへのpush、main向けPR、手動実行で以下を実施する。

- uv.lockの固定依存関係でPython 3.12環境を構築
- Ruff lint / format
- pytest：API模擬、再開、無料枠上限、権限制限、根拠検証、Meetページング、録画フォールバック
- 本番のコア依存関係をpip-auditで照合
- デプロイスクリプトの構文、Compose設定、Whisperを含むDockerイメージのビルド・import・実音声デコーダー検証

CIへDiscord／Google／さくらの秘密情報は渡さない。CIのDockerでfaster-whisperによるWAVデコードとリサンプリングも確認する。モデルを使った日本語音声認識は本番サーバーで別途確認する。

GitHubホスト型runnerは組織の無料分数内で使う。新規pushで古いCIをキャンセルし、15分で打ち切る。無料分数を共有する他repoもあるため、組織のActions予算で有料利用を許可しない設定を確認する。自己所有runnerへCIまで移す場合は、未レビューのPRを自宅サーバー上で実行しないよう別設計が必要。

## CD

初期状態は `DEPLOY_ENABLED=false`。設定前はジョブをskipし、未接続runner待ちを作らない。

mainのCI成功後だけworkflow_runで起動し、PR由来のrunを拒否。テストしたSHAをcheckoutし、self-hosted/linux/minutes-botラベルのrunnerでデプロイする。サーバーでローカルビルドするため、GHCR等の有料容量や画像転送を使わない。GitHub Freeのprivate repoで使えない環境保護機能にも依存しない。

`scripts/deploy.sh` は以下を行う。

1. runtime.env／Google OAuthの配置とSHAを検証。
2. コミット済みファイルだけを `releases/<SHA>` へ展開。
3. Actions Secretのさくらtokenをruntime.envへ原子的に更新。ビルド引数やコマンドラインへ渡さない。
4. ハッシュ付き依存関係からローカルイメージをビルド。
5. 本番設定の事前チェック。
6. コンテナ更新後、Discord接続とworkerのheartbeatでhealthyを待つ。
7. 成功時にcurrentを更新。失敗時、以前のイメージがあればロールバック。

ソースはSHAごとに残し、DB・録音モデル・OAuthを共有永続パスに置く。古いイメージは直近のロールバック用を残し、定期的に人が整理する。データスキーマの自動破壊的移行は行わない。将来のマイグレーションを入れる際はバックアップと巻き戻し互換性を別途設計する。

Sakuraトークンの更新はコンテナ再起動時に適用。アプリのロールバックはソースとイメージが対象で、認証情報の自動巻き戻しはしない。

## プロセスとログ

コンテナは非root、read-only root、能力削除、no-new-privileges、ログ10MB×3。書き込みは/dataと一時領域だけ。モデルは/data/modelsへ保存する。

SQLiteの状態を確認するには `minutes status` を使う。運用ログにはエラー型・会議IDだけを基本とし、API応答本文、音声、プロンプト、トークンを出さない。HTTP debugやDiscord HTTP debugログを有効化しない。

health checkはDiscord接続とworkerタスクの生存確認であり、Google／さくらの疎通や直近ジョブの正しさまでは保証しない。Dockerのunhealthy単独では自動再起動しない。プロセス終了にはrestart policyが適用される。

## バックアップと復旧

SQLiteを稼働中に単にcpせず、Python sqlite3のbackup API、SQLite `.backup`、またはBot停止後にDB/WALを整合した状態で保存する。コピー先はアクセス制限した自宅サーバーのバックアップ領域とする。

```bash
# 更新停止（必要時）
gh variable set DEPLOY_ENABLED --body false --repo dcon2027-yukidaruma/meeting-minutes-bot
```

デプロイ失敗時：Actionsログのエラー型とCompose状態を確認。設定不足ならruntime.envやOAuthを修正してCIを再実行。

会議failed時：statusで原因を確認。Google再認証、さくら枠確認、テンプレート見出し整合などを修正しretry。元資料がなければsource。LLM検証失敗を無視して勝手に公開しない。

OAuth失効時：手元PCでminutes-oauthを再実行し、ファイルを安全に再配置。DBは削除しない。トークン漏洩時は提供者で失効・再発行し、Actions Secretまたはサーバーファイルを更新する。

## 既知の運用上限

- 同時workerは1つ。Whisper処理中もDiscord応答は継続するが、他会議の処理とリマインダーは遅れる場合がある。
- 自動処理対象のactive会議はDB取得100件まで。週次会議向けで、多数の同時予約向けではない。
- 音声は初期値2GB、手動テキストは8MBまで。端末側の録音をBotが自動開始する機能はない。
- sourceで指定した音声はDriveにコピーし、ローカル一時音声は処理後削除する。DB内の発言チェックポイントは残る。
- 人がDriveの議事録本文を編集した後もapproveは本文を上書きしない。生成途中での人の編集は避ける。
