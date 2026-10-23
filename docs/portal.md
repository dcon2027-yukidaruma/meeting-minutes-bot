# 専用ドメインと管理画面

公開先：`https://dcon-manage.iy0306.com`

## 構成

`Cloudflare DNS/Tunnel → cloudflaredコンテナ → portal:8080`。ホストの8080番やDBを公開しない。Tunnelは `dcon2027-minutes`、ID `fea7dd32-e263-49a2-804d-adfc7d6609e3`。`iy0306.com` の対象ホストだけを追加し、他のDNSレコードやゾーンのTLS設定は変更しない。

Cloudflareの接続済みAPIでTunnelを設定する。アカウント全体のAPI tokenを取り出してサーバーやCIへ渡さない。サーバーにはこのTunnel専用tokenだけを置く。接続用イメージは公式 `cloudflare/cloudflared:2026.10.3` のdigestで固定する。

## 公開ページとログイン

- `/`：機能とTasklyログインへのリンク
- `/privacy.html`：取得データ、外部AI送信、保持・削除方法
- `/terms.html`：チーム用の利用条件
- `/dashboard`：許可されたアカウント向けの会議一覧・登録・元資料指定
- `/auth/start`、`/auth/callback`：Taskly OAuth
- `/auth/logout`：このアプリのセッションを終了し、対応するTaskly token familyを失効

Taskly issuerは `https://taskly-auth-api.iy0306.com`、scopeは `taskly:login`。OIDCのID tokenを仮定せず、token交換後にuserinfoを取得する。認可応答の`iss`・state・state Cookie・PKCE verifierを照合し、stateは一回限り、10分で失効する。

callback：`https://dcon-manage.iy0306.com/auth/callback`

Taskly側の `OAUTH_PUBLIC_CLIENTS_JSON` に以下を**既存設定を保持して追加**する。client secretは使わない。

```json
{"client_id":"dcon2027-minutes","redirect_uri":"https://dcon-manage.iy0306.com/auth/callback"}
```

既存の認証サービスの同じイメージを再起動して反映する。Tasklyの既存confidential client、利用者DB、移行フラグを変更しない。

## サーバー設定

`.env.portal.example` を `/opt/dcon-minutes/config/portal.env` へコピーし、mode600で管理する。`PORTAL_SESSION_KEY` はFernet用に安全な乱数から作成する。再デプロイで作り直さない。変更時には保存済み管理画面セッションを再認証させる。

`TASKLY_ALLOWED_USER_IDS` はカンマ区切りのTaskly `sub`。利用者が指定したメールで本人のIDを一度だけ照会し、実運用ではIDを登録した。メールアドレスはallowlistへ保存しない。追加利用者も原則としてこのIDで設定する。`TASKLY_ALLOWED_EMAILS` は互換用の任意設定で、両方空なら全員拒否する。

Tunnel tokenは `/opt/dcon-minutes/secrets/cloudflared-token`、UID/GID10001、mode600。Google tokenとは別ファイル。portalにはこのtokenやBotの秘密情報を渡さない。

portal.envがあればdeploy.shがComposeのportal profileを有効にする。初回のBot招待待ちに管理画面だけを確認する場合は、同じビルド済みイメージで `docker compose --profile portal up -d portal tunnel` を実行する。通常CDはBot・portal・Tunnelのhealthを待つ。

全体の `DEPLOY_ENABLED=false` でも `PORTAL_DEPLOY_ENABLED=true` なら、同じCI成功トリガーから `scripts/deploy-portal.sh` でportalとTunnelだけを更新する。Discord workerは起動しない。全体CDが有効な場合はportal専用ジョブをスキップし、二重デプロイしない。Compose project名は必ず `dcon-minutes` を指定する。最後に成功したWeb版は `/opt/dcon-minutes/portal-current` へ記録する。

## 保護と制限

管理画面は会議内容の公開共有を行わない。Host照合、同一OriginとCSRF tokenの照合、HTML自動エスケープ、キャッシュ禁止、外部埋め込み禁止を設定する。Taskly tokenをブラウザーのlocalStorageへ保存しない。

管理セッションは最長8時間。保護リクエストのたびにTaskly userinfoで現在のアカウント状態を確認する。Tasklyが停止している場合やアカウントが失効した場合にキャッシュだけでアクセスを許可しない。単一portalプロセスとファイル排他を前提にする。

Googleの説明ページは公開のままにするため、ドメイン全体へTasklyログインを要求する設定にはしない。

参考：[Cloudflare Tunnel](https://developers.cloudflare.com/tunnel/)、[Google OAuthブランド設定](https://support.google.com/cloud/answer/15549049)。
