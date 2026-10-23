# Discordコマンド

許可したサーバー、チャンネル、ロールに限定。管理者も許可サーバー・チャンネルの制約を受ける。DMと他サーバーでは実行できない。一般のGuilds Intentだけを有効にしてロールを解決する。Message Content / Server MembersなどのPrivileged Intentは不要。

| コマンド | 引数 | 動作 |
|---|---|---|
| `/minutes next` | title, starts_at, agenda, mode?, meet_url?, agenda_url? | 次回会議を登録。modeの初期値audio |
| `/minutes list` | なし | 予約中・処理中・確認待ち会議のIDを最大25件表示（UTC表記） |
| `/minutes status` | meeting_id | 状態・エラー・保存先 |
| `/minutes ready` | meeting_id | 主催者が録音開始を確認した記録 |
| `/minutes source` | meeting_id, file_url | Driveの音声・動画・テキスト・Google Docを明示指定し処理 |
| `/minutes run` | meeting_id | 取得の再確認を予約。会議自体を強制終了しない |
| `/minutes retry` | meeting_id | failedを成功済み段階から再開 |
| `/minutes approve` | meeting_id | 下書きを人が確認した記録を保存。本文を上書きしない |
| `/minutes cancel` | meeting_id | 未処理会議を停止。既存Driveファイルは保持 |

`mode:audio` と `mode:text` はDriveの `source` 指定を待つ。どちらのmodeでも、実際のファイルMIMEに基づいてASRかテキスト取り込みを選ぶ。

`source` は資料取得ができない会議を救済する操作でもある。処理中や下書き生成後に元資料を差し替えることはできない。修正版が必要なら新しい会議として登録する。処理中にcancelして中間状態を壊すことも許可しない。

## 個人Google One契約での推奨開始方法

1. `/minutes next title:定例 starts_at:2026-10-28 18:00 agenda:開発進捗 mode:audio`
2. 既存PC／スマホで録音。対面では全員の声が入る位置に置く。
3. `/minutes ready meeting_id:<ID>`
4. 録音終了後、Driveの「録音」へファイルをアップロード。
5. `/minutes source meeting_id:<ID> file_url:<音声URL>`
6. 完了通知の下書きを確認・必要なら人が編集。
7. `/minutes approve meeting_id:<ID>`

Meet録画の利用とAPI取得を確認できたら mode=meet と `MEET_AUTO_RECORDING=true` に切り替える。以降は会議終了後の手動source指定を省略できる。Botが会議のホストとして自動参加する機能はない。主催者が端末から参加する必要がある。
