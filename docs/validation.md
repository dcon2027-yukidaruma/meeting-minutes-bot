# 検証記録

更新：2026-10-23

## 実施済み

- GitHub組織 `dcon2027-yukidaruma` の存在・GitHub Freeを確認し、非公開repoを作成。
- Driveコネクタで対象フォルダ・録音フォルダ・既存テンプレートを実在確認。既存ファイルへの書き込みはしていない。
- Sakura tokenをActions Secretへ登録。ソースコードやdocsへ記録していない。
- Python 3.12で48件の自動テストに成功。外部APIは模擬。文字起こしAPIが403を返しても録画取得へ進めることを含む。
- Ruff lint / format、deploy.sh構文検証に成功。
- 固定された本番コア依存関係をpip-auditで照合し、既知の脆弱性なし。
- 提供されたさくらtokenで架空の会議データだけを使い実APIの疎通を確認。抽出→照合→統合の3リクエストが成功し、3項目の原文引用を検証。実会議やDriveの内容は送信していない。

## GitHub上のCIでも実施済み

- Linuxで同じ自動テスト・依存監査。
- Dockerコアイメージのビルドとimport、OAuth CLIのhelp。
- Compose設定の解析。

Whisperを含む本番構成のDockerイメージもCIでビルド・importする。CPU用OpenMPライブラリを明示インストールし、Hugging Faceキャッシュを書き込み可能な/dataへ設定。

ローカルPCのDockerデーモンは利用できないため、コンテナビルドはGitHub上で確認。
初回実装コミット `d940ef1a1ca6403fdbae8b630df20725aaf27073` の [CI実行](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39900510374) は全ステップ成功。
Whisperを含む構成はコミット `61ddc3423060d38ec69e9bb11f635839a1b2a785` の [CI実行](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39901106291) でビルド・importまで成功。
リポジトリはprivate、mainを既定ブランチ、`DEPLOY_ENABLED=false` を確認済み。

SSHで本番サーバーへの接続を確認。Dockerが未導入のため、管理者認証を要する初期設定スクリプトを用意。アプリコードと公式GitHub runnerパッケージ（SHA256照合済み）をユーザー専用のステージング領域へ転送した。

その後、本番サーバー上で以下も確認済み。

- Docker 29.1.3、Compose 2.40.3、ユーザーサービスのlinger設定。
- GitHub runner 2.338.1をリポジトリへ登録し、専用ラベルminutes-botでonline。
- deploy/dcon-minutes-runner.serviceに対応するユーザーサービスがactive。
- サーバー自身でWhisperを含むDockerイメージのビルドに成功。
- large-v3-turboモデルをダウンロードし、CPU/int8での実ロードに成功。

Chrome拡張機能で専用Google Cloudプロジェクト `dcon2027-yukidaruma-minutes` とDiscordアプリ `Yukidaruma Minutes` を作成。利用者の明示承認後に規約同意とGoogleの4スコープ認可を実施した。課金アカウントは紐付けていない。

Discord tokenとGoogle OAuth更新tokenを本番サーバーへ配置。実際のGoogle認証で議事録フォルダ、既存テンプレート、録音フォルダの参照に成功。その後サーバー管理者がBotを招待し、対象guildへの参加、指定チャンネルの参照、9種類のSlash command登録を確認した。

Taskly認証付き管理画面を追加し、ローカルでは計48件の自動テストが成功。追加の7件は未認証境界、state/issuer照合と再利用拒否、許可外アカウント拒否・token失効、CSRF/Origin、更新tokenの並列要求、XSS、処理中ジョブ上書き拒否を確認する。ライブのTaskly metadata・UI・healthを確認し、専用public clientを登録、同じ認証サービスイメージで再起動後healthyを確認した。本人の不変IDだけをallowlistへ設定した。

専用Cloudflare Tunnelで本番HTTPSを公開し、公開ページのHTTP200、未認証dashboardのログイン誘導を確認。本人がChromeでTasklyにログイン後、実際に会議管理画面へ戻り本人名を表示した。Google OAuthのホーム・プライバシー・利用条件URLも専用ドメインで保存済み。

コミット `4760bb768db42fb8b278583f949e34ef7585a107` の [CI](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39910136905) と [本番portal CD](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39910230352) が成功。自己所有runnerからのビルド、portal・Tunnelのhealthy確認、リリースsymlink更新まで検証した。

日本語合成音声による実テストでfaster-whisperとPyAV 19の非互換を検出。PyAVを18系へ固定し、モデルをダウンロードしない実デコーダー検証をDocker CIに追加した（ADR-010）。

修正コミット `923c1c0ecf25a82759b6acf7df0b162837ba2619` の [CI](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39911098855) と [portal CD](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39911205191) が成功。15.9秒の日本語合成音声を本番CPU/int8のlarge-v3-turboで4.21秒で認識。さくらAIで3項目を抽出・照合・統合し、引用一致を検証した。既存テンプレートから下書きを生成し、[動作確認用フォルダ](https://drive.google.com/drive/folders/1K2LQ1M8LX1kA3DFdAtqF5U7_F36J9OhF)へ音声・文字起こし・議事録・元資料情報を保存。議事録の全文読み戻しと音声サイズの一致も確認した。合成音声の短時間テストであり、雑音・複数話者・長時間会議での精度や速度を保証しない。

Google OAuthは利用者の追加承認後に `In production` へ変更し、同じ4スコープで更新tokenを取り直して本番へ配置した。Googleの第三者向けアプリ審査を完了した状態ではなく、専用の主催者アカウントで運用する。

Bot招待後、上記のCI成功済みSHAをdeploy.shで起動し、Bot・portal・Tunnelがすべてhealthyであることを確認。`DEPLOY_ENABLED=true` として、以降のCI成功から全体CDが動く設定にした。

さらに同じ合成音声をBotのキューへ登録し、常駐workerによるアジェンダ準備、Drive音声のダウンロード・原本保管、Whisper、さくらAI、テンプレート議事録生成が `draft` まで完了した。テスト会議IDは `7ae94b44e759`、[結果フォルダ](https://drive.google.com/drive/folders/1z2yVBhgnsWC10zyy0BJdjoi3F5rVvCMQ)。実会議と混同しないようアジェンダに動作確認専用と明記し、人による確認済みにはしていない。

指定チャンネルへの下書き完了通知をDB記録とChromeのDiscord画面の両方で確認した。実際のSlash commandではGuilds Intent不足による一般メンバーの拒否を検出し、ロールキャッシュを受信するよう修正した（ADR-011）。

修正後は本人のDiscordアカウントから `/minutes list` が正常に応答した。最終コード `846eec3d76d820d654c7826c79efce74fa8cc53d` の [CI](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39912950109) と [全体CD](https://github.com/dcon2027-yukidaruma/meeting-minutes-bot/actions/runs/39913045746) が成功し、Bot・portal・Tunnelがhealthy。実際の `/minutes next` でテスト予約 `466c19cf4977` を作成し、mode省略時にaudioとして登録・アジェンダ準備できたことも確認した。

この予約は同じDiscord画面で `/minutes cancel` を実行し、Botの応答・DB・管理画面でcancelledを確認した。テスト予定は残っていない。合成音声の議事録は確認用のdraftとして保持する。認証情報は本番へ安全に配置した後、一時的なローカルコピーを削除した。

同じGoogle認証で動作確認用Meetスペースの作成に成功したが、そのスペースへの自動文字起こし・自動録画設定はAPIが拒否した。通常運用の初期modeをaudioへ変更した。会議への参加、手動録画の契約権、成果物生成はこのテストに含まない。

## サーバーと認証情報の接続後に残る確認

- 実会議でのsource・ready・approve等の操作。許可外のguild/channel/role拒否は模擬テストで確認済みで、実際の別メンバーによる確認は未実施。
- 個人Google契約でのMeet録画機能、自動開始設定、成果物のAPI取得。
- 雑音・複数話者・長時間の実会議音声での処理時間・品質。
- 障害時の実際の巻き戻し。
- 実会議での決定事項・担当・期限の正確性と、人による承認運用。

API模擬テストの成功をもって本番接続済みや議事録精度を保証するものではない。
