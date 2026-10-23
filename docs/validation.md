# 検証記録

更新：2026-10-23

## 実施済み

- GitHub組織 `dcon2027-yukidaruma` の存在・GitHub Freeを確認し、非公開repoを作成。
- Driveコネクタで対象フォルダ・録音フォルダ・既存テンプレートを実在確認。既存ファイルへの書き込みはしていない。
- Sakura tokenをActions Secretへ登録。ソースコードやdocsへ記録していない。
- Python 3.12で41件の自動テストに成功。外部APIは模擬。文字起こしAPIが403を返しても録画取得へ進めることを含む。
- Ruff lint / format、deploy.sh構文検証に成功。
- 固定された本番コア依存関係をpip-auditで照合し、既知の脆弱性なし。
- 提供されたさくらtokenで架空の会議データだけを使い実APIの疎通を確認。抽出→照合→統合の3リクエストが成功し、3項目の原文引用を検証。実会議やDriveの内容は送信していない。

## GitHub上のCIでも実施済み

- Linuxで同じ自動テスト・依存監査。
- Dockerコアイメージのビルドとimport、OAuth CLIのhelp。
- Compose設定の解析。

Whisperを含む本番構成のDockerイメージもCIでビルド・importする。CPU用OpenMPライブラリを明示インストールし、Hugging Faceキャッシュを書き込み可能な/dataへ設定。実モデルでの音声認識は本番接続時に確認する。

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

Discord tokenとGoogle OAuth更新tokenを本番サーバーへ配置。実際のGoogle認証で議事録フォルダ、既存テンプレート、録音フォルダの参照に成功。Discord tokenはHTTP200で有効だが、対象guildは未招待で、管理者向け招待URLを利用者へ渡した。Bot本体の起動と本番CDは招待完了後に確認する。

Taskly認証付き管理画面を追加し、ローカルでは計48件の自動テストが成功。追加の7件は未認証境界、state/issuer照合と再利用拒否、許可外アカウント拒否・token失効、CSRF/Origin、更新tokenの並列要求、XSS、処理中ジョブ上書き拒否を確認する。ライブのTaskly metadata・UI・healthを確認し、専用public clientを登録、同じ認証サービスイメージで再起動後healthyを確認した。本人の不変IDだけをallowlistへ設定した。

専用Cloudflare Tunnelと本番接続tokenを準備。管理画面のCIビルド・本番HTTPS・実際のTasklyログイン確認はこの時点で未完了。

## サーバーと認証情報の接続後に残る確認

- Discordアプリ登録・招待・実際のSlash commandとロール制限。
- 主催者Google OAuth同意と、対象Driveへの実際の書き込み権限。
- 個人Google契約でのMeet録画機能、自動開始設定、成果物のAPI取得。
- 自宅CPU/GPUでのWhisperモデルダウンロード・処理時間・音声品質。
- 本番Docker Compose起動・health check・self-hosted runnerからのデプロイと巻き戻し。
- 実会議での決定事項・担当・期限の正確性と、人による承認運用。

API模擬テストの成功をもって本番接続済みや議事録精度を保証するものではない。
