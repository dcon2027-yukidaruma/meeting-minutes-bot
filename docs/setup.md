# セットアップ

SSH接続先 `nishikawa-sv-vm-dcon` に接続確認済み。Ubuntu 26.04.1 LTS、4コア、メモリ16GB、ルートディスク空き約50GB。初回確認時はDocker未導入で、sudoに対話認証が必要。GPUは必須ではない。CPU Whisperの実際の速度はモデル接続後に計測する。

初期管理者設定は `scripts/bootstrap-server.sh` にまとめた。Ubuntu公式パッケージからDocker/Composeを導入し、runnerユーザーのDocker操作権限、ログアウト後のユーザーサービス継続、Bot専用ディレクトリを設定する。実行には管理者のsudo認証が必要。

## あとで必要な情報

| 情報 | 用途 | 配置 |
|---|---|---|
| サーバーの接続先、SSHユーザー、認証方法、OS、CPU/RAM/GPU | 初期構築・Whisper設定 | リポジトリに記載しない |
| Discord Bot token | コマンド受信・通知 | サーバーruntime.env |
| Discord guild/channel/許可role IDs | コマンド実行制限 | サーバーruntime.env |
| Google OAuth Desktopクライアント | 主催者のDrive/Meetアクセス | 手元PCで認証 |
| Google OAuth更新トークン | 自宅サーバーの無人処理 | サーバーsecrets/google-token.json |
| さくらAI token | 要約 | Actions Secret `SAKURA_API_KEY`（登録済み） |

チャットのGoogle Driveコネクタ認証は、自宅サーバーに持ち出して使える認証情報ではない。Bot用に主催者アカウントで別途OAuth同意を行う。Drive容量の契約とMeet機能の契約も別。

## 1. Discordアプリ

1. [Developer Portal](https://discord.com/developers/applications)でアプリとBotを作成する。
2. Bot tokenを取得し、サーバー設定へ入れる。コード・docs・チャットに掲載しない。
3. OAuth2で `bot` と `applications.commands` を選択し、対象サーバーへ招待。
4. 通知チャンネルの View Channel / Send Messages / Embed Links を許可。Administrator権限やMessage Content Intentは不要。
5. Discordの開発者モードでサーバーID、通知チャンネルID、実行許可ロールIDを取得。
6. `.env.example` に対応する設定をruntime.envへ記入する。

コマンドは指定guildに登録するので全体反映を待つ必要はない。コマンドの応答は本人だけに表示し、会議登録完了・録音確認・議事録完成は指定チャンネルに通知する。

本番用アプリは `Yukidaruma Minutes`（ID `1563054026533240832`）。サーバー管理者は[招待リンク](https://discord.com/oauth2/authorize?client_id=1563054026533240832&integration_type=0&scope=bot%20applications.commands&permissions=19456&guild_id=1420574086349848578&disable_guild_select=true)から `☃(DCON2027)` へ追加する。権限整数19456はView Channels / Send Messages / Embed Linksのみ。一般メンバーにはBotを追加する権限がないため、アプリ所有者による作成とサーバー管理者による招待を分けて進める。

## 2. Google OAuth

本番用の専用プロジェクトは `dcon2027-yukidaruma-minutes`。説明・プライバシー・利用条件のURLには `https://dcon-manage.iy0306.com` を使用する。[管理画面とTaskly認証の設定](portal.md)も参照。

1. [Google Cloud Console](https://console.cloud.google.com/)でプロジェクトを作成し、Google Drive APIを有効にする。Meetモードを使う場合はGoogle Meet REST APIも有効化する。
2. OAuth同意画面を設定し、Desktop app型のOAuthクライアントJSONを手元PCへ保存する。
3. 手元PCのクローンで認証する。

```bash
uv sync --frozen --python 3.12
# 個人One契約で、まず手動録音→Drive→Whisperを使う場合
uv run minutes-oauth --client /安全な場所/client-secret.json --drive-only
# Meet APIによる自動取得も検証する場合
uv run minutes-oauth --client /安全な場所/client-secret.json
```

ブラウザーで会議の主催者のアカウントを選択する。このアカウントに既存 `01_議事録` と `録音` フォルダの編集権限が必要。認証結果 `secrets/google-token.json` はサーバーの同名パスへ安全に転送する。ファイルはGitで無視する。

Chrome拡張機能など、操作するブラウザーを指定する場合は `--no-browser` を追加し、表示された認証URLをそのブラウザーで開く。OSの既定ブラウザーは起動しない。認証のコールバックは実行したPC上の一時的なlocalhostポートで受け取る。

Meetの自動開始設定には `meetings.space.settings`、Meet作成に `meetings.space.created`、既存会議の取得に `meetings.space.readonly` を使う。設定スコープや機能がアカウントで利用できない場合は `--drive-only` で mode=audio/text を使う。追加スコープを使うときは再同意する。

Driveは既存フォルダ、既存テンプレート、主催者のMeet録画へのアクセスが必要なため `drive.file` だけでは足りず、`drive` スコープを要求する。公開・第三者配布を行う場合のGoogle審査は本実装の範囲外。個人利用でも設定画面の確認警告と権限範囲を確認する。

外部向け同意画面がTestingのままだと通常は更新トークンが7日で失効する。継続運用時は公開状態と適用される検証要件を整える。サービスアカウントを個人Driveの所有者として使わない。

## 3. サーバーの永続ディレクトリ

標準ルートは `/opt/dcon-minutes`。runnerユーザー名を実際のものに置き換える。

```bash
sudo install -d -o <runnerユーザー> -g <runnerグループ> -m 700 /opt/dcon-minutes
install -d -m 700 /opt/dcon-minutes/config /opt/dcon-minutes/releases
sudo install -d -o 10001 -g 10001 -m 700 /opt/dcon-minutes/data /opt/dcon-minutes/secrets
cp .env.example /opt/dcon-minutes/config/runtime.env
chmod 600 /opt/dcon-minutes/config/runtime.env
# 安全に転送した認証ファイルを配置
sudo install -o 10001 -g 10001 -m 600 /安全な場所/google-token.json \
  /opt/dcon-minutes/secrets/google-token.json
```

runnerがCDの事前チェックでファイルの存在を確認できるよう、secretsディレクトリにはrunnerユーザーに対する探索権限（ACLなど）を付与する。トークン自体はコンテナのUID 10001だけが読める状態を維持する。簡略化する場合はsecretsディレクトリを0711、ファイルを0600にし、ルートディレクトリ0700を維持する。

runtime.envへDiscord設定を記入。さくらtokenは最初のCDでActions Secretから注入する。手動デプロイする場合は環境変数 `SAKURA_API_KEY` を安全な方法で渡す。

```dotenv
INSTALL_WHISPER=true
# Drive-only認証なら音声モードを使い、これはfalseのまま
MEET_AUTO_RECORDING=false
WHISPER_DEVICE=cpu
WHISPER_COMPUTE_TYPE=int8
```

Meet録画の利用権と設定APIの動作を確認した場合だけ、`MEET_AUTO_RECORDING=true` にする。自動録画は映像も保存する。Botは自動で会議に入らず、主催者が参加する必要がある。

Whisperモデルは初回利用時にダウンロードされ `/data/models` に保存される。GPU版はCUDAランタイム・コンテナGPU割り当てが別途必要で、このCPU用Composeをそのままdevice=cudaに変更するだけでは動かない。

## 4. 自宅サーバーのrunnerとCD有効化

1. リポジトリ Settings → Actions → Runners → New self-hosted runner を開き、表示されたLinux向け手順で専用runnerを導入する。
2. ラベルに `minutes-bot` を追加し、サービスとして登録する。一般の開発用runnerと共用しない。
3. runnerユーザーがDockerと `/opt/dcon-minutes/{config,releases}` を操作できることを確認する。
4. Secretsに `SAKURA_API_KEY` があることを名前だけで確認。追加のサーバーSSH秘密鍵はCDに不要。
5. Repository Actions Variable `DEPLOY_ENABLED` を `true` に変更。
6. CIを手動実行するかmainへpush。CI成功後、テストされたSHAをCDがデプロイする。

```bash
gh variable set DEPLOY_ENABLED --body true --repo dcon2027-yukidaruma/meeting-minutes-bot
gh workflow run ci.yml --repo dcon2027-yukidaruma/meeting-minutes-bot --ref main
```

外向きHTTPS／Discord Gateway接続だけを使用する。Bot用のポート開放は不要。

現在のサーバーではrunnerをasari194617のsystemdユーザーサービスとして導入済み。定義は `deploy/dcon-minutes-runner.service`。`systemctl --user status dcon-minutes-runner.service` で確認できる。Dockerグループ権限を反映するためsg経由で実行し、lingerでSSH切断後も維持する。既存runnerを重複登録しないこと。

## 5. 接続後の受入確認

- `docker compose ... ps` でhealthy。Discordに `/minutes` が出る。
- 許可ロールでテスト会議を作り、対象フォルダの下だけに新規作成される。
- 1〜2分の音声をDriveにアップロードし、sourceからASR→下書き→通知→approveを確認。
- 不明な担当者・期限が補完されないこと、原文引用と実際の音が一致することを人が確認。
- Meet利用時は録画機能と自動設定を主催者で確認し、終了後に正しい会議だけ取得されることを確認。
- Bot再起動後、完了済みLLMを再実行せず再開できることを確認。

外部サービスへの実接続・音声精度・本番デプロイは、認証情報とサーバーを接続してから検証する。
